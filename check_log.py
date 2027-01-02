"""Check the structure of an unedited Stallmestern CSV copy without writing to it."""

import argparse
import re
import sys
from datetime import date, datetime, time
from itertools import chain
from pathlib import Path


HEADER = b"Time, Dust, Relative loudness, CO2 (ppm), Temp (C), Humidity (%)"


def recorded_difference(delta, *, milliseconds=False):
    """Compare the recorded values with one hour without inferring sample loss."""
    unit, hour = ("ms", 3_600_000) if milliseconds else ("s", 3_600)
    detail = f", {delta:+d} {unit} from previous line"
    if delta > hour:
        detail += ". Recorded gap over 1 h. Missed readings unconfirmed"
        if milliseconds:
            detail += ". Joined uptime digits can mimic a real gap"
    return detail


def time_format(field, previous):
    """Return the label and a calendar value, uptime in ms, or None."""
    match = re.fullmatch(rb"(\d{4})/(\d{1,2})/(\d{1,2}) (\d{1,2}):(\d{1,2}):(\d{1,2})", field)
    if match:
        year, month, day, hour, minute, second = map(int, match.groups())
        invalid = []
        try:
            calendar_date = date(year, month, day)
        except ValueError:
            invalid.append("date")
        try:
            clock = time(hour, minute, second)
        except ValueError:
            invalid.append("time of day")
        if invalid:
            return "calendar format, invalid " + " and ".join(invalid), None
        stamp = datetime.combine(calendar_date, clock)
        label = "calendar format"
        if isinstance(previous, datetime):
            seconds = int((stamp - previous).total_seconds())
            label += recorded_difference(seconds)
        return label, stamp
    if re.fullmatch(rb"0|[1-9]\d{0,9}", field):
        ms = int(field)
        if ms < 2**32:
            label = "uptime format (ms)"
            if ms == 0:
                label += ", zero"
            if isinstance(previous, int):
                if ms < previous:
                    label += ", lower than previous line. Interval unknown (possible rollover or restart)"
                else:
                    label += recorded_difference(ms - previous, milliseconds=True)
            return label, ms
    return "unrecognized time format", None


def repeat_detail(previous_fields, fields):
    """Compare two complete rows with equal parsed times without echoing values."""
    changed = [str(i) for i, (old, new) in enumerate(zip(previous_fields, fields), 1)
               if old != new]
    if not changed:
        return "identical row bytes"
    noun = "column" if len(changed) == 1 else "columns"
    return f"bytes differ in {noun} {', '.join(changed)}"


def problems(stream, report_time=None, *, on_row=None):
    """Inspect physical lines. The sketch writes unquoted fields with println."""
    first = stream.readline()
    if not first:
        yield "Empty file (0 bytes). No logger header or data rows."
        return

    current = (None, None)
    lf_lines = 0
    for number, line in enumerate(chain((first,), stream), start=1):
        nul = line.find(b"\x00")
        if nul >= 0:
            yield f"Line {number}: first NUL (0x00) at byte {nul + 1}. Check against an unedited copy."
        if line.endswith(b"\n") and b"\r" not in line:
            lf_lines += 1
        # A header or malformed line breaks the chain for either clock.
        previous, previous_fields = current
        current = (None, None)
        is_header = line.startswith(HEADER)
        if number == 1 and not is_header:
            yield ("Line 1: expected the exact logger header ending in CRLF. "
                   "Checking later lines against the logger format.")
            continue
        if is_header:
            tail = line[len(HEADER):]
            if tail == b"\r\n":
                if report_time:
                    report_time(f"Line {number}: logger header.")
                continue
            if tail == b"\n":
                yield f"Line {number}: expected CRLF after logger header, found LF."
                continue
            if tail in (b"", b"\r"):
                yield f"Line {number}: incomplete logger header ending (missing CRLF)."
                continue
            start = len(HEADER) + (2 if tail.startswith(b"\r") else 1)
            yield (f"Line {number}: expected CRLF after logger header. "
                   f"Inspect bytes from position {start} on this line.")
        else:
            # A CR at EOF belongs to the incomplete ending warning below.
            stray = re.search(rb"\r[^\n]", line)
            if stray:
                yield (f"Line {number}: CR at byte {stray.start() + 1} is not followed by LF. "
                       "Inspect both sides before interpreting the row.")

        if not line.endswith(b"\n"):
            yield f"Line {number}: possible truncated final row (missing CRLF)."
            continue

        # LF still delimits a physical line. Check its contents independently.
        has_crlf = line.endswith(b"\r\n")
        if not has_crlf:
            yield f"Line {number}: expected CRLF, found LF."
        if not is_header:
            row = line[:-2] if has_crlf else line[:-1]
            # Fragments on both sides of an exact header can still have six fields.
            offset = row.rfind(HEADER)
            if offset >= 0:
                after = offset + len(HEADER)
                message = f"Line {number}: logger header starts at byte {offset + 1}. "
                if after == len(row):
                    yield message + "Check for an interrupted write before restart."
                else:
                    if row.startswith(b"\r", after) and after + 1 < len(row):
                        after += 1
                    yield message + f"Inspect bytes from position {after + 1} on this line."
                continue
            fields = row.split(b",")
            if len(fields) > 6:
                yield (f"Line {number}: found {len(fields)} fields, expected 6. "
                       "Check for joined rows or extra commas.")
            elif (b"\r" in row or b'"' in row or len(fields) != 6
                  or not all(field.strip() for field in fields)):
                yield f"Line {number}: expected six nonempty unquoted fields on one line."
            elif has_crlf and nul < 0:
                if on_row:
                    on_row()
                if report_time:
                    label, stamp = time_format(fields[0], previous)
                    if stamp is not None:
                        if stamp == previous:
                            label += ", " + repeat_detail(previous_fields, fields)
                        current = (stamp, fields)
                    report_time(f"Line {number}: {label}.")

    # Only describe a pattern starting at an exact header. A missing final
    # ending can hide a cut inside a value even when earlier lines use LF.
    if lf_lines >= 2 and first == HEADER + b"\n":
        if lf_lines == number:
            yield (f"All {number} lines end in LF. Line endings may have been converted. "
                   "Compare with an unedited copy.")
        elif lf_lines == number - 1 and not line.endswith(b"\n"):
            yield (f"Lines 1-{lf_lines} end in LF. Line {number} has no complete ending. "
                   "Compare its final bytes with an unedited copy.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--time-formats", action="store_true",
                        help="compare adjacent timestamps or uptime counters, note gaps "
                             "over one hour and show which columns differ when a time repeats")
    parser.add_argument("file", type=Path, help="local copy of the logger CSV")
    args = parser.parse_args()
    has_rows = False

    def mark_row():
        nonlocal has_rows
        has_rows = True

    try:
        if not args.file.is_file():
            parser.error("expected a regular file")
        # Binary mode preserves the distinction between CR, LF and CRLF.
        with args.file.open("rb") as stream:
            failed = False
            for problem in problems(stream, report_time=print if args.time_formats else None,
                                    on_row=mark_row):
                print(problem, file=sys.stderr)
                failed = True
    except OSError:
        parser.error("could not read the file")
    if failed:
        return 1
    if has_rows:
        print("Header, field counts and line endings passed.")
    else:
        print("Logger headers only. No data rows.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
