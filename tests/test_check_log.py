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
    def check_copy(self, data):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.csv"
            path.write_bytes(data)
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(CHECKER), str(path)],
                capture_output=True, text=True,
            )
            self.assertEqual(path.read_bytes(), data)
            return result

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

    def test_restart_header_after_partial_uptime_still_has_six_fields(self):
        joined = b"12" + HEADER
        self.assertEqual(len(joined.split(b",")), 6)
        result = self.check_copy(HEADER + CALENDAR + joined + UPTIME)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(),
                         "Line 3: logger header starts at byte 3. "
                         "Check for an interrupted write before restart.")

    def test_restart_header_position_after_each_short_prefix(self):
        problems = runpy.run_path(str(CHECKER))["problems"]
        for cut in range(1, len(CALENDAR)):
            with self.subTest(cut=cut):
                data = HEADER + CALENDAR[:cut] + HEADER + UPTIME[:-1]
                errors = list(problems(io.BytesIO(data)))
                self.assertEqual(len(errors), 2)
                self.assertIn(f"Line 2: logger header starts at byte {cut + 1}.", errors[0])
                self.assertIn("Line 3: possible truncated final row", errors[1])

    def test_join_can_leave_plausible_humidity_but_extra_fields(self):
        joined = CALENDAR[:-3] + UPTIME  # 52.0 followed by uptime 0
        self.assertEqual(joined.split(b",")[5], b"52.00")
        result = self.check_copy(HEADER + CALENDAR + joined)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(),
                         "Line 3: found 11 fields, expected 6. "
                         "Check for joined rows or extra commas.")

    def test_join_inside_uptime_is_indistinguishable_from_one_row(self):
        next_row = b"19345" + UPTIME[1:]
        joined = b"12" + next_row
        self.assertEqual(joined, b"1219345,0.00,14,612.00,0.00,48.50\r\n")
        result = self.check_copy(HEADER + CALENDAR + joined)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")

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
