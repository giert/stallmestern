"""Exercise the offline planner with invented battery-side inputs."""

import subprocess
import sys
import unittest
from pathlib import Path


TOOL = Path(__file__).resolve().parents[1] / "battery_budget.py"


def run_budget(*load, capacity=3600, days=30, idle=1):
    return subprocess.run([
        sys.executable, "-I", "-B", str(TOOL),
        "--usable-mah", str(capacity), "--days", str(days),
        "--idle-ma", str(idle), *map(str, load),
    ], capture_output=True, text=True)


def estimate(capacity=3600, days=30, seconds=300, active=49, idle=1):
    return run_budget("--active-s", seconds, "--active-ma", active,
                      capacity=capacity, days=days, idle=idle)


class BatteryBudgetTests(unittest.TestCase):
    def test_phase_totals_match_weighted_control(self):
        # Over 30 days this gives 36 warm-up hours and 24 observation hours.
        split = run_budget("--warmup", 180, 39, "--sample-ma", 64)
        self.assertEqual(split.returncode, 0, split.stderr)
        self.assertIn("Warm-up (180 s/hour) 1404.000 mAh", split.stdout)
        self.assertIn("Observation (120 s/hour) 1536.000 mAh", split.stdout)
        self.assertIn("Other active time (0 s/hour) 0.000 mAh", split.stdout)
        self.assertEqual(split.stdout.splitlines()[-5:], estimate().stdout.splitlines()[-5:])

    def test_same_current_reduction_has_different_savings(self):
        warm = run_budget("--warmup", 180, 29, "--sample-ma", 64)
        sample = run_budget("--warmup", 180, 39, "--sample-ma", 54)
        self.assertEqual((warm.returncode, sample.returncode), (0, 0))
        self.assertIn("360.000 mAh to spare", warm.stdout)
        self.assertIn("240.000 mAh to spare", sample.stdout)

    def test_overhead_displaces_only_idle_time(self):
        result = run_budget("--warmup", 180, 39, "--sample-ma", 64, "--overhead", 10, 31)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Observation (120 s/hour) 1536.000 mAh", result.stdout)
        self.assertIn("Other active time (10 s/hour) 62.000 mAh", result.stdout)
        self.assertIn("Active 3002.000 mAh + idle 658.000 mAh = 3660.000 mAh", result.stdout)

    def test_rejects_incomplete_mixed_and_overlapping_phases(self):
        for load in ((), ("--warmup", 180, 39), ("--sample-ma", 64),
                     ("--active-s", 300, "--active-ma", 49, "--overhead", 10, 31),
                     ("--active-ma", 49, "--warmup", 180, 39, "--sample-ma", 64),
                     ("--warmup", 3480, 1, "--sample-ma", 1, "--overhead", 1, 1)):
            with self.subTest(load=load):
                result = run_budget(*load)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_control_and_one_more_milliamp_at_idle(self):
        # 30 days contain 60 active hours and 660 idle hours in this example.
        control = estimate()
        self.assertEqual(control.returncode, 0, control.stderr)
        self.assertIn("Average current budget 5.000 mA", control.stdout)
        self.assertIn("Active 2940.000 mAh + idle 660.000 mAh = 3600.000 mAh", control.stdout)
        self.assertIn("Idle current ceiling (rounded down) 1.000 mA", control.stdout)
        self.assertIn("Within budget with 0.000 mAh to spare", control.stdout)
        higher = estimate(idle=2)
        self.assertEqual(higher.returncode, 1)
        self.assertIn("Estimated average 5.917 mA", higher.stdout)
        self.assertIn("Over budget by 660.000 mAh", higher.stdout)

    def test_longer_target_exceeds_budget_even_at_zero_idle(self):
        result = estimate(days=60, idle=0)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Active load alone exceeds", result.stdout)
        self.assertNotIn("ceiling", result.stdout)
        self.assertIn("Over budget by 2280.000 mAh", result.stdout)

    def test_continuous_load_has_no_idle_allowance(self):
        result = estimate(seconds=3600, active="4.5", idle=100)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No idle time", result.stdout)
        self.assertIn("360.000 mAh to spare", result.stdout)

    def test_rounding_does_not_expand_the_budget(self):
        # The exact ceiling is 14/11 mA.
        self.assertIn("ceiling (rounded down) 1.272 mA", estimate(active=46).stdout)
        result = estimate(idle="1.000001")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Over budget by less than 0.001 mAh", result.stdout)

    def test_rejects_invalid_assumptions_before_estimation(self):
        for bad in (dict(days=0), dict(capacity=0), dict(seconds=3601),
                    dict(seconds=0), dict(active=-1), dict(idle="NaN")):
            with self.subTest(bad=bad):
                result = estimate(**bad)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
