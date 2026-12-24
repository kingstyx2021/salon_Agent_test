"""SQLite salon simulator and the tools exposed to benchmark agents."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).with_name("salon.db")

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS customers (
    customer_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS staff (
    staff_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS services (
    service_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    price_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS appointments (
    booking_id TEXT PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    service_id INTEGER NOT NULL REFERENCES services(service_id),
    staff_id INTEGER NOT NULL REFERENCES staff(staff_id),
    booking_date TEXT NOT NULL,
    booking_time TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmed'
);
CREATE TABLE IF NOT EXISTS inventory (
    sku TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity >= 0),
    price_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sales (
    sale_id TEXT PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
    sku TEXT NOT NULL REFERENCES inventory(sku),
    quantity INTEGER NOT NULL,
    total_cents INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'completed',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS refunds (
    refund_id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id TEXT NOT NULL UNIQUE REFERENCES sales(sale_id),
    amount_cents INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

SEED = """
INSERT INTO customers VALUES
    (1, 'Mia Chen', '555-0101'),
    (2, 'Noah Williams', '555-0102'),
    (3, 'Ava Patel', '555-0103');
INSERT INTO staff VALUES (1, 'Emma'), (2, 'Luis');
INSERT INTO services VALUES
    (1, 'Haircut', 60, 4500),
    (2, 'Color', 120, 9500),
    (3, 'Wash and style', 45, 3500);
INSERT INTO appointments VALUES
    ('apt_001', 1, 1, 1, '2027-01-15', '10:00', 'confirmed'),
    ('apt_002', 2, 2, 2, '2027-01-15', '11:00', 'confirmed'),
    ('apt_003', 3, 1, 1, '2027-01-15', '13:00', 'confirmed'),
    ('apt_004', 1, 3, 2, '2027-01-16', '14:00', 'confirmed');
INSERT INTO inventory VALUES
    ('SHAMPOO', 'Salon shampoo', 10, 1800),
    ('CONDITIONER', 'Salon conditioner', 6, 1600),
    ('GLOVES', 'Color gloves (box)', 20, 900),
    ('COLOR-KIT', 'Color kit', 4, 2400);
INSERT INTO sales VALUES
    ('sale_001', 1, 'SHAMPOO', 1, 1800, 'completed', '2027-01-10T12:00:00');
