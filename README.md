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
repeated headers on their own lines after a restart.

For example, an interrupted write can leave `48.5` in place of `48.50`.
All six fields are present. If this happens on the second reading,
the missing line ending triggers this warning.

```text
Line 3: possible truncated final row (missing CRLF).
```

A later write can also join two readings on one line. For example, a humidity
value cut at `52.0` followed by an uptime of `0` looks like `52.00`. The five
remaining fields of the later reading reveal the extra data.

```text
Line 3: found 11 fields, expected 6. Check for joined rows or extra commas.
```

If a restart appends the header after a partial uptime of `12`, the line
starts with `12Time` and still has six fields. The checker locates the exact
header, counting from byte 1 of that line. Keep the preceding bytes intact.

```text
Line 3: logger header starts at byte 3. Check for an interrupted write before restart.
```

The join can also happen **after** the header. If the header runs directly
into `12`, the line still has six fields. The first extra byte follows the
64 bytes of header text.

```text
Line 3: expected CRLF after logger header. Inspect bytes from position 65 on this line.
```

If a carriage return survives, inspection starts at byte 66. Use a copy
that preserves line endings. Check the surrounding lines separately and
keep the extra bytes intact. They could be a fragment or a whole reading.
When the first header text is complete, the checker continues reporting
later lines even if that header's line ending is damaged.

If only `12` survives before the next uptime of `19345`, the result looks
exactly like one six-field row with uptime `1219345`. It passes the structural
check. Keep the original and compare with an independent record if available.
The file alone cannot tell you where to split those digits.

Editing or exporting can change line endings. A pass cannot verify the
readings or detect a completely missing row.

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
