"""Check an assumed hourly load against a battery charge budget offline."""

import argparse
import re
from decimal import Decimal, ROUND_FLOOR, localcontext


def amount(text):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?|\.[0-9]+", text):
        raise argparse.ArgumentTypeError("expected a nonnegative decimal number")
    return Decimal(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--usable-mah", required=True, type=amount,
                        help="usable battery capacity after allowances, in mAh")
    parser.add_argument("--days", required=True, type=int, help="target in whole days")
    parser.add_argument("--active-s", required=True, type=amount,
                        help="total active seconds per hour, including warm-up and storage")
    parser.add_argument("--active-ma", required=True, type=amount,
                        help="mean battery current during active time, in mA")
    parser.add_argument("--idle-ma", required=True, type=amount,
                        help="mean battery current for the rest of each hour, in mA")
    args = parser.parse_args()
    if args.usable_mah <= 0 or args.days <= 0:
        parser.error("usable capacity and days must be positive")
    if not 0 < args.active_s <= 3600:
        parser.error("active seconds must be greater than zero and at most 3600")

    # Compare in mA-seconds before rounding anything for display.
    hours = args.days * 24
    idle_seconds = (3600 - args.active_s) * hours
    active = args.active_ma * args.active_s * hours
    idle = args.idle_ma * idle_seconds
    available = args.usable_mah * 3600
    balance = available - active - idle

    print(f"Planning estimate for {args.days} days using a repeated hourly load")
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
