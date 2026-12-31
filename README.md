# stallmestern

To monitor air quality and gasses in a horse stable each hour. Running for a month or two off of battery power.

Current setup:

![physical_setup](https://raw.githubusercontent.com/giert/stallmestern/main/setup.jpg)

## Check a CSV copy for an incomplete last row

Keep the original file untouched. Before opening it in a spreadsheet, make a
local copy and run this command from the repository root with Python 3.
Replace `example.csv` with the path to your copy.

```sh
python -I -B check_log.py "example.csv"
```

The checker opens the copy read-only and reports line numbers without printing
readings. It expects the sketch's exact header, six nonempty unquoted fields
and CRLF line endings. It accepts zero values, both timestamp formats and
repeated headers after a restart.

For example, an interrupted write can leave `48.5` in place of `48.50`.
All six fields are present. If this happens on the second reading,
the missing line ending triggers this warning.

```text
Line 3: possible truncated final row (missing CRLF).
```

Compare the flagged line with the original before using it. Editing or exporting
the file can change its line endings. A pass cannot establish that values are
correct or detect a completely missing row or every pair of joined rows.

The exit code is 0 for a structural pass, 1 for a flagged file and 2 for a
command or read error.

## Offline logger checks

Run both checks from the repository root with Python 3. They use only the standard library.

```sh
python -I -B tests/test_check_log.py -v
python -I -B tests/test_timing.py -v
```

The checker tests use invented rows and compare temporary files byte for byte before and after each check. The timing tests read selected statements in the sketch and simulate pulses, timestamps and CSV writes in memory. They show how a slow startup affects the first dust window and how an interrupted write can leave a row that still has six fields. The write model assumes append mode and CRLF line endings.

No board or SD card is needed. These simulations cannot establish sensor accuracy, battery life or whether a write survives power loss.
