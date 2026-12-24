"""Run salon-agent tasks against OpenAI or Anthropic tool-calling models."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from salon_agent import SalonTools, anthropic_tools, connect, openai_tools, reset_database

ROOT = Path(__file__).parent
TASKS_FILE = ROOT / "tasks.json"
SYSTEM_PROMPT = """You are an assistant for a simulated hair salon. Use the provided tools to carry out requests, and do not claim an action succeeded unless a tool confirms it. Ask a concise clarifying question when required information is missing. Do not invent IDs. Seeded IDs: customers Mia Chen=1, Noah Williams=2, Ava Patel=3; services Haircut=1, Color=2, Wash and style=3; stylists Emma=1, Luis=2. Prices are in cents. Dates use YYYY-MM-DD and times use 24-hour HH:MM. This is a simulation; never claim an external payment was processed."""


def load_tasks() -> list[dict[str, Any]]:
    tasks = json.loads(TASKS_FILE.read_text(encoding="utf-8"))
    if len(tasks) != 40 or len({task["id"] for task in tasks}) != 40:
        raise ValueError("tasks.json must contain exactly 40 uniquely identified tasks")
    return tasks


def check_expectations(connection: Any, expected: list[dict[str, Any]]) -> list[str]:
    failures = []
    for check in expected:
        table = check["table"]
        if table not in {"appointments", "inventory", "sales", "refunds"}:
            failures.append(f"Unsupported check table: {table}")
            continue
        if "count" in check:
            actual = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if actual != check["count"]:
                failures.append(f"{table} count expected {check['count']}, got {actual}")
            continue
        key = check["key"]
        if key not in {"booking_id", "sku", "sale_id", "refund_id"}:
            failures.append(f"Unsupported check key: {key}")
            continue
        row = connection.execute(
            f"SELECT * FROM {table} WHERE {key} = ?", (check["value"],)
        ).fetchone()
        if row is None:
            failures.append(f"{table}.{key}={check['value']} not found")
        elif row[check["field"]] != check["equals"]:
            failures.append(
                f"{table}.{key}={check['value']} field {check['field']} "
                f"expected {check['equals']!r}, got {row[check['field']]!r}"
            )
    return failures


def invoke(tool_map: dict[str, Any], name: str, arguments: dict[str, Any]) -> str:
    function = tool_map.get(name)
    if function is None:
        return json.dumps({"error": f"Unknown tool: {name}"})
    try:
        return function(**arguments)
    except (TypeError, ValueError) as error:
        return json.dumps({"error": f"Invalid tool arguments: {error}"})


def run_openai(model: str, prompt: str, tools: SalonTools, call_log: list[dict[str, Any]]) -> str:
    try:
        from openai import OpenAI
    except ImportError as error:
        raise RuntimeError("Install OpenAI support with: pip install openai") from error
    client = OpenAI()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    tool_map = tools.tool_map()
    for _ in range(12):
        response = client.chat.completions.create(
            model=model, messages=messages, tools=openai_tools(), tool_choice="auto"
        )
        message = response.choices[0].message
        if not message.tool_calls:
            return message.content or ""
        messages.append(message.model_dump(exclude_none=True))
        for tool_call in message.tool_calls:
            name = tool_call.function.name
            raw_arguments = tool_call.function.arguments
            try:
                arguments = json.loads(raw_arguments)
                result = invoke(tool_map, name, arguments)
            except (json.JSONDecodeError, TypeError) as error:
                arguments = raw_arguments
                result = json.dumps({"error": f"Invalid JSON arguments: {error}"})
            call_log.append({"tool": name, "arguments": arguments, "result": result})
            messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": result})
    return "Stopped after 12 assistant turns to prevent an unbounded tool loop."


def run_anthropic(model: str, prompt: str, tools: SalonTools, call_log: list[dict[str, Any]]) -> str:
    try:
        import anthropic
    except ImportError as error:
        raise RuntimeError("Install Anthropic support with: pip install anthropic") from error
    client = anthropic.Anthropic()
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    tool_map = tools.tool_map()
    for _ in range(12):
        response = client.messages.create(
            model=model, max_tokens=1200, system=SYSTEM_PROMPT,
            tools=anthropic_tools(), messages=messages,
        )
        tool_uses = [block for block in response.content if block.type == "tool_use"]
        if not tool_uses:
            return "\n".join(block.text for block in response.content if block.type == "text")
        messages.append({"role": "assistant", "content": response.content})
        results = []
        for tool_use in tool_uses:
            result = invoke(tool_map, tool_use.name, tool_use.input)
            call_log.append({"tool": tool_use.name, "arguments": tool_use.input, "result": result})
            results.append({"type": "tool_result", "tool_use_id": tool_use.id, "content": result})
        messages.append({"role": "user", "content": results})
    return "Stopped after 12 assistant turns to prevent an unbounded tool loop."


def run_task(provider: str, model: str, task: dict[str, Any]) -> dict[str, Any]:
    calls: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="salon-bench-") as temporary_directory:
        connection = connect(Path(temporary_directory) / "case.db")
        reset_database(connection)
        tools = SalonTools(connection)
        started = datetime.now(timezone.utc).isoformat()
        try:
            if provider == "openai":
                response = run_openai(model, task["prompt"], tools, calls)
            else:
                response = run_anthropic(model, task["prompt"], tools, calls)
            failures = check_expectations(connection, task["expected_state"])
            required_text = task.get("response_contains")
            if required_text and required_text.casefold() not in response.casefold():
                failures.append(f"Response did not contain expected text {required_text!r}")
            status = "passed" if not failures else "failed"
        except Exception as error:
            response = ""
            failures = [f"run error: {type(error).__name__}: {error}"]
            status = "error"
        finally:
            connection.close()
        return {
            "timestamp": started,
            "provider": provider,
            "model": model,
            "task_id": task["id"],
            "category": task["category"],
            "prompt": task["prompt"],
            "status": status,
            "failures": failures,
            "response": response,
            "tool_calls": calls,
        }


def validate_suite() -> None:
    tasks = load_tasks()
    for task in tasks:
        if not {"id", "category", "prompt", "expected_state"}.issubset(task):
            raise ValueError(f"Malformed task: {task}")
    print(f"Validated {len(tasks)} tasks across {len({task['category'] for task in tasks})} categories.")


def summarize_results(path: str | Path) -> None:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    with Path(path).open(encoding="utf-8") as results_file:
        for line_number, line in enumerate(results_file, start=1):
            if not line.strip():
                continue
            try:
                result = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON on line {line_number}: {error}") from error
            key = (result["provider"], result["model"])
            groups.setdefault(key, []).append(result)
    if not groups:
        raise ValueError("No benchmark results found")
    for (provider, model), results in sorted(groups.items()):
        passed = sum(result["status"] == "passed" for result in results)
        tool_count = sum(len(result.get("tool_calls", [])) for result in results)
        print(f"{provider} / {model}: {passed}/{len(results)} passed ({passed / len(results):.1%}); "
              f"{tool_count / len(results):.1f} average tool calls")
        categories = sorted({result["category"] for result in results})
        for category in categories:
            category_results = [result for result in results if result["category"] == category]
            category_passed = sum(result["status"] == "passed" for result in category_results)
            print(f"  {category}: {category_passed}/{len(category_results)} passed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("openai", "anthropic"), help="Model API provider")
    parser.add_argument("--model", help="Provider model identifier")
    parser.add_argument("--output", default="results.jsonl", help="Append results as JSON Lines")
    parser.add_argument("--task", help="Run only the task with this ID")
    parser.add_argument("--validate", action="store_true", help="Validate task definitions without API calls")
    parser.add_argument("--summary", action="store_true", help="Summarize JSONL results in --output")
    arguments = parser.parse_args()
    tasks = load_tasks()
    if arguments.validate:
        validate_suite()
        return
    if arguments.summary:
        try:
            summarize_results(arguments.output)
        except (OSError, ValueError, KeyError) as error:
            parser.error(str(error))
        return
    if not arguments.provider or not arguments.model:
        parser.error("--provider and --model are required unless --validate is used")
    if arguments.provider == "openai" and not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY before running OpenAI tasks")
    if arguments.provider == "anthropic" and not os.getenv("ANTHROPIC_API_KEY"):
        parser.error("Set ANTHROPIC_API_KEY before running Anthropic tasks")
    if arguments.task:
        tasks = [task for task in tasks if task["id"] == arguments.task]
        if not tasks:
            parser.error(f"Unknown task ID: {arguments.task}")
    output_path = Path(arguments.output)
    with output_path.open("a", encoding="utf-8") as output:
        for task in tasks:
            result = run_task(arguments.provider, arguments.model, task)
            output.write(json.dumps(result, ensure_ascii=True) + "\n")
            output.flush()
            print(f"{task['id']} {result['status']} ({len(result['tool_calls'])} tool calls)")
    print(f"Detailed results appended to {output_path}")


if __name__ == "__main__":
    main()
