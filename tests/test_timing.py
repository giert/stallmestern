"""Offline logger models using synthetic inputs and in-memory rows only."""

import csv
import io
import unittest
from pathlib import Path
from typing import NamedTuple


CSV_HEADER = "Time, Dust, Relative loudness, CO2 (ppm), Temp (C), Humidity (%)"
CSV_HEADER_LINE = CSV_HEADER.encode("ascii") + b"\r\n"
INTERVAL_MS = 6_000
UINT32 = 1 << 32  # Elapsed time from the current anchor must fit in one cycle.


class DustWindow(NamedTuple):
    elapsed_ms: int
    low_us: int

    def sketch_percent(self):
        return self.low_us / (INTERVAL_MS * 10.0)

    def elapsed_percent(self):
        return 100 * self.low_us / (self.elapsed_ms * 1_000)


class SketchLoop:
    """Capture the inputs to the dust curve in memory, before CSV formatting."""

    def __init__(self, start_ms=0, write_delay=None):
        self.previous_ms = start_ms
        self.low_us = 0
        self.windows = []
        self.write_delay = write_delay

    def pulse(self, end_ms, low_us, write_ms=0):
        # millis() is checked after pulseIn returns, even for a timeout (zero).
        self.low_us += low_us
        elapsed_ms = (end_ms - self.previous_ms) % UINT32
        if elapsed_ms > INTERVAL_MS:
            self.windows.append(DustWindow(elapsed_ms, self.low_us))
            self.low_us = 0
            if self.write_delay is not None:
                write_ms += self.write_delay(end_ms)
            self.previous_ms = (end_ms + write_ms) % UINT32


def startup_trace(serial, storage, opens):
    """Use finite readiness replies. Exhaustion marks a wait, not a timeout."""
    events = []
    for step, replies, warning in (
        ("Serial", serial, None),
        ("SD.begin", storage, "SD failure"),
        ("createFile", opens, "could not open"),
    ):
        for attempt, ready in enumerate(replies, start=1):
            events.append(step)
            if ready:
                break
            if attempt == 1 and warning:
                events.append(warning)
        else:
            events.append(f"waiting on {step}")
            return events
        if step == "Serial":
            events.append("starter opp")
    events.extend(["header attempted", "setupDust"])
    return events


class StartupTests(unittest.TestCase):
    def test_serial_false_keeps_storage_unreached(self):
        self.assertEqual(startup_trace([False, False], [True], [True]),
                         ["Serial", "Serial", "waiting on Serial"])

    def test_sd_failure_warns_once_before_retrying_without_open(self):
        self.assertEqual(startup_trace([True], [False, False], [True]), [
            "Serial", "starter opp", "SD.begin", "SD failure", "SD.begin",
            "waiting on SD.begin",
        ])

    def test_file_open_can_block_after_storage_succeeds(self):
        self.assertEqual(startup_trace([True], [True], [False, False]), [
            "Serial", "starter opp", "SD.begin", "createFile", "could not open",
            "createFile", "waiting on createFile",
        ])

    def test_immediate_and_recovered_starts_reach_sensor_setup_once(self):
        ready = startup_trace([True], [True], [True])
        self.assertEqual(ready, ["Serial", "starter opp", "SD.begin", "createFile",
                                 "header attempted", "setupDust"])
        recovered = startup_trace([False, True], [False, False, True], [False, True])
        self.assertEqual(recovered, [
            "Serial", "Serial", "starter opp", "SD.begin", "SD failure",
            "SD.begin", "SD.begin", "createFile", "could not open", "createFile",
            "header attempted", "setupDust",
        ])


def measurement_row(rtc, uptime_ms, readings):
    """Model getTime() and the CSV join with preformatted sensor fields."""
    if rtc is None:  # RTC.read failed, whether the chip was stopped or missing.
        timestamp = str(uptime_ms % UINT32)
    else:
        year_since_1970, month, day, hour, minute, second = rtc
        timestamp = f"{1970 + year_since_1970}/{month}/{day} {hour}:{minute}:{second}"
    return ",".join((timestamp, *readings))


