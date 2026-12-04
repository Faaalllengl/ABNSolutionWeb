import sqlite3
import unittest
from unittest.mock import patch

import server


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE order_items (
                order_item_id INTEGER PRIMARY KEY, order_id INTEGER, line_number INTEGER,
                product_name TEXT, russian_name TEXT, part_id INTEGER
            );
            CREATE TABLE identification_act_parts (act_id INTEGER, part_id INTEGER);
            CREATE TABLE identification_acts (act_id INTEGER, name TEXT);
        """)

    def tearDown(self):
        self.conn.close()

    def add_items(self, count):
        self.conn.executemany(
            "INSERT INTO order_items VALUES (?, 1, ?, ?, NULL, NULL)",
            [(index, index, f"Part {index}") for index in range(1, count + 1)],
        )

    @patch("server.translate_part_name")
    def test_rejects_orders_over_translation_limit(self, translate):
        self.add_items(server.MAX_TRANSLATION_ITEMS + 1)
        with self.assertRaisesRegex(ValueError, "не более 20 позиций"):
            server.translate_order_items(self.conn, 1)
        translate.assert_not_called()

    @patch("server.load_translation_settings", return_value={"api_key": "mock", "model": "mock", "dictionary": ""})
    @patch("server.translate_part_name", return_value="Перевод")
    def test_loads_settings_once_for_the_operation(self, translate, load_settings):
        self.add_items(3)
        result = server.translate_order_items(self.conn, 1)
        self.assertEqual(result["translated"], 3)
        load_settings.assert_called_once_with()
        self.assertTrue(all(call.args[1] == load_settings.return_value for call in translate.call_args_list))

    @patch("server.load_translation_settings", return_value={"api_key": "mock", "model": "mock", "dictionary": ""})
    @patch("server.translate_part_name")
    def test_deadline_returns_translated_and_untranslated_counts(self, translate, _load_settings):
        self.add_items(3)
        clock = [0]

        def translate_one(name, settings, timeout):
            clock[0] = server.TRANSLATION_OPERATION_TIMEOUT_SECONDS + 1
            return "Перевод"

        translate.side_effect = translate_one
        with patch("server.time.monotonic", side_effect=lambda: clock[0]):
            result = server.translate_order_items(self.conn, 1)
        self.assertTrue(result["timed_out"])
        self.assertEqual(result["translated"], 1)
        self.assertEqual(result["failed"], 2)
        self.assertEqual(result["items"][0]["russian_name"], "Перевод")

    @patch("server.load_translation_settings", return_value={"api_key": "mock", "model": "mock", "dictionary": ""})
    @patch("server.translate_part_name", side_effect=["Перевод", "", "Перевод"])
    def test_failed_items_do_not_discard_partial_translations(self, _translate, _load_settings):
        self.add_items(3)
        result = server.translate_order_items(self.conn, 1)
        self.assertEqual(result["translated"], 2)
        self.assertEqual(result["failed"], 1)
        self.assertFalse(result["timed_out"])


if __name__ == "__main__":
    unittest.main()
