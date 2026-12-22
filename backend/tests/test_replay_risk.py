from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from replay_risk import FIXED, GAPS, PROFILES, SCENARIOS, replay, score


def test_score_separates_false_alarms_and_missed_reds():
    assert score([(False, True, False), (True, False, True)]) == (1, 1, 0, 0)
    assert score([(True, True, False), (False, False, True)]) == (0, 0, 1, 1)


def test_frozen_feed_does_not_leak_outcome_and_baseline_is_strict():
    reports = [(10, 0)] + [None] * 5
    made = replay("normal", 20, reports, (10, 0))
    missed = replay("normal", 20, reports, (20, 0))
    assert not made[0] and missed[0] and made[1:] == missed[1:]
    assert not missed[2]


def test_replay_covers_all_profiles():
    assert set(FIXED) == set(PROFILES)
    rows = [replay(profile, gap, reports, outcome) for profile in PROFILES
            for reports, outcome in SCENARIOS.values() for gap in GAPS]
    assert len(rows) == 72
    assert score(rows) == (12, 8, 20, 18)