def write_measurement(readings, clock_samples, write_file, warnings=None):
    """Model writeMeasurement with one sample and a bounded fake clock."""
    for attempt, (rtc, uptime_ms) in enumerate(clock_samples):
        if write_file(measurement_row(rtc, uptime_ms, readings)):
            return
        if attempt == 0 and warnings is not None:
            warnings.append("could not open")
    raise AssertionError("No successful open before the fake clock ran out")


class AppendSink:
    """Every open succeeds. Each println accepts at most limit bytes, including CRLF."""

    def __init__(self, limit):
        self.limit = limit
        self.data = bytearray()
        self.counts = []
        self.echoes = []

    def println(self, text):
        line = text.encode("ascii") + b"\r\n"
        accepted = line[:self.limit]
        self.data.extend(accepted)
        self.counts.append(len(accepted))
        return len(accepted)

    def write_file(self, text):
        # The sketch ignores the count, echoes the requested text and reports success.
        self.println(text)
        self.echoes.append(text)
        return True


class InterruptedAppendTests(unittest.TestCase):
    first = "12345,12.30,407,825.50,-3.25,61.00"
    second = "19345,14.60,512,901.25,4.50,58.20"
    first_line = first.encode("ascii") + b"\r\n"
    second_line = second.encode("ascii") + b"\r\n"

    def test_zero_and_full_writes_both_report_success_and_leave_complete_lines(self):
        prior = CSV_HEADER_LINE + self.first_line
        for accepted in (0, len(self.second_line)):
            with self.subTest(accepted=accepted):
                sink = AppendSink(limit=accepted)
                sink.data.extend(prior)
                self.assertTrue(sink.write_file(self.second))
                self.assertEqual(sink.echoes, [self.second])
                self.assertEqual(sink.counts, [accepted])
                self.assertTrue(sink.data.endswith(b"\r\n"))

                # A successful header append on restart leaves both files parseable.
                sink.limit = len(CSV_HEADER_LINE)
                sink.println(CSV_HEADER)
                self.assertEqual(sink.data, prior + self.second_line[:accepted] + CSV_HEADER_LINE)
                rows = list(csv.reader(sink.data.decode("ascii").splitlines(), strict=True))
                self.assertTrue(all(len(row) == 6 for row in rows))
                self.assertEqual(rows.count(self.second.split(",")), int(accepted > 0))

    def test_two_startups_append_the_header_at_the_existing_end(self):
        header = CSV_HEADER_LINE
        cases = (
            (len(self.first_line), [CSV_HEADER, self.first, CSV_HEADER]),
            (9, [CSV_HEADER, "12345,12." + CSV_HEADER]),
            (2, [CSV_HEADER, "12" + CSV_HEADER]),
            (len(self.first_line) - 2, [CSV_HEADER, self.first + CSV_HEADER]),
        )
        for cut, expected_rows in cases:
            with self.subTest(sample_bytes=cut):
                # Model two successful createFile() opens in append mode.
                sink = AppendSink(limit=len(header))
                sink.println(CSV_HEADER)
                sink.limit = cut
                sink.write_file(self.first)
                original = bytes(sink.data)
                self.assertEqual(original, header + self.first_line[:cut])

                sink.limit = len(header)
                sink.println(CSV_HEADER)
                self.assertEqual(sink.data, original + header)
                stream = io.StringIO(sink.data.decode("ascii"), newline="")
                self.assertEqual(list(csv.reader(stream, strict=True)),
                                 [row.split(",") for row in expected_rows])

    def test_different_sample_after_interruption(self):
        cases = (
            (2, [6]),                            # Inside the uptime field.
            (9, [7]),                            # Inside the dust field.
            (len(self.first_line) - 2, [11]),    # No terminator.
            (len(self.first_line) - 1, [6, 6]),  # CSV reader accepts bare CR.
            (len(self.first_line), [6, 6]),
        )
        for cut, widths in cases:
            with self.subTest(cut=cut):
                sink = AppendSink(limit=cut)
                sink.write_file(self.first)
                sink.limit = len(self.second_line)
                sink.write_file(self.second)
                self.assertEqual(sink.data, self.first_line[:cut] + self.second_line)

                stream = io.StringIO(sink.data.decode("ascii"), newline="")
                rows = list(csv.reader(stream, strict=True))
                self.assertEqual([len(row) for row in rows], widths)
                if cut == 2:
                    # A plausible unsigned timestamp with the second sample's readings.
                    self.assertEqual(rows, [["1219345", *self.second.split(",")[1:]]])
                elif len(rows) == 2:
                    self.assertEqual(rows, [self.first.split(","), self.second.split(",")])


