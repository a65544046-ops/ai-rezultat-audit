from datetime import date
import unittest

from kontur_osv import osv_period


class ReportPeriodTests(unittest.TestCase):
    def test_end_is_exclusive_and_start_remains_in_reporting_year(self):
        for day, expected in [
            ("2026-12-13", "2026-12-14"),
            ("2026-12-31", "2027-01-01"),
            ("2028-02-28", "2028-02-29"),
            ("2028-02-29", "2028-03-01"),
            ("2026-06-30", "2026-07-01"),
        ]:
            with self.subTest(day=day):
                period = osv_period(date.fromisoformat(day))
                self.assertEqual(date(**period["periodFrom"]), date(int(day[:4]), 1, 1))
                self.assertEqual(date(**period["periodTo"]), date.fromisoformat(expected))
