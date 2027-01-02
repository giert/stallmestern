# stallmestern

To monitor air quality and gasses in a horse stable each hour. Running for a month or two off of battery power.

Current setup:

![physical_setup](https://raw.githubusercontent.com/giert/stallmestern/main/setup.jpg)

## Plan an hourly battery budget

Use `battery_budget.py` to find the highest average idle current that fits
a target number of days. The estimate uses only the numbers you enter.
Actual battery life remains unverified.

Try this **invented example** from the repository root with Python 3.

```sh
python -I -B battery_budget.py --usable-mah 3600 --days 30 --active-s 300 --active-ma 49 --idle-ma 1
```

Enter the capacity available after any reserve. Both currents should
cover the whole system at the battery. Include regulator losses and anything that
stays powered. Count all active time per hour, including startup, warm-up,
observation and storage. Use the time-weighted mean current for those
phases. The remaining seconds use the idle current.

In this example, 30 days contain 60 active hours and 660 idle hours.
The active load uses 2,940 mAh. That leaves 660 mAh for idle time, so
the idle current ceiling is 1 mA.

| Target | Idle current | Estimated charge needed | Result with 3,600 mAh |
| --- | ---: | ---: | --- |
| 30 days | 1 mA | 3,600 mAh | No margin |
| 30 days | 2 mA | 4,260 mAh | Short by 660 mAh |
| 60 days | 0 mA | 5,880 mAh | Active load alone exceeds the budget |

If the active load alone exceeds the budget, reducing idle current cannot
close the gap. Check the active load and usable capacity assumptions.
The calculation repeats one hour throughout the target period. It assumes
no particular sleep capability, warm-up duration or battery for the sketch.
Exit codes are 0 within budget, 1 over budget and 2 for invalid inputs.

### Compare warm-up and observation

For one full 120-second observation each hour, replace `--active-s` and
`--active-ma` with `--warmup SECONDS MA` and `--sample-ma MA`. The warm-up
duration is an input because the actual requirement is unknown. This
planning model leaves the sketch unchanged.

```sh
python -I -B battery_budget.py --usable-mah 3600 --days 30 --warmup 180 39 --sample-ma 64 --idle-ma 1
```

These **invented inputs** give the same total as the 49 mA active average
above. Each current is the whole system's mean at the battery during that
phase.

| Phase | Seconds per hour | Current | Charge over 30 days |
| --- | ---: | ---: | ---: |
| Warm-up | 180 | 39 mA | 1,404 mAh |
| Observation | 120 | 64 mA | 1,536 mAh |
| Idle | 3,300 | 1 mA | 660 mAh |

The observation uses slightly more charge here. A 10 mA reduction during
warm-up would save 360 mAh, compared with 240 mAh during observation,
because warm-up lasts longer in this example.

The example assumes no separate startup or storage time. Add
`--overhead 10 31` to budget another 10 seconds at 31 mA each hour.
That replaces 10 seconds of idle time and adds 60 mAh over 30 days.
Count each second once. All phases must fit within the hour.

## Check cold startup offline

Before investigating a missing first row, check which step can prevent
sensor setup. Run this from the repository root with Python 3.

```sh
python -I -B tests/test_timing.py -v TimingTests.test_sketch_assumptions StartupTests
```

The check compares selected [sketch statements](Stallmestern_Luftdings.ino)
with a model using invented replies. It needs no serial connection or card.
The table describes what the sketch tries to print during startup.

| Startup clue | What it establishes | Next step in the sketch |
| --- | --- | --- |
| No startup message | Silence alone is inconclusive. While `Serial` is false, storage is never tried. | Once `Serial` is ready, the sketch prints `Stallmestern Luftdings starter opp` and proceeds to storage. |
| `SD failure` | The first `SD.begin(SS)` failed. This does not identify the cause. | It retries initialization before attempting to open the file. |
| `could not open` before sensor setup | Storage initialized, but opening the CSV for its header failed. The same message can occur later during logging. | It retries `createFile()` until the file opens. |
| `Støvsensor startet` | Startup reached dust sensor setup after attempting to write the header. | Loudness and air sensor setup follow. |

The sketch issues each storage warning once before its retry loop. The reset wording
in the SD warning can be misleading. The sketch retries without waiting
for a reset. All three waits request the same built-in LED level (`LOW`),
so the LED cannot distinguish them.

The immediate and delayed success cases both reach `setupDust()` after one
header attempt. The model stops when replies run out. The sketch has no
timeout in these waits. Whether `Serial` needs a listener depends on the
board and core. Actual card recovery and durable writes remain unverified.

### If logging stalls after startup

If `could not open` appears **after measurements begin**, the sketch has
already collected a sample. It prints this warning once for that sample,
then retries opening the file without calling `SD.begin` again. While it
retries, the main loop cannot collect another dust pulse or take fresh
readings. Silence after the warning gives no evidence of recovery.

The first row echoed after a successful retry can carry **old readings
with a newer time**. The sketch calls `getTime()` again for each attempt.
Treat the echoed time as the retry time when reviewing that sample.
Look for subsequent rows on an unedited copy. An echo alone cannot
confirm that the card stored the row.

Reproduce the difference offline with the current sketch's 6,000 ms
threshold and four invented short pulses.

```sh
python -I -B tests/test_timing.py -v -k sketch_assumptions -k runtime_open
```

| Simulated file opens | What the model shows |
| --- | --- |
| Every open succeeds | Four samples and four rows, with no open warning. |
| First success at 18,200 ms | The sample taken at 6,100 ms gets the 18,200 ms timestamp. The pulse at 12,200 ms is missed. The next sample at 24,400 ms includes both pulses after recovery. |
| All four attempts fail | One open warning. The same sample is still pending when the fake clock ends. |

The model supplies pulse completions and open attempts at selected times.
It omits intervening pulse timeouts and assumes an immediate, complete
write once open. The retry loop specifies no delay or timeout. A failed
open alone cannot establish whether a card was absent.

### Do two zero readings mean the hour was quiet?

No. The sketch takes one analog reading for relative loudness per sample.
Two zeros in the third column tell you only what those rows contain.
Even a regular `+3600 s` difference in the time report cannot establish
continuous coverage.

This offline example starts with a zero at `4:5:6`. It supplies invented
write attempts directly to the storage model, independent of sampling cadence.

| What happens next | What survives in the export |
| --- | --- |
| A new zero is saved at `5:5:6` | Two complete rows, both zero |
| A zero from `4:35:6` waits for a successful open at `5:5:6` | Exactly the same bytes |
| A reading of `407` is echoed at `4:35:6` but its write accepts zero bytes. A new zero is saved at `5:5:6`. | Exactly the same bytes |
| The final write stops inside the humidity value | Line 3 still has six fields but lacks its line ending |

Run the comparison from the repository root with Python 3.

```sh
python -I -B tests/test_check_log.py -v -k quiet_rows
```

Keep the original unchanged. If a separate record of an open warning
or echoed reading exists, compare it with the saved rows. Without
independent evidence, leave the intervening period unknown. A missing
line ending warrants inspection but cannot identify the cause.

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

If a carriage return (CR) survives between readings but its line feed
(LF) is missing, the checker also points to the first stray CR on the
data line. For example, a 40-byte row followed by CR and another row
produces this additional warning.

```text
Line 3: CR at byte 41 is not followed by LF. Inspect both sides before interpreting the row.
```

Count bytes from 1 on the flagged line, starting just after the previous LF.
A stray CR can also occur inside a field. Keep the bytes intact and avoid
splitting the line on that evidence alone. A CR at the very end of the copy
gets the incomplete ending warning instead.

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

If the line contains `12`, the full header text and another reading with
no separator between them, the checker locates both boundaries.

```text
Line 3: logger header starts at byte 3. Inspect bytes from position 67 on this line.
```

Count from byte 1 of line 3. If a CR survives after the header, inspect
from byte 68. Even a fragment like `34` after the header can leave the
line with six fields. Keep the whole line for comparison with an independent
record. The checker never splits it or uses it for a time comparison.
With `--time-formats`, the next intact row starts a fresh comparison.

If only `12` survives before the next uptime of `19345`, the result looks
exactly like one six-field row with uptime `1219345`. It passes the structural
check. Keep the original and compare with an independent record if available.
The file alone cannot tell you where to split those digits.

### Does the copy contain data rows?

| Result | Exit code | What to do |
| --- | --- | --- |
| Command or read error | 2 | Check the command, path and read access. The check did not finish. |
| Empty file (0 bytes) | 1 | Verify that the copy contains the expected export. |
| Line warning | 1 | Inspect the flagged lines on a copy that preserves the original bytes. |
| Logger headers only | 0 | The headers are complete, but there are no data rows to analyse. |
| Header, field counts and line endings passed | 0 | At least one data row passed the structural check. |

Exit code 0 alone cannot tell you whether the file contains readings.
Check the final message even when using `--time-formats`. Neither an empty
copy nor a header-only copy explains why readings are absent.

### Reading the Time column

To label timestamp formats by physical line without printing readings, run

```sh
python -I -B check_log.py --time-formats "example.csv"
```

The sketch writes a calendar value such as `2026/2/3 4:5:6` when its clock
read succeeds. Otherwise it writes uptime in milliseconds. Zero is a valid
counter value. Here is how to read an invented sequence.

| Line | First field | What the checker reports |
| --- | --- | --- |
| 1 | Header | Logger header |
| 2 | `2026/2/3 4:5:6` | Calendar format |
| 3 | `2026/2/3 5:5:6` | Calendar format, +3600 s from previous line |
| 4 | `2026/2/3 7:5:6` | Calendar format, +7200 s from previous line. Recorded gap over 1 h. Missed readings unconfirmed. |
| 5 | `4294967295` | Uptime format (ms) |
| 6 | `0` | Uptime format (ms), zero, lower than previous line. Interval unknown (possible rollover or restart). |
| 7 | `2026/2/3 8:5:6` | Calendar format |
| 8 | Header | Logger header |
| 9 | `2026/2/3 9:5:6` | Calendar format |

Lines 3 and 4 show differences of one hour and two hours between adjacent
calendar timestamps. A negative difference means the clock value went
backward. The CSV gives no time zone or history of clock adjustments.
These differences alone cannot establish elapsed time or a missing sample.

Even the exact step from `4294967295` to `0` on lines 5 and 6 cannot
establish a one-millisecond interval. Check for a startup header and compare
with an independent record of power or time if available. If the cause is
unclear, leave the interval unknown. A drop alone cannot establish a missed
observation.

For example, two invented histories give identical CSV bytes. A continuous
32-bit counter can go from `4294937296` to `30000` across zero in 60 seconds.
A restart can also leave `30000` as the next counter if the startup header
write saved zero bytes. In either case, a following `90000` shows a change
of `+60000 ms` from `30000` only. The timestamps cannot verify how long the
logger collected each sample.

Comparisons stop at any header, damaged line or change of format. Keep
uptime separate from calendar time unless you have an independent time
reference.

For adjacent uptime counters, the report shows increases and repeats in
milliseconds. For example, counters of `0`, `3600000`, `10800000` and
`10800000` after a header give these comparisons.

```text
Line 3: uptime format (ms), +3600000 ms from previous line.
Line 4: uptime format (ms), +7200000 ms from previous line. Recorded gap over 1 h. Missed readings unconfirmed. Joined uptime digits can mimic a real gap.
Line 5: uptime format (ms), +0 ms from previous line, identical row bytes.
```

The **recorded values** differ by two hours and then repeat. A partial write
can leave a few digits that become part of the next uptime. For example,
these two invented sequences produce identical files, each with six fields
per data row and a `+7200000 ms` difference.

| First uptime (ms) | Later writes with the same five readings | Next uptime in the file (ms) |
| --- | --- | --- |
| `10000` | A complete write at `7210000` | `7210000` |
| `10000` | Only `7` survives from `72000`, then a complete write at `210000` | `7210000` |

In the second case only 200 seconds passed between the first and last
attempts. The note appears for **both** files. It explains a possibility
for uptime gaps over one hour. Shorter intervals can hide joins too.
Compare the rows with an independent time or write record if available.
Keep the digits intact and leave the interval unresolved without that evidence.

Run the comparison from the repository root with Python 3.

```sh
python -I -B tests/test_check_log.py -v -k joined_uptime_and_real
```

When adjacent calendar times or uptime counters are equal, `--time-formats`
compares all six fields without displaying their values. For example,
`+0 s from previous line, bytes differ in column 3` means the two rows
have the same calendar time but different text for relative loudness.
Column 1 is the timestamp. Even a change from `4:5:6` to `04:05:06` on
the same date counts as a difference there. Keep both rows even when
their bytes match. The export cannot prove that a write was replayed.

An impossible date or time also breaks the comparison. The report identifies
an invalid date, time of day or both. For example, a year-end export with
an invalid hour on line 3 gives the following results.

| Line | First field | What the checker reports |
| --- | --- | --- |
| 2 | `2026/12/31 22:0:0` | Calendar format |
| 3 | `2026/12/31 24:0:0` | Calendar format, invalid time of day |
| 4 | `2027/1/1 0:0:0` | Calendar format |
| 5 | `2027/1/1 1:0:0` | Calendar format, +3600 s from previous line |

Keep line 3 as recorded. Treating hour 24 as midnight could make it look
like a duplicate of line 4. Comparisons resume with lines 4 and 5.
Invalid or unrecognized times leave the structural exit code unchanged.
The checker cannot verify the clock setting. Lines with structural warnings
keep their original diagnostics and receive no time label.

### Does a two-hour timestamp jump mean a reading was lost?

`--time-formats` notes a recorded gap when two adjacent, comparable values
advance by more than one hour. Even one extra second or millisecond can
trigger the note. It leaves the exit code unchanged.

For example, suppose line 3 is damaged, lines 4 and 5 both show `4:5:6`,
and line 6 shows `7:5:6` on the same date. The checker skips the comparison
across line 3, reports the repeat on line 5 and marks the three-hour gap
on line 6. The sequence skips `5:5:6` and `6:5:6`. That alone cannot prove
two observations were lost. Keep both repeated rows in their original places.

Run `python -I -B check_log.py --time-formats "example.csv"` with the path
to your copy. In this synthetic example the first row is on line 2 at
`4:5:6`. Each write attempt is an hour after the previous one.

| What happened in the example | What the checker can show |
| --- | --- |
| Both later writes succeed at `5:5:6` and `6:5:6` | Lines 3 and 4 each show `+3600 s`. |
| The clock jumps ahead an extra hour before the next write | Line 3 shows `6:5:6` in the file and `+7200 s` in the report. |
| The `5:5:6` write saves zero bytes, then `6:5:6` is saved | Exactly the same bytes and report as the clock jump. |
| Only the `5:5:6` timestamp and comma survive before the next write | Line 3 has seven fields. The checker skips the time comparison. |

For a `+7200 s` difference alone, look for an independent clock or write
record before counting a missed reading. For seven fields, inspect the
reported line on the copy. A join or an extra comma could explain it.
Keep the original intact and leave uncertain rows unresolved.

Run the comparison from the repository root with Python 3.

```sh
python -I -B tests/test_check_log.py -v -k calendar_gap
```

### When a field looks empty or zero

The digit `0` is a valid reading. A binary NUL byte (`0x00`) can be
invisible in a text editor and still leave six fields on the line.
The checker flags the first NUL on each affected line.

```text
Line 3: first NUL (0x00) at byte 12. Check against an unedited copy.
```

Count from byte 1 of that line. Compare the surrounding bytes with an
independent copy before interpreting the field. Keep the original intact.
Deleting a NUL between digits could turn them into a different number.
Other warnings on the same line still apply, and time comparisons stop
at the affected line.

### Reading several warnings together

Count physical lines from 1, including headers. Each LF ends a line, even
when the preceding CR is missing. If the first header is unrecognized,
verify that you selected a logger export. The checker still tests later
lines against the expected format.

In this invented example, four warnings point to three physical lines.

| Line | Example input | Checker result |
| --- | --- | --- |
| 1 | First header missing its last character | Header mismatch |
| 2 | `12` followed by a restart header and LF | LF without CR and a header starting at byte 3 |
| 3 | Intact calendar row | Pass |
| 4 | Ambiguous uptime `1219345` | Pass |
| 5 | Cut inside the humidity value | Missing CRLF, possible truncation |

### Did the line endings change throughout the copy?

The checker looks for a pattern starting with the exact header text and
at least two LF-only lines, counting the header. If every line ends this
way, the checker flags possible conversion after the individual warnings.
Compare with a copy made before editing or exporting. Check any field
warnings separately.

If earlier lines use LF but the final row has no complete ending, the
checker calls out the tail separately. For example, a copy ending in
`48.50` with only its last LF removed and one cut inside the value at
`48.5` both produce this summary after two LF lines.

```text
Lines 1-2 end in LF. Line 3 has no complete ending. Compare its final bytes with an unedited copy.
```

Keep the bytes as found. Adding a newline can hide a cut. Mixed LF and
CRLF endings retain their line warnings without a file-wide summary.
The checker cannot establish the cause or detect a completely missing row.

## Offline logger checks

Run these checks from the repository root with Python 3. They use only the standard library.

```sh
python -I -B tests/test_battery_budget.py -v
python -I -B tests/test_check_log.py -v
python -I -B tests/test_timing.py -v
```

The checker tests use invented rows and compare temporary files byte for byte before and after each check. The timing tests read selected statements in the sketch and simulate pulses, timestamps and CSV writes in memory. They show how a slow startup affects the first dust window and how an interrupted write can leave a row that still has six fields. The write model assumes append mode and CRLF line endings.

No board or SD card is needed. These simulations cannot establish sensor accuracy, battery life or whether a write survives power loss.
