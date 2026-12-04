import unittest

from server import format_date_en_contract, format_date_ru_contract, money_words


class ContractFormattingTests(unittest.TestCase):
    def test_contract_dates_are_localized(self):
        self.assertEqual(format_date_ru_contract("2026-09-06"), "«06» сентября 2026 г.")
        self.assertEqual(format_date_en_contract("2026-09-06"), "September 6, 2026")

    def test_english_amount_is_generated_from_actual_total(self):
        ru, en = money_words(6200.49)
        self.assertEqual(en, "Six thousand two hundred US dollars and forty-nine cents.")
        self.assertIn("тысяч", ru)


if __name__ == "__main__":
    unittest.main()
