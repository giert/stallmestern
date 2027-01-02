"""Exercise the read-only checker with invented logger output only."""

import io
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / "check_log.py"
HEADER = b"Time, Dust, Relative loudness, CO2 (ppm), Temp (C), Humidity (%)\r\n"
CALENDAR = b"2026/2/3 4:5:6,2.50,0,705.00,-2.00,52.00\r\n"
UPTIME = b"0,0.00,14,612.00,0.00,48.50\r\n"


class CheckLogTests(unittest.TestCase):
    def check_copy(self, data, *options):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.csv"
            path.write_bytes(data)
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(CHECKER), *options, str(path)],
                capture_output=True, text=True,
            )
            self.assertEqual(path.read_bytes(), data)
            return result

    def test_missing_copy_is_not_created(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "missing.csv"
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(CHECKER), str(path)],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("expected a regular file", result.stderr)
            self.assertFalse(path.exists())

    def test_empty_copy_and_headers_without_data(self):
        empty = self.check_copy(b"")
        self.assertEqual(empty.returncode, 1)
        self.assertEqual(empty.stdout, "")
        self.assertEqual(empty.stderr, "Empty file (0 bytes). No logger header or data rows.\n")

        note = "Logger headers only. No data rows.\n"
        single = self.check_copy(HEADER)
        self.assertEqual(single.returncode, 0, single.stderr)
        self.assertEqual(single.stdout, note)
        repeated = self.check_copy(HEADER * 2, "--time-formats")
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertEqual(repeated.stdout, "Line 1: logger header.\nLine 2: logger header.\n" + note)

        populated = self.check_copy(HEADER + UPTIME + HEADER)
        self.assertEqual(populated.returncode, 0, populated.stderr)
        self.assertEqual(populated.stdout, "Header, field counts and line endings passed.\n")

    def test_quiet_rows_can_hide_a_retry_or_a_lost_reading(self):
        model = runpy.run_path(str(ROOT / "tests" / "test_timing.py"))
        sink_type = model["AppendSink"]
        write = model["write_measurement"]
        quiet = ("2.50", "0", "705.00", "-2.00", "52.00")
        middle = ((56, 2, 3, 4, 35, 6), 1_800_000)
        end = ((56, 2, 3, 5, 5, 6), 3_600_000)
        prior = HEADER + CALENDAR

        control = sink_type(limit=100)
        write(quiet, [end], control.write_file)
        self.assertEqual(control.data, CALENDAR.replace(b"4:5:6", b"5:5:6"))

        delayed = sink_type(limit=100)
        warnings = []
        opens = iter([False, True])

        def retry(row):
            return next(opens) and delayed.write_file(row)

        write(quiet, [middle, end], retry, warnings)
        self.assertEqual(warnings, ["could not open"])
        self.assertEqual(delayed.data, control.data)

        lost = sink_type(limit=0)
        write(("2.50", "407", *quiet[2:]), [middle], lost.write_file)
        self.assertEqual(lost.counts, [0])
        self.assertEqual(lost.echoes[0].split(",")[2], "407")
        lost.limit = 100
        write(quiet, [end], lost.write_file)
        self.assertEqual(lost.data, control.data)

        # The same bytes reach the checker in all three histories.
        result = self.check_copy(prior + control.data, "--time-formats")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Line 3: calendar format, +3600 s from previous line.", result.stdout)

        cut = sink_type(limit=len(control.data) - 3)
        write(quiet, [end], cut.write_file)
        self.assertEqual(cut.data, control.data[:-3])
        self.assertEqual(len(cut.data.split(b",")), 6)
        result = self.check_copy(prior + cut.data, "--time-formats")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.strip(),
                         "Line 3: possible truncated final row (missing CRLF).")

    def test_six_fields_can_hide_a_cut_inside_humidity(self):
        tail = UPTIME[:-3]  # The partial value 48.5 still looks numeric.
        self.assertEqual(len(tail.split(b",")), 6)
        result = self.check_copy(HEADER + CALENDAR + tail)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(),
                         "Line 3: possible truncated final row (missing CRLF).")

    def test_calendar_uptime_zero_and_restart_header(self):
        self.assertIn(b'"' + HEADER[:-2] + b'"',
                      (ROOT / "Stallmestern_Luftdings.ino").read_bytes())
        result = self.check_copy(HEADER + CALENDAR + HEADER + UPTIME)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_time_formats_calendar_rollover_and_restart_header(self):
        maximum = b"4294967295" + UPTIME[1:]
        data = HEADER + CALENDAR + maximum + UPTIME + maximum + HEADER + UPTIME
        result = self.check_copy(data, "--time-formats")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: calendar format.",
            "Line 3: uptime format (ms).",
            "Line 4: uptime format (ms), zero, lower than previous line. "
            "Interval unknown (possible rollover or restart).",
            "Line 5: uptime format (ms), +4294967295 ms from previous line. "
            "Recorded gap over 1 h. Missed readings unconfirmed. "
            "Joined uptime digits can mimic a real gap.",
            "Line 6: logger header.",
            "Line 7: uptime format (ms), zero.",
            "Header, field counts and line endings passed.",
        ])

    def test_uptime_drop_cannot_distinguish_rollover_from_restart(self):
        model = runpy.run_path(str(ROOT / "tests" / "test_timing.py"))
        readings = ("0.00", "14", "612.00", "0.00", "48.50")

        def row(ms):
            return model["measurement_row"](None, ms, readings)

        # A continuous counter crosses zero between the first two writes.
        wrap = 2**32
        continuous = model["AppendSink"](limit=100)
        continuous.println(model["CSV_HEADER"])
        for ms in (wrap - 30_000, wrap + 30_000, wrap + 90_000):
            continuous.println(row(ms))

        # A restart leaves the same bytes if the new header write accepts nothing.
        restarted = model["AppendSink"](limit=100)
        restarted.println(model["CSV_HEADER"])
        restarted.println(row(wrap - 30_000))
        restarted.limit = 0
        self.assertEqual(restarted.println(model["CSV_HEADER"]), 0)
        restarted.limit = 100
        restarted.println(row(30_000))
        restarted.println(row(90_000))
        self.assertEqual(continuous.data, restarted.data)

        report = self.check_copy(continuous.data, "--time-formats")
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertEqual(report.stderr, "")
        self.assertEqual(report.stdout.splitlines()[1:4], [
            "Line 2: uptime format (ms).",
            "Line 3: uptime format (ms), lower than previous line. "
            "Interval unknown (possible rollover or restart).",
            "Line 4: uptime format (ms), +60000 ms from previous line.",
        ])

    def test_uptime_differences_show_increases_and_repeats(self):
        hour = b"3600000" + UPTIME[1:]
        later = b"10800000" + UPTIME[1:]
        data = HEADER + UPTIME + hour + later + later
        plain = self.check_copy(data)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(plain.stdout, "Header, field counts and line endings passed.\n")
        report = self.check_copy(data, "--time-formats")
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertEqual(report.stdout.splitlines()[1:5], [
            "Line 2: uptime format (ms), zero.",
            "Line 3: uptime format (ms), +3600000 ms from previous line.",
            "Line 4: uptime format (ms), +7200000 ms from previous line. "
            "Recorded gap over 1 h. Missed readings unconfirmed. "
            "Joined uptime digits can mimic a real gap.",
            "Line 5: uptime format (ms), +0 ms from previous line, identical row bytes.",
        ])

    def test_uptime_differences_stop_at_bad_rows_and_clock_changes(self):
        data = (HEADER + UPTIME + b"bad\r\n" + UPTIME + CALENDAR + UPTIME
                + b"4294967296" + UPTIME[1:] + UPTIME)
        report = self.check_copy(data, "--time-formats")
        self.assertEqual(report.returncode, 1)
        self.assertIn("Line 3: expected six nonempty", report.stderr)
        self.assertEqual(report.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: uptime format (ms), zero.",
            "Line 4: uptime format (ms), zero.",
            "Line 5: calendar format.",
            "Line 6: uptime format (ms), zero.",
            "Line 7: unrecognized time format.",
            "Line 8: uptime format (ms), zero.",
        ])

    def test_calendar_gap_cannot_distinguish_clock_step_from_lost_write(self):
        model = runpy.run_path(str(ROOT / "tests" / "test_timing.py"))
        readings = ("2.50", "0", "705.00", "-2.00", "52.00")

        def export(*attempts):
            sink = model["AppendSink"](limit=100)
            for elapsed_hours, clock_hour, limit in attempts:
                sink.limit = limit
                clock = ((56, 2, 3, clock_hour, 5, 6), elapsed_hours * 3_600_000)
                model["write_measurement"](readings, [clock], sink.write_file)
            return HEADER + CALENDAR + sink.data

        # The first row is at 4:5:6. Each later attempt is one hour apart.
        last = (2, 6, 100)
        regular = export((1, 5, 100), last)
        control = self.check_copy(regular, "--time-formats")
        self.assertEqual(control.returncode, 0, control.stderr)
        self.assertEqual(control.stdout.count("+3600 s from previous line."), 2)

        stepped = export((1, 6, 100))
        lost = export((1, 5, 0), last)
        self.assertEqual(stepped, lost)
        self.assertEqual(lost, HEADER + CALENDAR + CALENDAR.replace(b"4:5:6", b"6:5:6"))
        report = self.check_copy(lost, "--time-formats")
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("Line 3: calendar format, +7200 s from previous line. "
                      "Recorded gap over 1 h. Missed readings unconfirmed.", report.stdout)

        # Only the middle timestamp and its comma survive before the next append.
        joined = export((1, 5, CALENDAR.index(b",") + 1), last)
        warning = self.check_copy(joined, "--time-formats")
        self.assertEqual(warning.returncode, 1)
        self.assertEqual(warning.stderr.strip(),
                         "Line 3: found 7 fields, expected 6. "
                         "Check for joined rows or extra commas.")
        self.assertEqual(warning.stdout.splitlines(),
                         ["Line 1: logger header.", "Line 2: calendar format."])

    def test_calendar_differences_stop_at_uptime_and_headers(self):
        hour = CALENDAR.replace(b"4:5:6", b"5:5:6")
        later = CALENDAR.replace(b"4:5:6", b"7:5:6")
        maximum = b"4294967295" + UPTIME[1:]
        data = (HEADER + CALENDAR + hour + later + maximum + UPTIME
                + CALENDAR.replace(b"4:5:6", b"8:5:6") + HEADER
                + CALENDAR.replace(b"4:5:6", b"9:5:6"))
        plain = self.check_copy(data)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(plain.stdout, "Header, field counts and line endings passed.\n")
        result = self.check_copy(data, "--time-formats")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: calendar format.",
            "Line 3: calendar format, +3600 s from previous line.",
            "Line 4: calendar format, +7200 s from previous line. "
            "Recorded gap over 1 h. Missed readings unconfirmed.",
            "Line 5: uptime format (ms).",
            "Line 6: uptime format (ms), zero, lower than previous line. "
            "Interval unknown (possible rollover or restart).",
            "Line 7: calendar format.",
            "Line 8: logger header.",
            "Line 9: calendar format.",
            "Header, field counts and line endings passed.",
        ])

    def test_calendar_differences_skip_invalid_dates_and_damaged_rows(self):
        impossible = CALENDAR.replace(b"2026/2/3", b"2026/2/29")
        data = HEADER + CALENDAR + impossible + CALENDAR + b"12" + HEADER + CALENDAR
        plain = self.check_copy(data)
        result = self.check_copy(data, "--time-formats")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, plain.stderr)
        self.assertIn("Line 5: logger header starts at byte 3.", result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: calendar format.",
            "Line 3: calendar format, invalid date.",
            "Line 4: calendar format.",
            "Line 6: calendar format.",
        ])

    def test_calendar_errors_before_new_year_leave_next_pair_comparable(self):
        def row(stamp):
            return stamp + UPTIME[1:]

        before = HEADER + row(b"2026/12/31 22:0:0")
        after = row(b"2027/1/1 0:0:0") + row(b"2027/1/1 1:0:0")
        control = self.check_copy(before + row(b"2026/12/31 23:0:0") + after,
                                  "--time-formats")
        self.assertEqual(control.returncode, 0, control.stderr)
        self.assertEqual(control.stdout.count("+3600 s from previous line."), 3)

        for stamp, issue in (
            (b"2026/12/32 23:0:0", "invalid date"),
            (b"2026/12/31 24:0:0", "invalid time of day"),
            (b"2026/12/32 23:60:0", "invalid date and time of day"),
        ):
            with self.subTest(stamp=stamp):
                data = before + row(stamp) + after
                report = self.check_copy(data, "--time-formats")
                self.assertEqual(report.returncode, 0, report.stderr)
                self.assertEqual(report.stdout.splitlines(), [
                    "Line 1: logger header.",
                    "Line 2: calendar format.",
                    f"Line 3: calendar format, {issue}.",
                    "Line 4: calendar format.",
                    "Line 5: calendar format, +3600 s from previous line.",
                    "Header, field counts and line endings passed.",
                ])

    def test_calendar_differences_across_midnight_repeat_and_reversal(self):
        before = b"2024/2/29 23:59:59" + UPTIME[1:]
        after = b"2024/3/1 0:0:0" + UPTIME[1:]
        result = self.check_copy(HEADER + before + after + after + before, "--time-formats")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[2:5], [
            "Line 3: calendar format, +1 s from previous line.",
            "Line 4: calendar format, +0 s from previous line, identical row bytes.",
            "Line 5: calendar format, -1 s from previous line.",
        ])

    def test_hourly_gap_after_damage_and_repeat(self):
        earlier = CALENDAR.replace(b"4:5:6", b"1:5:6")
        later = CALENDAR.replace(b"4:5:6", b"7:5:6")
        following = CALENDAR.replace(b"4:5:6", b"8:5:6")
        data = HEADER + earlier + b"bad\r\n" + CALENDAR * 2 + later + following
        plain = self.check_copy(data)
        report = self.check_copy(data, "--time-formats")
        self.assertEqual(plain.returncode, 1)
        self.assertEqual(report.returncode, 1)
        self.assertEqual(plain.stdout, "")
        self.assertEqual(report.stderr, plain.stderr)
        self.assertEqual(report.stderr.strip(),
                         "Line 3: expected six nonempty unquoted fields on one line.")
        self.assertEqual(report.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: calendar format.",
            "Line 4: calendar format.",
            "Line 5: calendar format, +0 s from previous line, identical row bytes.",
            "Line 6: calendar format, +10800 s from previous line. "
            "Recorded gap over 1 h. Missed readings unconfirmed.",
            "Line 7: calendar format, +3600 s from previous line.",
        ])

    def test_hourly_gap_uses_forward_differences_in_each_clock_unit(self):
        hour = CALENDAR.replace(b"4:5:6", b"5:5:6")
        over = CALENDAR.replace(b"4:5:6", b"6:5:7")
        counters = b"".join(ms + UPTIME[1:] for ms in (b"0", b"3600000", b"7200001", b"0"))
        report = self.check_copy(HEADER + CALENDAR + hour + over + CALENDAR + counters,
                                 "--time-formats")
        self.assertEqual(report.returncode, 0, report.stderr)
        gaps = [line for line in report.stdout.splitlines() if "Recorded gap" in line]
        self.assertEqual(gaps, [
            "Line 4: calendar format, +3601 s from previous line. "
            "Recorded gap over 1 h. Missed readings unconfirmed.",
            "Line 8: uptime format (ms), +3600001 ms from previous line. "
            "Recorded gap over 1 h. Missed readings unconfirmed. "
            "Joined uptime digits can mimic a real gap.",
        ])

    def test_repeated_timestamp_after_damage_and_clock_reversal(self):
        changed = CALENDAR.replace(b",0,", b",407,")
        earlier = CALENDAR.replace(b"4:5:6", b"3:5:6")
        data = HEADER + CALENDAR + b"bad\r\n" + CALENDAR + changed + earlier + CALENDAR
        plain = self.check_copy(data)
        report = self.check_copy(data, "--time-formats")
        self.assertEqual(plain.returncode, 1)
        self.assertEqual(report.returncode, 1)
        self.assertEqual(plain.stdout, "")
        self.assertEqual(report.stderr, plain.stderr)
        self.assertEqual(report.stderr.strip(),
                         "Line 3: expected six nonempty unquoted fields on one line.")
        self.assertEqual(report.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: calendar format.",
            "Line 4: calendar format.",
            "Line 5: calendar format, +0 s from previous line, bytes differ in column 3.",
            "Line 6: calendar format, -3600 s from previous line.",
            "Line 7: calendar format, +3600 s from previous line.",
        ])

    def test_repeated_timestamp_compares_bytes_including_formatting(self):
        padded = CALENDAR.replace(b"4:5:6", b"04:05:06").replace(b"52.00", b"52.0")
        changed = UPTIME.replace(b",14,", b",0,")
        data = HEADER + CALENDAR + padded + UPTIME + changed
        report = self.check_copy(data, "--time-formats")
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertEqual(report.stdout.splitlines()[2:5], [
            "Line 3: calendar format, +0 s from previous line, bytes differ in columns 1, 6.",
            "Line 4: uptime format (ms), zero.",
            "Line 5: uptime format (ms), zero, +0 ms from previous line, bytes differ in column 3.",
        ])

    def test_time_formats_preserve_warnings_and_skip_damaged_lines(self):
        data = (HEADER + b"25" + UPTIME[1:] + b"12" + HEADER + UPTIME
                + CALENDAR.replace(b"\r\n", b"\n") + UPTIME[:-3])
        plain = self.check_copy(data)
        result = self.check_copy(data, "--time-formats")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, plain.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 3)
        self.assertEqual(result.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: uptime format (ms).",
            "Line 4: uptime format (ms), zero.",
        ])

    def test_time_formats_leave_unknown_fields_unclassified(self):
        data = HEADER + b"4294967296" + UPTIME[1:] + b"unknown" + UPTIME[1:]
        result = self.check_copy(data, "--time-formats")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[1:3], [
            "Line 2: unrecognized time format.",
            "Line 3: unrecognized time format.",
        ])

    def test_restart_header_after_partial_uptime_still_has_six_fields(self):
        joined = b"12" + HEADER
        self.assertEqual(len(joined.split(b",")), 6)
        result = self.check_copy(HEADER + CALENDAR + joined + UPTIME)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(),
                         "Line 3: logger header starts at byte 3. "
                         "Check for an interrupted write before restart.")

    def test_short_write_and_restart_keep_the_next_timestamp_independent(self):
        first = CALENDAR.replace(b"4:5:6", b"8:5:6")
        second = CALENDAR.replace(b"4:5:6", b"9:5:6")
        prefix = HEADER + CALENDAR + b"12"
        intact = self.check_copy(prefix + HEADER + first + second, "--time-formats")
        self.assertEqual(intact.returncode, 1)
        self.assertEqual(intact.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: calendar format.",
            "Line 4: calendar format.",
            "Line 5: calendar format, +3600 s from previous line.",
        ])
        for ending, start in ((b"", 67), (b"\r", 68)):
            with self.subTest(ending=ending):
                data = prefix + HEADER[:-2] + ending + first + second
                report = self.check_copy(data, "--time-formats")
                self.assertEqual(report.returncode, 1)
                self.assertIn("Line 3: logger header starts at byte 3. "
                              f"Inspect bytes from position {start} on this line.", report.stderr)
                self.assertEqual(report.stdout.splitlines(), [
                    "Line 1: logger header.",
                    "Line 2: calendar format.",
                    "Line 4: calendar format.",
                ])

    def test_header_between_two_fragments_cannot_pass_as_a_reading(self):
        joined = b"12" + HEADER[:-2] + b"34\r\n"
        self.assertEqual(len(joined.split(b",")), 6)
        report = self.check_copy(HEADER + joined + UPTIME, "--time-formats")
        self.assertEqual(report.returncode, 1)
        self.assertIn("Line 2: logger header starts at byte 3.", report.stderr)
        self.assertEqual(report.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 3: uptime format (ms), zero.",
        ])

    def test_restart_header_position_after_each_short_prefix(self):
        problems = runpy.run_path(str(CHECKER))["problems"]
        for cut in range(1, len(CALENDAR)):
            with self.subTest(cut=cut):
                data = HEADER + CALENDAR[:cut] + HEADER + UPTIME[:-1]
                errors = list(problems(io.BytesIO(data)))
                if CALENDAR[:cut].endswith(b"\r"):
                    self.assertIn(f"Line 2: CR at byte {cut} is not followed by LF.", errors.pop(0))
                self.assertEqual(len(errors), 2)
                self.assertIn(f"Line 2: logger header starts at byte {cut + 1}.", errors[0])
                self.assertIn("Line 3: possible truncated final row", errors[1])

    def test_bytes_after_restart_header_between_complete_rows(self):
        for ending, start in ((b"", 65), (b"\r", 66)):
            for suffix in (b"12\r\n", UPTIME):
                with self.subTest(ending=ending, start=start, suffix=suffix):
                    joined = HEADER[:-2] + ending + suffix
                    result = self.check_copy(HEADER + CALENDAR + joined + UPTIME)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(result.stderr.strip(),
                                     "Line 3: expected CRLF after logger header. "
                                     f"Inspect bytes from position {start} on this line.")

    def test_damaged_first_header_ending_does_not_hide_later_cut(self):
        problems = runpy.run_path(str(CHECKER))["problems"]
        for first, warning in ((HEADER[:-2] + UPTIME, "position 65"),
                               (HEADER[:-1] + UPTIME, "position 66"),
                               (HEADER[:-2] + b"\n", "found LF")):
            with self.subTest(first=first):
                errors = list(problems(io.BytesIO(first + CALENDAR + UPTIME[:-1])))
                self.assertEqual(len(errors), 2)
                self.assertTrue(errors[0].startswith("Line 1:"))
                self.assertIn(warning, errors[0])
                self.assertIn("Line 3: possible truncated final row", errors[1])

    def test_header_at_eof_has_no_following_bytes_to_inspect(self):
        problems = runpy.run_path(str(CHECKER))["problems"]
        for tail in (HEADER[:-2], HEADER[:-1]):
            self.assertEqual(list(problems(io.BytesIO(HEADER + tail))),
                             ["Line 2: incomplete logger header ending (missing CRLF)."])

    def test_joined_header_and_cut_at_end_of_same_line(self):
        result = self.check_copy(HEADER + CALENDAR + HEADER[:-2] + UPTIME[:-1])
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.splitlines(), [
            "Line 3: expected CRLF after logger header. Inspect bytes from position 65 on this line.",
            "Line 3: possible truncated final row (missing CRLF).",
        ])

    def test_stray_cr_between_rows_and_inside_a_field(self):
        prefix = HEADER + UPTIME
        report = ("Line 3: CR at byte 41 is not followed by LF. "
                  "Inspect both sides before interpreting the row.")
        joined = self.check_copy(prefix + CALENDAR[:-1] + UPTIME + CALENDAR, "--time-formats")
        self.assertEqual(joined.returncode, 1)
        self.assertEqual(joined.stderr.splitlines(), [
            report,
            "Line 3: found 11 fields, expected 6. Check for joined rows or extra commas.",
        ])
        self.assertEqual(joined.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: uptime format (ms), zero.",
            "Line 4: calendar format.",
        ])
        cut = self.check_copy(prefix + CALENDAR[:-1] + UPTIME[:-3])
        self.assertEqual(cut.returncode, 1)
        self.assertEqual(cut.stderr.splitlines(), [
            report, "Line 3: possible truncated final row (missing CRLF).",
        ])
        inside = self.check_copy(prefix + UPTIME.replace(b"48.50", b"48.\r50"))
        self.assertEqual(inside.returncode, 1)
        self.assertIn("Line 3: CR at byte 26 is not followed by LF.", inside.stderr)

        control = self.check_copy(prefix + CALENDAR + UPTIME)
        self.assertEqual(control.returncode, 0, control.stderr)
        self.assertEqual(control.stderr, "")

    def test_join_can_leave_plausible_humidity_but_extra_fields(self):
        joined = CALENDAR[:-3] + UPTIME  # 52.0 followed by uptime 0
        self.assertEqual(joined.split(b",")[5], b"52.00")
        result = self.check_copy(HEADER + CALENDAR + joined)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(),
                         "Line 3: found 11 fields, expected 6. "
                         "Check for joined rows or extra commas.")

    def test_joined_uptime_and_real_two_hour_gap_are_indistinguishable(self):
        model = runpy.run_path(str(ROOT / "tests" / "test_timing.py"))
        readings = ("0.00", "14", "612.00", "0.00", "48.50")

        def export(attempts):
            sink = model["AppendSink"](limit=100)
            sink.println(model["CSV_HEADER"])
            for ms, limit in attempts:
                sink.limit = limit
                model["write_measurement"](readings, [(None, ms)], sink.write_file)
            return sink

        # The first digit of 72000 joins the full row starting with 210000.
        interrupted = export([(10_000, 100), (72_000, 1), (210_000, 100)])
        control = export([(10_000, 100), (7_210_000, 100)])
        self.assertEqual(interrupted.counts[-2], 1)
        self.assertEqual(interrupted.data, control.data)
        self.assertEqual(control.data, HEADER + b"10000" + UPTIME[1:] + b"7210000" + UPTIME[1:])

        plain = self.check_copy(interrupted.data)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        self.assertEqual(plain.stdout, "Header, field counts and line endings passed.\n")
        for sink in (interrupted, control):
            report = self.check_copy(sink.data, "--time-formats")
            self.assertEqual(report.returncode, 0)
            self.assertEqual(report.stderr, "")
            self.assertEqual(report.stdout.splitlines(), [
                "Line 1: logger header.",
                "Line 2: uptime format (ms).",
                "Line 3: uptime format (ms), +7200000 ms from previous line. "
                "Recorded gap over 1 h. Missed readings unconfirmed. "
                "Joined uptime digits can mimic a real gap.",
                "Header, field counts and line endings passed.",
            ])

    def test_join_inside_uptime_is_indistinguishable_from_one_row(self):
        next_row = b"19345" + UPTIME[1:]
        joined = b"12" + next_row
        self.assertEqual(joined, b"1219345,0.00,14,612.00,0.00,48.50\r\n")
        result = self.check_copy(HEADER + CALENDAR + joined)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_binary_nul_breaks_time_comparison_but_text_zero_passes(self):
        middle = b"60000" + UPTIME[1:]
        following = b"120000" + UPTIME[1:]
        control = self.check_copy(HEADER + UPTIME + middle.replace(b"14", b"0") + following,
                                  "--time-formats")
        self.assertEqual(control.returncode, 0, control.stderr)
        self.assertEqual(control.stdout.count("+60000 ms"), 2)

        damaged = middle.replace(b"14", b"\x00\x00")
        self.assertEqual(len(damaged.split(b",")), 6)
        data = HEADER + UPTIME + damaged + following
        plain = self.check_copy(data)
        report = self.check_copy(data, "--time-formats")
        self.assertEqual(plain.returncode, 1)
        self.assertEqual(report.returncode, 1)
        self.assertEqual(plain.stderr, report.stderr)
        self.assertEqual(report.stderr.splitlines(), [
            "Line 3: first NUL (0x00) at byte 12. Check against an unedited copy.",
        ])
        self.assertEqual(report.stdout.splitlines(), [
            "Line 1: logger header.",
            "Line 2: uptime format (ms), zero.",
            "Line 4: uptime format (ms).",
        ])

    def test_nul_positions_preserve_header_and_truncation_warnings(self):
        data = b"\x00" + HEADER[1:] + CALENDAR + b"12,\x00"
        report = self.check_copy(data, "--time-formats")
        self.assertEqual(report.returncode, 1)
        self.assertEqual(report.stdout.splitlines(), ["Line 2: calendar format."])
        self.assertEqual(report.stderr.splitlines(), [
            "Line 1: first NUL (0x00) at byte 1. Check against an unedited copy.",
            "Line 1: expected the exact logger header ending in CRLF. "
            "Checking later lines against the logger format.",
            "Line 3: first NUL (0x00) at byte 4. Check against an unedited copy.",
            "Line 3: possible truncated final row (missing CRLF).",
        ])

    def test_mixed_export_reports_each_observable_problem_in_order(self):
        damaged_header = HEADER[:-3] + b"\r\n"
        joined = b"12" + HEADER[:-2] + b"\n"
        ambiguous = b"12" + b"19345" + UPTIME[1:]
        data = damaged_header + joined + CALENDAR + ambiguous + UPTIME[:-3]
        result = self.check_copy(data)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.splitlines(), [
            "Line 1: expected the exact logger header ending in CRLF. "
            "Checking later lines against the logger format.",
            "Line 2: expected CRLF, found LF.",
            "Line 2: logger header starts at byte 3. "
            "Check for an interrupted write before restart.",
            "Line 5: possible truncated final row (missing CRLF).",
        ])

    def test_lf_conversion_alone_only_reports_line_endings(self):
        data = (HEADER + CALENDAR + HEADER + UPTIME).replace(b"\r\n", b"\n")
        result = self.check_copy(data)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.splitlines(), [
            "Line 1: expected CRLF after logger header, found LF.",
            "Line 2: expected CRLF, found LF.",
            "Line 3: expected CRLF after logger header, found LF.",
            "Line 4: expected CRLF, found LF.",
            "All 4 lines end in LF. Line endings may have been converted. "
            "Compare with an unedited copy.",
        ])

    def test_lf_prefix_cannot_explain_an_unterminated_last_value(self):
        converted = (HEADER + CALENDAR + UPTIME).replace(b"\r\n", b"\n")
        for cut, tail in ((1, b"48.50"), (2, b"48.5")):
            with self.subTest(cut=cut):
                data = converted[:-cut]
                self.assertTrue(data.endswith(tail))
                report = self.check_copy(data, "--time-formats")
                self.assertEqual(report.returncode, 1)
                self.assertEqual(report.stdout, "")
                self.assertEqual(report.stderr.splitlines(), [
                    "Line 1: expected CRLF after logger header, found LF.",
                    "Line 2: expected CRLF, found LF.",
                    "Line 3: possible truncated final row (missing CRLF).",
                    "Lines 1-2 end in LF. Line 3 has no complete ending. "
                    "Compare its final bytes with an unedited copy.",
                ])

    def test_mixed_endings_do_not_suggest_file_wide_conversion(self):
        prefix = (HEADER + UPTIME).replace(b"\r\n", b"\n")
        report = self.check_copy(prefix + CALENDAR + UPTIME[:-3])
        self.assertEqual(report.returncode, 1)
        self.assertEqual(report.stderr.splitlines(), [
            "Line 1: expected CRLF after logger header, found LF.",
            "Line 2: expected CRLF, found LF.",
            "Line 4: possible truncated final row (missing CRLF).",
        ])

    def test_every_nonempty_short_prefix_and_invalid_structure(self):
        problems = runpy.run_path(str(CHECKER))["problems"]
        for cut in range(1, len(UPTIME)):
            with self.subTest(cut=cut):
                errors = list(problems(io.BytesIO(HEADER + CALENDAR + UPTIME[:cut])))
                self.assertEqual(len(errors), 1)
                self.assertIn("Line 3: possible truncated final row", errors[0])
        for data in (b"", HEADER[1:], HEADER[:-1], HEADER + UPTIME.replace(b"\r\n", b"\n"),
                     HEADER + b'0,1,2,3,4,"5"\r\n', HEADER + b"0,1,2,3,4,\r5\r\n",
                     HEADER + b"0,1,2,3,4\r\n", HEADER + b"0,1,2,3,4,\r\n",
                     HEADER + b"0,1,2,3,4,5,6\r\n"):
            with self.subTest(data=data):
                self.assertTrue(list(problems(io.BytesIO(data))))


if __name__ == "__main__":
    unittest.main()