class TimingTests(unittest.TestCase):
    def test_sketch_assumptions(self):
        # Flag changes to the modeled statements. This does not execute firmware.
        source = Path(__file__).resolve().parents[1] / "Stallmestern_Luftdings.ino"
        lines = source.read_text(encoding="utf-8").splitlines()
        uncommented = " ".join(line.partition("//")[0] for line in lines)
        code = " ".join(uncommented.split())
        self.assertIn(f"#define INTERVAL_MS {INTERVAL_MS} ", code)
        self.assertIn("unsigned long prevMeasureMillis = 0;", code)
        self.assertEqual(code.count("prevMeasureMillis ="), 2,
                         "Review the startup and post-write clock anchors")
        self.assertIn("lowpulseoccupancy += pulseIn(DUST_PIN, LOW); "
                      "if (millis() - prevMeasureMillis > INTERVAL_MS)", code)
        self.assertIn("writeMeasurement(readDust() + readLoudness() + readAir()); "
                      "prevMeasureMillis = millis();", code)
        self.assertIn("lowpulseoccupancy / (INTERVAL_MS * 10.0)", code)
        self.assertIn("lowpulseoccupancy = 0; return commaValue((String) concentration);", code)
        self.assertIn("String readLoudness() { "
                      "return commaValue((String) analogRead(LOUDNESS_PIN)); }", code)

        self.assertIn("if (RTC.read(tm)) { return (String) tmYearToCalendar(tm.Year) + "
                      "'/' + tm.Month + '/' + tm.Day + ' ' + tm.Hour + ':' + "
                      "tm.Minute + ':' + tm.Second; } else {", code)
        self.assertIn("return (String) millis();", code)
        self.assertIn("void setup() { setupLED(); setupSerial(); setupStorage(); "
                      "setupFile(); setupDust(); setupLoudness(); setupAir();", code)
        self.assertIn("void setupSerial() { setBlocking(WHITE); Wire.begin(); "
                      "Serial.begin(9600); while (!Serial); delay(200); "
                      'Serial.println(F("Stallmestern Luftdings starter opp"));', code)
        self.assertIn("void setupStorage() { setBlocking(BLUE); pinMode(SS, OUTPUT); "
                      'if (!SD.begin(SS)) { Serial.println(F("Error : SD failure, '
                      'push the reset button")); while (!SD.begin(SS)); } }', code)
        self.assertIn("void setupFile() { setBlocking(RED); if (!createFile()) { "
                      'Serial.println((String) F("Error : could not open ") + FILE_NAME); '
                      "while (!createFile()); } }", code)
        self.assertIn("void setBlocking(int color){ digitalWrite(LED_BUILTIN, LOW); }", code)
        self.assertIn("void setupDust() { pinMode(DUST_PIN, INPUT); "
                      'Serial.println(F("Støvsensor startet"));', code)
        self.assertIn("bool createFile(){ File file = SD.open(FILE_NAME, FILE_WRITE); "
                      f'if (file) {{ file.println((String) F("{CSV_HEADER}")); '
                      "file.close(); return true; } return false;", code)
        self.assertIn("void writeMeasurement(String measurements) { "
                      "if (!writeFile(getTime() + measurements)) { "
                      'Serial.println((String) F("Error : could not open ") + FILE_NAME); '
                      "while(!writeFile(getTime() + measurements)); } }", code)
        self.assertIn("bool writeFile(String text){ "
                      "File file = SD.open(FILE_NAME, FILE_WRITE); if (file) { "
                      "file.println(text); file.close(); Serial.println(text); "
                      "return true; } return false;", code)
        self.assertIn("return ',' + value;", code)
        self.assertIn("return commaValue((String) results[0]) + commaValue((String) "
                      "results[1]) + commaValue((String) results[2]);", code)

    def test_rtc_failure_changes_only_the_first_csv_field(self):
        readings = ("12.30", "407", "825.50", "-3.25", "61.00")
        uptime_ms = 4_000_000_123  # Retain unsigned milliseconds, including the last 123.
        calendar = measurement_row((56, 1, 9, 8, 4, 2), uptime_ms, readings)
        fallback = measurement_row(None, uptime_ms, readings)

        self.assertEqual(calendar.split(","), ["2026/1/9 8:4:2", *readings])
        self.assertEqual(fallback.split(","), ["4000000123", *readings])
        self.assertEqual(measurement_row(None, UINT32, readings).split(","), ["0", *readings])

    def test_failed_open_retries_timestamp_and_keeps_one_sample(self):
        readings = ("12.30", "407", "825.50", "-3.25", "61.00")
        first = ((56, 1, 9, 8, 4, 2), 12_345)
        for retry_rtc, expected in (((56, 1, 9, 8, 4, 7), "2026/1/9 8:4:7"),
                                    (None, "17345")):
            with self.subTest(retry_time=expected):
                attempts = []
                saved = []

                def write_file(row):
                    attempts.append(row)
                    if len(attempts) == 1:
                        return False  # Open failed before any bytes were written.
                    saved.append(row)
                    return True

                write_measurement(readings, [first, (retry_rtc, 17_345)], write_file)
                self.assertEqual([row.split(",") for row in attempts],
                                 [["2026/1/9 8:4:2", *readings], [expected, *readings]])
                self.assertEqual(saved, [attempts[1]])

    def test_runtime_open_retries_pause_pulse_collection(self):
        # Synthetic attempt times, not a retry cadence imposed by the sketch.
        for ready_ms in (0, 18_200):
            with self.subTest(ready_ms=ready_ms):
                captures, attempts, warnings = [], [], []
                sink = AppendSink(limit=100)

                def write_delay(captured_at):
                    captures.append(captured_at)
                    # Use the capture number as a marker for the original sample.
                    readings = (str(len(captures)), "407", "825.50", "-3.25", "61.00")

                    def clock():
                        for ms in (captured_at, 10_000, 15_000, 18_200):
                            if ms >= captured_at:
                                attempts.append(ms)
                                yield None, ms

                    def try_open(row):
                        return attempts[-1] >= ready_ms and sink.write_file(row)

                    write_measurement(readings, clock(), try_open, warnings)
                    return attempts[-1] - captured_at

                loop = SketchLoop(write_delay=write_delay)
                for end_ms, low_us in ((6100, 10), (12200, 20), (18300, 30), (24400, 40)):
                    # These short pulses fall entirely inside or outside the write.
                    if end_ms > loop.previous_ms:
                        loop.pulse(end_ms, low_us)

                if ready_ms == 0:
                    self.assertEqual(captures, [6100, 12200, 18300, 24400])
                    self.assertEqual(attempts, captures)
                    self.assertEqual(warnings, [])
                    self.assertEqual([w.low_us for w in loop.windows], [10, 20, 30, 40])
                    self.assertEqual(len(sink.echoes), 4)
                    self.assertEqual(sink.data.count(b"\r\n"), 4)
                else:
                    self.assertEqual(captures, [6100, 24400])
                    self.assertEqual(attempts, [6100, 10000, 15000, 18200, 24400])
                    self.assertEqual(warnings, ["could not open"])
                    self.assertEqual(loop.windows, [DustWindow(6100, 10), DustWindow(6200, 70)])
                    self.assertEqual(sink.data, b"18200,1,407,825.50,-3.25,61.00\r\n"
                                                b"24400,2,407,825.50,-3.25,61.00\r\n")

    def test_runtime_open_still_blocked_when_fake_clock_ends(self):
        attempts, warnings = [], []

        def unavailable(row):
            attempts.append(row)
            return False

        times = (6100, 10000, 15000, 18200)
        clock = [(None, ms) for ms in times]
        with self.assertRaisesRegex(AssertionError, "fake clock ran out"):
            write_measurement(("1", "407", "825.50", "-3.25", "61.00"),
                              clock, unavailable, warnings)
        self.assertEqual(warnings, ["could not open"])
        self.assertEqual(attempts, [f"{ms},1,407,825.50,-3.25,61.00" for ms in times])

    def test_short_write_reports_success_and_blind_retry_repeats_prefix(self):
        readings = ("12.30", "407", "825.50", "-3.25", "61.00")
        clock = ((56, 1, 9, 8, 4, 2), 12_345)
        text = "2026/1/9 8:4:2,12.30,407,825.50,-3.25,61.00"
        complete = text.encode("ascii") + b"\r\n"
        prefix = b"2026/1/9 8:4:2,12.30,"
        sink = AppendSink(limit=len(prefix))

        # A second clock reading is available, but writeMeasurement stops after one open.
        write_measurement(readings, [clock, clock], sink.write_file)
        self.assertEqual(sink.counts, [len(prefix)])
        self.assertLess(sink.counts[0], len(complete))
        self.assertEqual(sink.data, prefix)
        self.assertEqual(sink.echoes, [text])

        # Hypothetical retry within the same RTC second, now with room for the full line.
        sink.limit = len(complete)
        write_measurement(readings, [clock], sink.write_file)
        self.assertEqual(sink.counts, [len(prefix), len(complete)])
        self.assertEqual(sink.data, prefix + complete)
        self.assertEqual(sink.data.count(prefix), 2)
        self.assertEqual(sink.data.count(b"\r\n"), 1)
        self.assertEqual(len(sink.data.split(b",")), 8)

    def test_first_window_after_slow_startup(self):
        setup_ms = 7_500
        current = SketchLoop()
        collection = SketchLoop(start_ms=setup_ms)

        # Both see 10% low time. The sketch closes on the first completed read.
        for offset_ms in range(600, 6_001, 600):
            for loop in (current, collection):
                loop.pulse(setup_ms + offset_ms, 60_000, write_ms=50)
        self.assertEqual(current.windows, [DustWindow(8_100, 60_000)])
        self.assertEqual(current.windows[0].sketch_percent(), 1.0)
        self.assertEqual(current.previous_ms, 8_150)
        self.assertEqual(collection.windows, [])  # Exactly 6,000 ms of collection.

        collection.pulse(setup_ms + 6_300, 30_000, write_ms=50)
        self.assertEqual(collection.windows, [DustWindow(6_300, 630_000)])
        self.assertEqual(collection.previous_ms, 13_850)
        # Isolate changing the start time from changing the denominator.
        self.assertEqual(collection.windows[0].sketch_percent(), 10.5)
        self.assertEqual(collection.windows[0].elapsed_percent(), 10.0)

    def test_threshold_and_reset_after_write(self):
        loop = SketchLoop()
        loop.pulse(5_999, 250_000)
        loop.pulse(6_000, 300)
        self.assertEqual(loop.windows, [])
        loop.pulse(6_001, 200, write_ms=50)
        self.assertEqual(loop.windows, [DustWindow(6_001, 250_500)])
        loop.pulse(12_051, 0)
        self.assertEqual(len(loop.windows), 1)
        loop.pulse(12_052, 0)
        self.assertEqual(loop.windows[1], DustWindow(6_001, 0))

    def test_late_pulse_included_in_equal_occupancy_windows(self):
        loop = SketchLoop()
        loop.pulse(5_900, 500_000)
        loop.pulse(6_300, 130_000)
        loop.pulse(12_200, 500_000)
        loop.pulse(13_200, 190_000)
        self.assertEqual(loop.windows, [DustWindow(6_300, 630_000),
                                        DustWindow(6_900, 690_000)])
        self.assertEqual([w.sketch_percent() for w in loop.windows], [10.5, 11.5])
        self.assertEqual([w.elapsed_percent() for w in loop.windows], [10, 10])

    def test_pulse_crosses_millis_rollover(self):
        loop = SketchLoop(start_ms=UINT32 - 6_000)
        loop.pulse(UINT32 - 1, 25_000)
        loop.pulse(0, 100)
        self.assertEqual(loop.windows, [])
        loop.pulse(1, 150)
        self.assertEqual(loop.windows, [DustWindow(6_001, 25_250)])


if __name__ == "__main__":
    unittest.main()
