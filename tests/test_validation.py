import unittest

from services.validation import ValidationError, validate_order_update, validate_part_update, validate_upload


class ValidationTests(unittest.TestCase):
    def valid_order(self, **overrides):
        payload = {
            "name": "Тестовый заказ",
            "order_date": "2026-09-06",
            "client_id": 1,
            "contract_number": "01326",
            "contract_date": "2026-09-06",
            "delivery_city": "Уральск",
            "packing": "Коробка",
            "items": [{"order_item_id": 7, "product_name": "Part", "quantity": 2, "unit_price_usd": 10}],
            "tasks": [{"title": "Проверить", "is_completed": False}],
        }
        payload.update(overrides)
        return payload

    def test_order_total_is_calculated_on_server(self):
        item = validate_order_update(self.valid_order(items=[{
            "order_item_id": 7, "product_name": "Part", "quantity": "2", "unit_price_usd": "10.555",
            "total_price_usd": 999999,
        }]))["items"][0]
        self.assertEqual(item["total_price_usd"], 21.11)

    def test_zero_weight_is_a_valid_filled_value(self):
        order_item = validate_order_update(self.valid_order(items=[{
            "order_item_id": 7, "product_name": "Part", "quantity": 2,
            "unit_price_usd": 10, "unit_weight_kg": "0",
        }]))["items"][0]
        part = validate_part_update({"article": "GP-1", "original_name": "Washer", "unit_weight_kg": 0})
        self.assertEqual(order_item["unit_weight_kg"], 0)
        self.assertEqual(order_item["total_weight_kg"], 0)
        self.assertEqual(part["unit_weight_kg"], 0)

    def test_order_status_is_not_part_of_normalized_order(self):
        normalized = validate_order_update(self.valid_order(status="deleted"))
        self.assertNotIn("status", normalized)

    def test_invalid_numbers_and_dates_are_rejected(self):
        with self.assertRaises(ValidationError):
            validate_order_update(self.valid_order(order_date="06.09.2026"))
        with self.assertRaises(ValidationError):
            validate_order_update(self.valid_order(items=[{"order_item_id": 1, "quantity": 0, "unit_price_usd": 1}]))

    def test_part_requires_identity_fields(self):
        with self.assertRaises(ValidationError):
            validate_part_update({"article": ""})

    def test_part_normalizes_optional_fields(self):
        part = validate_part_update({"article": " GP-1 ", "original_name": " Washer ", "unit_weight_kg": "0.25"})
        self.assertEqual(part["article"], "GP-1")
        self.assertEqual(part["unit_weight_kg"], 0.25)
        self.assertIsNone(part["russian_name"])

    def test_upload_limits_extension_and_size(self):
        validate_upload("price.pdf", 100, extension=".pdf")
        with self.assertRaises(ValidationError):
            validate_upload("price.exe", 100, extension=".pdf")
        with self.assertRaises(ValidationError):
            validate_upload("price.pdf", 26 * 1024 * 1024, extension=".pdf")


if __name__ == "__main__":
    unittest.main()
