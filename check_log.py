"""Check the structure of an unedited Stallmestern CSV copy without writing to it."""

import argparse
import sys
from itertools import chain
from pathlib import Path


HEADER = b"Time, Dust, Relative loudness, CO2 (ppm), Temp (C), Humidity (%)"


def problems(stream):
    """Inspect physical lines. The sketch writes unquoted fields with println."""
    first = stream.readline()
    if not first.startswith(HEADER):
        yield "Line 1: expected the exact logger header ending in CRLF."
        return

    for number, line in enumerate(chain((first,), stream), start=1):
        if line.startswith(HEADER):
            tail = line[len(HEADER):]
            if tail == b"\r\n":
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
            # A joined line can also be cut at the other end.
            if line.endswith(b"\r\n"):
                continue

        if not line.endswith(b"\n"):
            yield f"Line {number}: possible truncated final row (missing CRLF)."
        elif not line.endswith(b"\r\n"):
            yield f"Line {number}: expected CRLF, found LF."
        else:
            row = line[:-2]
            if row.endswith(HEADER):
                start = len(row) - len(HEADER) + 1
                yield (f"Line {number}: logger header starts at byte {start}. "
                       "Check for an interrupted write before restart.")
                continue
            fields = row.split(b",")
            if len(fields) > 6:
                yield (f"Line {number}: found {len(fields)} fields, expected 6. "
                       "Check for joined rows or extra commas.")
            elif (b"\r" in row or b'"' in row or len(fields) != 6
                  or not all(field.strip() for field in fields)):
                yield f"Line {number}: expected six nonempty unquoted fields on one line."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="local copy of the logger CSV")
    args = parser.parse_args()
    try:
        if not args.file.is_file():
            parser.error("expected a regular file")
        # Binary mode preserves the distinction between CR, LF and CRLF.
        with args.file.open("rb") as stream:
            failed = False
            for problem in problems(stream):
                print(problem, file=sys.stderr)
                failed = True
    except OSError:
        parser.error("could not read the file")
    if failed:
        return 1
    print("Header, field counts and line endings passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
