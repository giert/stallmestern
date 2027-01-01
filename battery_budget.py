"""Check an assumed hourly load against a battery charge budget offline."""

import argparse
import re
from decimal import Decimal, ROUND_FLOOR, localcontext


SAMPLE_SECONDS = 120


def amount(text):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?|\.[0-9]+", text):
        raise argparse.ArgumentTypeError("expected a nonnegative decimal number")
    return Decimal(text)


def active_phases(parser, args):
    """Return non-overlapping hourly loads as (label, seconds, mA)."""
    if args.warmup is None and args.sample_ma is None and args.overhead is None:
        if args.active_s is None or args.active_ma is None:
            parser.error("supply --active-s and --active-ma, or --warmup and --sample-ma")
        return [("Active", args.active_s, args.active_ma)]

    if args.active_s is not None or args.active_ma is not None:
        parser.error("use either a single active average or separate phases")
    if args.warmup is None or args.sample_ma is None:
        parser.error("separate phases require both --warmup and --sample-ma")
    return [
        ("Warm-up", *args.warmup),
        ("Observation", SAMPLE_SECONDS, args.sample_ma),
        ("Other active time", *(args.overhead or (0, 0))),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usable-mah", required=True, type=amount,
                        help="usable battery capacity after allowances, in mAh")
    parser.add_argument("--days", required=True, type=int, help="target in whole days")
    parser.add_argument("--idle-ma", required=True, type=amount,
                        help="mean battery current for the rest of each hour, in mA")
    combined = parser.add_argument_group("Single active average")
    combined.add_argument("--active-s", type=amount, help="total active seconds per hour")
    combined.add_argument("--active-ma", type=amount, help="mean active battery current in mA")
    split = parser.add_argument_group("Separate phases instead of a single average")
    split.add_argument("--warmup", type=amount, nargs=2, metavar=("SECONDS", "MA"),
                       help="assumed warm-up duration and mean battery current")
    split.add_argument("--sample-ma", type=amount,
                       help=f"mean battery current for one {SAMPLE_SECONDS}-second observation")
    split.add_argument("--overhead", type=amount, nargs=2, metavar=("SECONDS", "MA"),
                       help="additional active time and mean battery current (default zero)")
    args = parser.parse_args()
    if args.usable_mah <= 0 or args.days <= 0:
        parser.error("usable capacity and days must be positive")
    phases = active_phases(parser, args)
    active_seconds = sum(seconds for _, seconds, _ in phases)
    if not 0 < active_seconds <= 3600:
        parser.error("active seconds must be greater than zero and at most 3600")

    # Compare in mA-seconds before rounding anything for display.
    hours = args.days * 24
    idle_seconds = (3600 - active_seconds) * hours
    active = sum(ma * seconds * hours for _, seconds, ma in phases)
    idle = args.idle_ma * idle_seconds
    available = args.usable_mah * 3600
    balance = available - active - idle

    print(f"Planning estimate for {args.days} days using a repeated hourly load")
    if args.warmup is not None:
        for label, seconds, ma in phases:
            print(f"{label} ({seconds} s/hour) {ma * seconds * hours / 3600:.3f} mAh")
    print(f"Average current budget {args.usable_mah / hours:.3f} mA")
    print(f"Estimated average {(active + idle) / (hours * 3600):.3f} mA")
    print(f"Active {active / 3600:.3f} mAh + idle {idle / 3600:.3f} mAh "
          f"= {(active + idle) / 3600:.3f} mAh")
    if active > available:
        print("Active load alone exceeds the budget, even with zero idle current.")
    elif not idle_seconds:
        print("No idle time in this scenario.")
    else:
        with localcontext() as context:
            context.rounding = ROUND_FLOOR
            ceiling = (available - active) / idle_seconds
            print(f"Idle current ceiling (rounded down) {ceiling:.3f} mA")

    margin = abs(balance) / 3600
    display = "less than 0.001" if 0 < margin < Decimal("0.001") else f"{margin:.3f}"
    if balance < 0:
        print(f"Over budget by {display} mAh")
        return 1
    print(f"Within budget with {display} mAh to spare")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