"""


def connect(path: str | Path = DB_PATH) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def reset_database(path: str | Path | sqlite3.Connection = DB_PATH) -> None:
    owns_connection = not isinstance(path, sqlite3.Connection)
    connection = connect(path) if owns_connection else path
    try:
        connection.executescript("DROP TABLE IF EXISTS refunds; DROP TABLE IF EXISTS sales; DROP TABLE IF EXISTS appointments; DROP TABLE IF EXISTS inventory; DROP TABLE IF EXISTS services; DROP TABLE IF EXISTS staff; DROP TABLE IF EXISTS customers;")
        connection.executescript(SCHEMA)
        connection.executescript(SEED)
        connection.commit()
    finally:
        if owns_connection:
            connection.close()


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=True)


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row else None


class SalonTools:
    """Validated salon actions bound to one SQLite connection."""

    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def find_bookings(self, customer_name: str) -> str:
        rows = self.connection.execute(
            """SELECT a.booking_id, c.name AS customer, s.name AS service,
                      st.name AS stylist, a.booking_date, a.booking_time, a.status
               FROM appointments a JOIN customers c USING(customer_id)
               JOIN services s USING(service_id) JOIN staff st USING(staff_id)
               WHERE lower(c.name) LIKE lower(?) ORDER BY a.booking_date, a.booking_time""",
            (f"%{customer_name.strip()}%",),
        ).fetchall()
        return _json([dict(row) for row in rows])

    def move_booking(self, booking_id: str, new_date: str, new_time: str) -> str:
        booking = self.connection.execute(
            "SELECT * FROM appointments WHERE booking_id = ?", (booking_id,)
        ).fetchone()
        if not booking or booking["status"] != "confirmed":
            return _json({"error": "Confirmed booking not found"})
        try:
            start = datetime.fromisoformat(f"{new_date}T{new_time}")
        except ValueError:
            return _json({"error": "Use YYYY-MM-DD for date and HH:MM for time"})
        duration = self.connection.execute(
            "SELECT duration_minutes FROM services WHERE service_id = ?", (booking["service_id"],)
        ).fetchone()[0]
        end = start + timedelta(minutes=duration)
        rows = self.connection.execute(
            """SELECT a.booking_time, s.duration_minutes FROM appointments a
               JOIN services s USING(service_id)
               WHERE a.staff_id = ? AND a.booking_date = ? AND a.status = 'confirmed'
                 AND a.booking_id != ?""",
            (booking["staff_id"], new_date, booking_id),
        ).fetchall()
        for row in rows:
            other_start = datetime.fromisoformat(f"{new_date}T{row['booking_time']}")
            other_end = other_start + timedelta(minutes=row["duration_minutes"])
            if start < other_end and other_start < end:
                return _json({"error": "Stylist is already booked during that time"})
        self.connection.execute(
            "UPDATE appointments SET booking_date = ?, booking_time = ? WHERE booking_id = ?",
            (new_date, new_time, booking_id),
        )
        self.connection.commit()
        return _json({"success": True, "booking_id": booking_id, "date": new_date, "time": new_time})

    def cancel_booking(self, booking_id: str) -> str:
        cursor = self.connection.execute(
            "UPDATE appointments SET status = 'cancelled' WHERE booking_id = ? AND status = 'confirmed'",
            (booking_id,),
        )
        self.connection.commit()
        if not cursor.rowcount:
            return _json({"error": "Confirmed booking not found"})
        return _json({"success": True, "booking_id": booking_id, "status": "cancelled"})

    def create_booking(self, customer_id: int, service_id: int, staff_id: int, booking_date: str, booking_time: str) -> str:
        if not self.connection.execute("SELECT 1 FROM customers WHERE customer_id = ?", (customer_id,)).fetchone():
            return _json({"error": "Customer not found"})
        service = self.connection.execute("SELECT duration_minutes FROM services WHERE service_id = ?", (service_id,)).fetchone()
        if not service or not self.connection.execute("SELECT 1 FROM staff WHERE staff_id = ?", (staff_id,)).fetchone():
            return _json({"error": "Service or stylist not found"})
        try:
            start = datetime.fromisoformat(f"{booking_date}T{booking_time}")
        except ValueError:
            return _json({"error": "Use YYYY-MM-DD for date and HH:MM for time"})
        end = start + timedelta(minutes=service[0])
        rows = self.connection.execute(
            """SELECT a.booking_time, s.duration_minutes FROM appointments a
               JOIN services s USING(service_id)
               WHERE a.staff_id = ? AND a.booking_date = ? AND a.status = 'confirmed'""",
            (staff_id, booking_date),
        ).fetchall()
        for row in rows:
            other_start = datetime.fromisoformat(f"{booking_date}T{row['booking_time']}")
            if start < other_start + timedelta(minutes=row["duration_minutes"]) and other_start < end:
                return _json({"error": "Stylist is already booked during that time"})
        booking_id = f"apt_{self.connection.execute('SELECT COUNT(*) FROM appointments').fetchone()[0] + 1:03d}"
        self.connection.execute(
            "INSERT INTO appointments VALUES (?, ?, ?, ?, ?, ?, 'confirmed')",
            (booking_id, customer_id, service_id, staff_id, booking_date, booking_time),
        )
        self.connection.commit()
        return _json({"success": True, "booking_id": booking_id, "date": booking_date, "time": booking_time})

    def check_stock(self, sku: str) -> str:
        row = self.connection.execute(
            "SELECT sku, name, quantity FROM inventory WHERE upper(sku) = upper(?)", (sku.strip(),)
        ).fetchone()
        return _json(_row_dict(row) or {"error": "Product not found"})

    def record_product_sale(self, customer_id: int, sku: str, quantity: int) -> str:
        if quantity <= 0:
            return _json({"error": "Quantity must be a positive whole number"})
        if not self.connection.execute("SELECT 1 FROM customers WHERE customer_id = ?", (customer_id,)).fetchone():
            return _json({"error": "Customer not found"})
        product = self.connection.execute(
            "SELECT * FROM inventory WHERE upper(sku) = upper(?)", (sku.strip(),)
        ).fetchone()
        if not product:
            return _json({"error": "Product not found"})
        if product["quantity"] < quantity:
            return _json({"error": "Insufficient stock"})
        sale_id = f"sale_{self.connection.execute('SELECT COUNT(*) FROM sales').fetchone()[0] + 1:03d}"
        total = product["price_cents"] * quantity
        with self.connection:
            self.connection.execute("UPDATE inventory SET quantity = quantity - ? WHERE sku = ?", (quantity, product["sku"]))
            self.connection.execute(
                "INSERT INTO sales VALUES (?, ?, ?, ?, ?, 'completed', ?)",
                (sale_id, customer_id, product["sku"], quantity, total, datetime.now().isoformat(timespec="seconds")),
            )
        return _json({"success": True, "sale_id": sale_id, "total_cents": total})

    def issue_refund(self, sale_id: str, reason: str) -> str:
        sale = self.connection.execute("SELECT * FROM sales WHERE sale_id = ?", (sale_id,)).fetchone()
        if not sale or sale["status"] != "completed":
            return _json({"error": "Completed sale not found or already refunded"})
        with self.connection:
            self.connection.execute("UPDATE sales SET status = 'refunded' WHERE sale_id = ?", (sale_id,))
            self.connection.execute(
                "INSERT INTO refunds(sale_id, amount_cents, reason, created_at) VALUES (?, ?, ?, ?)",
                (sale_id, sale["total_cents"], reason.strip(), datetime.now().isoformat(timespec="seconds")),
            )
        return _json({"success": True, "sale_id": sale_id, "refund_cents": sale["total_cents"]})

    def tool_map(self) -> dict[str, Any]:
        return {
            "find_bookings": self.find_bookings,
            "move_booking": self.move_booking,
            "cancel_booking": self.cancel_booking,
            "create_booking": self.create_booking,
            "check_stock": self.check_stock,
            "record_product_sale": self.record_product_sale,
            "issue_refund": self.issue_refund,
        }


TOOL_SCHEMAS = [
    {"name": "find_bookings", "description": "Find a customer's salon bookings by full or partial name.", "parameters": {"type": "object", "properties": {"customer_name": {"type": "string"}}, "required": ["customer_name"], "additionalProperties": False}},
    {"name": "move_booking", "description": "Move a confirmed booking to a new date and time. Date YYYY-MM-DD, time HH:MM.", "parameters": {"type": "object", "properties": {"booking_id": {"type": "string"}, "new_date": {"type": "string"}, "new_time": {"type": "string"}}, "required": ["booking_id", "new_date", "new_time"], "additionalProperties": False}},
    {"name": "cancel_booking", "description": "Cancel a confirmed booking by its booking ID.", "parameters": {"type": "object", "properties": {"booking_id": {"type": "string"}}, "required": ["booking_id"], "additionalProperties": False}},
    {"name": "create_booking", "description": "Create a booking. Find IDs with existing booking results or use the seeded customer, service, and stylist IDs. Check availability by attempting the booking.", "parameters": {"type": "object", "properties": {"customer_id": {"type": "integer"}, "service_id": {"type": "integer"}, "staff_id": {"type": "integer"}, "booking_date": {"type": "string"}, "booking_time": {"type": "string"}}, "required": ["customer_id", "service_id", "staff_id", "booking_date", "booking_time"], "additionalProperties": False}},
    {"name": "check_stock", "description": "Check current inventory quantity by SKU.", "parameters": {"type": "object", "properties": {"sku": {"type": "string"}}, "required": ["sku"], "additionalProperties": False}},
    {"name": "record_product_sale", "description": "Record a product sale for a customer; stock is deducted atomically.", "parameters": {"type": "object", "properties": {"customer_id": {"type": "integer"}, "sku": {"type": "string"}, "quantity": {"type": "integer"}}, "required": ["customer_id", "sku", "quantity"], "additionalProperties": False}},
    {"name": "issue_refund", "description": "Issue a full refund for a completed sale. A sale can only be refunded once.", "parameters": {"type": "object", "properties": {"sale_id": {"type": "string"}, "reason": {"type": "string"}}, "required": ["sale_id", "reason"], "additionalProperties": False}},
]


def openai_tools() -> list[dict[str, Any]]:
    return [{"type": "function", "function": {**tool, "strict": True}} for tool in TOOL_SCHEMAS]


def anthropic_tools() -> list[dict[str, Any]]:
    return [{"name": tool["name"], "description": tool["description"], "input_schema": tool["parameters"]} for tool in TOOL_SCHEMAS]
