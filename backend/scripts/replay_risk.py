"""Replay invented connection outcomes locally. No credentials or AWS clients."""
import argparse
from dataclasses import dataclass
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from risk import PROFILES, assess, transition

# One report per minute. None means a dropped report, including in a frozen feed.
# Keep final simulated outcomes separate from the observations given to each rule.
SCENARIOS = {
    "steady delay": ([(12, 0)] * 6, (12, 0)),
    "sudden jump": ([(1, 0)] * 3 + [(21, 0)] * 3, (21, 0)),
    "frozen feed": ([(6, 0)] + [None] * 5, (19, 0)),
    "late onward": ([(17, 0)] * 2 + [(17, 15)] * 4, (17, 15)),
}
# Fixed thresholds mirror the web history rule (walk + buffer).
FIXED = {"normal": 10, "luggage": 15, "step-free": 20}
WALKS = {"normal": 6, "luggage": 8, "step-free": 10}
GAPS = (12, 16, 20, 24, 28, 32)


@dataclass(frozen=True)
class ReplayResult:
    missed: bool
    first_warning: int | None
    first_red: int | None
    first_fixed: int | None
    departure_minute: int

    def score_row(self):
        return self.missed, self.first_red is not None, self.first_fixed is not None


def replay_details(profile, gap, reports, outcome):
    state, pending, streak = "CLEAR", None, 0
    first_warning = first_red = first_fixed = None
    for minute, report in enumerate(reports):
        if report is not None:
            inbound, onward = report
            last = minute
        age = minute - last
        probability = assess(gap, inbound, age, 1, 6, 2, .15, profile, onward)
        state, pending, streak = transition(state, probability, 10 - minute + inbound, profile,
                                            pending, streak, certain=age <= 1 and inbound >= gap + onward)
        if state in ("AMBER", "RED") and first_warning is None:
            first_warning = minute
        if state == "RED" and first_red is None:
            first_red = minute
        if inbound > FIXED[profile] and first_fixed is None:
            first_fixed = minute
    # Ground truth labels outcomes only after running both rules. An alert at or
    # after the actual onward departure is too late to help and never counts.
    missed = outcome[0] + WALKS[profile] > gap + outcome[1]
    departure = 10 + gap + outcome[1]
    before_departure = lambda minute: minute if minute is not None and minute < departure else None
    return ReplayResult(missed, before_departure(first_warning), before_departure(first_red),
                        before_departure(first_fixed), departure)


def replay(profile, gap, reports, outcome):
    return replay_details(profile, gap, reports, outcome).score_row()


def score(rows):
    return tuple(sum(int(value) for value in column) for column in zip(*(
        (red and not miss, miss and not red, fixed and not miss, miss and not fixed)
        for miss, red, fixed in rows)))


def summary(label, rows):
    false, missed, fixed_false, fixed_missed = score(rows)
    print(f"{label:25} | {false:3} / {missed:3} | {fixed_false:3} / {fixed_missed:3}")


def warning_summary(label, results):
    missed = [r for r in results if r.missed]
    fog = [r.departure_minute - r.first_warning for r in missed if r.first_warning is not None]
    fixed = [r.departure_minute - r.first_fixed for r in missed if r.first_fixed is not None]
    paired = [r.first_fixed - r.first_warning for r in missed
              if r.first_warning is not None and r.first_fixed is not None]
    print(f"{label}: Fog warning (Amber/Red) {len(fog)}/{len(missed)}; fixed {len(fixed)}/{len(missed)}.")
    print(f"  Median warning lead time before departure: Fog {median(fog) if fog else 'n/a'} min, "
          f"fixed {median(fixed) if fixed else 'n/a'} min (warned misses only).")
    if paired:
        print(f"  Paired lead advantage: median {median(paired):g} min across {len(paired)} "
              f"misses warned by both; positive means Fog warned earlier.")
    else:
        print("  Paired lead advantage: n/a (no misses warned by both).")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen-minutes", type=int, default=20,
                        help="Extended frozen-feed stress-test duration, including first report (6–60 minutes)")
    args = parser.parse_args()
    if not 6 <= args.frozen_minutes <= 60:
        parser.error("--frozen-minutes must be between 6 and 60")
    print("Simulated replay. Columns show false alarms / missed Reds.")
    print("Profile and scenario      | Fog Mode  | Fixed")
    total = []
    for profile in PROFILES:
        for name, (reports, outcome) in SCENARIOS.items():
            results = [replay_details(profile, gap, reports, outcome) for gap in GAPS]
            total.extend(results)
            summary(f"{profile:10} {name}", [r.score_row() for r in results])
    summary(f"Total ({len(total)} cases)", [r.score_row() for r in total])
    print(f"Simulated missed connections: {sum(r.missed for r in total)}")
    warning_summary("Six-report replay", total)
    print()
    print(f"Extended frozen-feed stress test ({args.frozen_minutes} reports; "
          "counts only warnings before onward departure).")
    reports = [(6, 0)] + [None] * (args.frozen_minutes - 1)
    frozen = [replay_details(profile, gap, reports, (19, 0))
              for profile in PROFILES for gap in GAPS]
    summary(f"Frozen ({len(frozen)} cases)", [r.score_row() for r in frozen])
    warning_summary("Extended frozen feed", frozen)
    print("Illustrative fixtures only; not a calibrated forecast or proof of zero missed Reds.")


if __name__ == "__main__":
    main()
