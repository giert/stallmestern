"""Check the structure of an unedited Stallmestern CSV copy without writing to it."""

import argparse
import sys
from pathlib import Path


HEADER = b"Time, Dust, Relative loudness, CO2 (ppm), Temp (C), Humidity (%)"


def problems(stream):
    """Inspect physical lines. The sketch writes unquoted fields with println."""
    if stream.readline() != HEADER + b"\r\n":
        yield "Line 1: expected the exact logger header ending in CRLF."
        return

    for number, line in enumerate(stream, start=2):
        if not line.endswith(b"\n"):
            yield f"Line {number}: possible truncated final row (missing CRLF)."
        elif not line.endswith(b"\r\n"):
            yield f"Line {number}: expected CRLF, found LF."
        elif line == HEADER + b"\r\n":
            continue  # The sketch repeats the header on restart.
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
