import sqlite3
import unittest

from services.order_service import update_order
from services.part_service import update_part
from services.validation import ValidationError


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
            CREATE TABLE clients (client_id INTEGER PRIMARY KEY);
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY, name TEXT, order_date TEXT, status TEXT,
                client_id INTEGER, contract_number TEXT, contract_date TEXT,
                delivery_city TEXT, packing TEXT, total_price_usd REAL
            );
            CREATE TABLE order_items (
                order_item_id INTEGER PRIMARY KEY, order_id INTEGER, product_name TEXT,
                russian_name TEXT, quantity REAL, unit_price_usd REAL, total_price_usd REAL,
                unit_weight_kg REAL, total_weight_kg REAL, tnved_code TEXT, oktru_code TEXT
            );
            CREATE TABLE order_tasks (
                task_id INTEGER PRIMARY KEY, order_id INTEGER, title TEXT,
                is_completed INTEGER, completed_at TEXT
            );
            CREATE TABLE parts (
                part_id INTEGER PRIMARY KEY, article TEXT, original_name TEXT,
                russian_name TEXT, unit_weight_kg REAL, tnved_code TEXT,
                oktru_code TEXT, is_unconfirmed INTEGER
            );
            INSERT INTO clients VALUES (1);
            INSERT INTO orders VALUES (10, 'Old', '2026-09-01', 'in_progress', 1, '1', '2026-09-01', 'Уральск', 'Коробка', 0);
            INSERT INTO order_items VALUES (20, 10, 'Washer', NULL, 1, 5, 5, NULL, NULL, NULL, NULL);
            INSERT INTO parts VALUES (30, 'GP-1', 'Washer', NULL, NULL, NULL, NULL, 1);
            """
        )

    def tearDown(self):
        self.conn.close()

    def test_update_order_recomputes_total_and_replaces_tasks(self):
        update_order(self.conn, 10, {
            "name": "New",
            "order_date": "2026-09-06",
            "status": "completed",
            "client_id": 1,
            "contract_number": "2",
            "contract_date": "2026-09-06",
            "items": [{"order_item_id": 20, "product_name": "Washer", "quantity": 3, "unit_price_usd": 7}],
            "tasks": [{"title": "Готово", "is_completed": True}],
        })
        self.conn.commit()
        order = self.conn.execute("SELECT * FROM orders WHERE order_id=10").fetchone()
        item = self.conn.execute("SELECT * FROM order_items WHERE order_item_id=20").fetchone()
        task = self.conn.execute("SELECT * FROM order_tasks WHERE order_id=10").fetchone()
        self.assertEqual(order["total_price_usd"], 21)
        self.assertEqual(item["total_price_usd"], 21)
        self.assertEqual(task["title"], "Готово")

    def test_update_order_rejects_unknown_client_before_writing(self):
        with self.assertRaises(ValueError):
            update_order(self.conn, 10, {"name": "New", "client_id": 999, "items": [], "tasks": []})
        self.assertEqual(self.conn.execute("SELECT name FROM orders WHERE order_id=10").fetchone()[0], "Old")

    def test_update_part_persists_normalized_values(self):
        update_part(self.conn, 30, {"article": " GP-2 ", "original_name": " Bolt ", "unit_weight_kg": "1.5"})
        self.conn.commit()
        part = self.conn.execute("SELECT * FROM parts WHERE part_id=30").fetchone()
        self.assertEqual(part["article"], "GP-2")
        self.assertEqual(part["unit_weight_kg"], 1.5)

    def test_update_part_missing_article_does_not_write(self):
        with self.assertRaises(ValidationError):
            update_part(self.conn, 30, {"article": "", "original_name": "Bolt"})
        self.assertEqual(self.conn.execute("SELECT article FROM parts WHERE part_id=30").fetchone()[0], "GP-1")


if __name__ == "__main__":
    unittest.main()
