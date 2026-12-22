"""Replay invented connection outcomes locally. No credentials or AWS clients."""
from pathlib import Path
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


def replay(profile, gap, reports, outcome):
    state, pending, streak = "CLEAR", None, 0
    warned = baseline = False
    for minute, report in enumerate(reports):
        if report is not None:
            inbound, onward = report
            last = minute
        age = minute - last
        probability = assess(gap, inbound, age, 1, 6, 2, .15, profile, onward)
        state, pending, streak = transition(state, probability, 10 - minute + inbound, profile,
                                            pending, streak, certain=age <= 1 and inbound >= gap + onward)
        warned |= state == "RED"
        baseline |= inbound > FIXED[profile]
    missed_connection = outcome[0] + WALKS[profile] > gap + outcome[1]
    return missed_connection, warned, baseline


def score(rows):
    return tuple(sum(int(value) for value in column) for column in zip(*(
        (red and not miss, miss and not red, fixed and not miss, miss and not fixed)
        for miss, red, fixed in rows)))


def summary(label, rows):
    false, missed, fixed_false, fixed_missed = score(rows)
    print(f"{label:25} | {false:3} / {missed:3} | {fixed_false:3} / {fixed_missed:3}")


def main():
    print("Simulated replay. Columns show false alarms / missed Reds.")
    print("Profile and scenario      | Fog Mode  | Fixed")
    total = []
    for profile in PROFILES:
        for name, (reports, outcome) in SCENARIOS.items():
            rows = [replay(profile, gap, reports, outcome) for gap in GAPS]
            total.extend(rows)
            summary(f"{profile:10} {name}", rows)
    summary(f"Total ({len(total)} cases)", total)
    print(f"Simulated missed connections: {sum(row[0] for row in total)}")


if __name__ == "__main__":
    main()
