# Salon Agent Test Bench

A local, simulated hair salon built with Python and SQLite. An AI model can use validated booking, inventory, sales, and refund tools. The benchmark runs 40 repeatable requests against isolated database copies, verifies expected database state, and logs every tool call and result. It does not connect to real salon systems or process real payments.

## Requirements

- Python 3.10 or later
- API key for the model provider you want to test

The simulator and tests use only the Python standard library. Provider SDKs are needed only for model runs.

## Quick start

```powershell
python benchmark.py --validate
python -m unittest -v
```

The first command checks the 40 task definitions without calling a model. The second runs the simulator's regression tests.

## Run a model

Install the provider libraries:

```powershell
python -m pip install -r requirements.txt
```

Set the key for the provider in your PowerShell session, then run one task first:

```powershell
$env:OPENAI_API_KEY = "your-key"
python benchmark.py --provider openai --model gpt-4o-mini --task B01 --output comparison.jsonl
```

For Anthropic, use `ANTHROPIC_API_KEY` and a model identifier available to your account:

```powershell
$env:ANTHROPIC_API_KEY = "your-key"
python benchmark.py --provider anthropic --model claude-3-5-haiku-latest --task B01 --output comparison.jsonl
```

After the single-task smoke test works, omit `--task B01` to run the full suite. Each task starts with freshly seeded data. Results append to the selected JSON Lines file, one record per task; each record includes provider/model, response, pass/fail, state-check failures, and ordered tool calls with arguments and returned results. Append both model runs to the same file, then compare them with:

```powershell
python benchmark.py --summary --output comparison.jsonl
```

Choose model names supported by your provider account; model availability changes over time.

## What is measured

`passed` means all declared database checks matched and any required response text appeared in the final answer. `failed` means the model completed but missed a check. `error` means the API call or task run raised an error. The task set includes valid operations, invalid identifiers, stylist conflicts, overselling, and repeat cancellation/refund attempts. Inspect the JSONL records for the tool-call trace and failure details.

## Project files

- `salon_agent.py`: SQLite schema, seeded data, validated tools, and provider tool schemas.
- `tasks.json`: 40 prompts with expected state and, for selected tasks, response checks.
- `benchmark.py`: provider runner, state verifier, and JSONL logging.
- `test_salon_agent.py`: focused tests for booking conflicts, sales, and refunds.

All seeded dates are fixed for repeatability. Prices are stored as integer cents. The `salon.db` file is created only if the simulator module's default database path is used; benchmark tasks use temporary databases and remove them after each case.
