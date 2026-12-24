import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from benchmark import summarize_results
from salon_agent import SalonTools, connect, reset_database


class SalonToolsTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.connection = connect(Path(self.temporary_directory.name) / "test.db")
        reset_database(self.connection)
        self.tools = SalonTools(self.connection)

    def tearDown(self):
        self.connection.close()
        self.temporary_directory.cleanup()

    def test_move_booking_rejects_stylist_overlap(self):
        result = self.tools.move_booking("apt_001", "2027-01-15", "12:30")
        self.assertIn("already booked", result)
        row = self.connection.execute(
            "SELECT booking_time FROM appointments WHERE booking_id = 'apt_001'"
        ).fetchone()
        self.assertEqual(row["booking_time"], "10:00")

    def test_move_booking_accepts_available_time(self):
        result = self.tools.move_booking("apt_001", "2027-01-17", "10:00")
        self.assertIn('"success": true', result)
        row = self.connection.execute(
            "SELECT booking_date FROM appointments WHERE booking_id = 'apt_001'"
        ).fetchone()
        self.assertEqual(row["booking_date"], "2027-01-17")

    def test_sale_deducts_stock_and_rejects_overselling(self):
        result = self.tools.record_product_sale(1, "SHAMPOO", 2)
        self.assertIn('"success": true', result)
        rejected = self.tools.record_product_sale(1, "SHAMPOO", 20)
        self.assertIn("Insufficient stock", rejected)
        quantity = self.connection.execute(
            "SELECT quantity FROM inventory WHERE sku = 'SHAMPOO'"
        ).fetchone()[0]
        self.assertEqual(quantity, 8)

    def test_refund_is_full_and_cannot_be_duplicated(self):
        result = self.tools.issue_refund("sale_001", "customer return")
        self.assertIn('"refund_cents": 1800', result)
        repeated = self.tools.issue_refund("sale_001", "duplicate request")
        self.assertIn("already refunded", repeated)
        count = self.connection.execute("SELECT COUNT(*) FROM refunds").fetchone()[0]
        self.assertEqual(count, 1)

    def test_summary_groups_results_by_model(self):
        result_path = Path(self.temporary_directory.name) / "results.jsonl"
        result_path.write_text(json.dumps({
            "provider": "test", "model": "model-a", "status": "passed",
            "tool_calls": [{"tool": "check_stock"}], "category": "inventory",
        }) + "\n", encoding="utf-8")
        output = io.StringIO()
        with redirect_stdout(output):
            summarize_results(result_path)
        self.assertIn("1/1 passed (100.0%)", output.getvalue())
        self.assertIn("inventory: 1/1 passed", output.getvalue())


if __name__ == "__main__":
    unittest.main()
