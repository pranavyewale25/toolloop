import unittest
from datetime import date, timedelta
from service import overlaps, validate_dates


class ReservationRulesTests(unittest.TestCase):
    def test_adjacent_day_ranges_do_not_overlap(self):
        self.assertFalse(overlaps("2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"))

    def test_shared_date_overlaps(self):
        self.assertTrue(overlaps("2026-01-01", "2026-01-03", "2026-01-03", "2026-01-04"))

    def test_reversed_range_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "after"):
            validate_dates((date.today()+timedelta(days=3)).isoformat(), (date.today()+timedelta(days=2)).isoformat())

    def test_too_long_range_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "31 calendar days"):
            validate_dates(date.today().isoformat(), (date.today()+timedelta(days=31)).isoformat())


if __name__ == "__main__":
    unittest.main()
