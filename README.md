# stallmestern

To monitor air quality and gasses in a horse stable each hour. Running for a month or two off of battery power.

Current setup:

![physical_setup](https://raw.githubusercontent.com/giert/stallmestern/main/setup.jpg)

## Offline logger checks

From the repository root, run the following command with Python 3. It uses only the standard library.

```sh
python -I -B tests/test_timing.py -v
```

The checks read selected statements in the sketch and simulate pulses, timestamps and CSV writes in memory. They show how a slow startup affects the first dust window and how an interrupted write can leave a row that still has six fields. The write model assumes append mode and CRLF line endings.

No board or SD card is needed. These simulations cannot establish sensor accuracy, battery life or whether a write survives power loss.
