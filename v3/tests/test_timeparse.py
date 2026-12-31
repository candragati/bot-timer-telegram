"""Pure-function tests for ``/set`` time parsing."""
from __future__ import annotations

import datetime as dt
import unittest

from timerbot.domain.timeparse import (
    InvalidUnitError,
    duration_seconds,
    format_duration,
    parse_interval,
    parse_schedule,
    seconds_until_clock,
    seconds_until_datetime,
)

NOW = dt.datetime(2026, 12, 31, 10, 0, 0)


class DurationTests(unittest.TestCase):
    def test_plain_number_is_seconds(self) -> None:
        self.assertEqual(duration_seconds("5"), ("ok", 5))

    def test_unit_suffixes(self) -> None:
        self.assertEqual(duration_seconds("5s"), ("ok", 5))
        self.assertEqual(duration_seconds("5d"), ("ok", 5))
        self.assertEqual(duration_seconds("5m"), ("ok", 300))
        self.assertEqual(duration_seconds("5h"), ("ok", 18000))
        self.assertEqual(duration_seconds("2j"), ("ok", 7200))

    def test_unknown_unit(self) -> None:
        self.assertEqual(duration_seconds("5x"), ("bad_unit", None))

    def test_not_a_duration(self) -> None:
        self.assertEqual(duration_seconds("13:00:00"), ("not_duration", None))
        self.assertEqual(duration_seconds("2018-12-11"), ("not_duration", None))


class ClockTests(unittest.TestCase):
    def test_clock_today(self) -> None:
        self.assertEqual(seconds_until_clock(["13:00:00"], NOW), 3 * 3600 + 1)

    def test_clock_without_seconds(self) -> None:
        self.assertEqual(seconds_until_clock(["11:30"], NOW), 90 * 60 + 1)

    def test_clock_invalid(self) -> None:
        self.assertIsNone(seconds_until_clock(["25:99:99"], NOW))
        self.assertIsNone(seconds_until_clock(["abc"], NOW))

    def test_datetime(self) -> None:
        expected = int(
            (dt.datetime(2027, 1, 1, 0, 0, 0) - NOW).total_seconds()
        ) + 1
        self.assertEqual(seconds_until_datetime(["2027-01-01", "00:00:00"], NOW), expected)

    def test_datetime_invalid(self) -> None:
        self.assertIsNone(seconds_until_datetime(["2027-13-40", "00:00:00"], NOW))
        self.assertIsNone(seconds_until_datetime(["2027-01-01"], NOW))


class ParseScheduleTests(unittest.TestCase):
    def test_duration_keeps_remaining_message(self) -> None:
        schedule = parse_schedule(["5m", "minum", "obat"], NOW)
        self.assertEqual(schedule.due_seconds, 300)
        self.assertEqual(schedule.message, "minum obat")

    def test_clock_message(self) -> None:
        schedule = parse_schedule(["13:00:00", "sholat"], NOW)
        self.assertEqual(schedule.due_seconds, 3 * 3600 + 1)
        self.assertEqual(schedule.message, "sholat")

    def test_datetime_message_skips_date_and_time(self) -> None:
        schedule = parse_schedule(["2027-01-01", "00:00:00", "tahun", "baru"], NOW)
        self.assertEqual(schedule.message, "tahun baru")

    def test_bad_unit_raises(self) -> None:
        with self.assertRaises(InvalidUnitError):
            parse_schedule(["5x", "halo"], NOW)

    def test_garbage_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            parse_schedule(["besok", "pagi"], NOW)

    def test_empty_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            parse_schedule([], NOW)


class IntervalTests(unittest.TestCase):
    def test_interval_accepts_durations(self) -> None:
        self.assertEqual(parse_interval("5"), 5)
        self.assertEqual(parse_interval("5s"), 5)
        self.assertEqual(parse_interval("2m"), 120)
        self.assertEqual(parse_interval("1h"), 3600)
        self.assertEqual(parse_interval("1j"), 3600)

    def test_interval_accepts_clock_form(self) -> None:
        self.assertEqual(parse_interval("00:05"), 300)
        self.assertEqual(parse_interval("00:05:00"), 300)
        self.assertEqual(parse_interval("01:00:30"), 3630)

    def test_interval_rejects_garbage(self) -> None:
        with self.assertRaises(ValueError):
            parse_interval("5x")
        with self.assertRaises(ValueError):
            parse_interval("besok")

    def test_format_duration(self) -> None:
        self.assertEqual(format_duration(5), "5s")
        self.assertEqual(format_duration(60), "1m")
        self.assertEqual(format_duration(90), "1m30s")
        self.assertEqual(format_duration(3600), "1h")
        self.assertEqual(format_duration(5400), "1h30m")


if __name__ == "__main__":
    unittest.main()
