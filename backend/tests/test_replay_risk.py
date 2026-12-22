from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from replay_risk import FIXED, GAPS, PROFILES, SCENARIOS, replay, replay_details, score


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



def test_warning_minutes_and_departure_cutoff():
    result = replay_details("normal", 20, [(1, 0)] * 3 + [(21, 0)] * 3, (21, 0))
    assert result.missed
    assert result.first_warning == result.first_red == result.first_fixed == 3
    assert result.departure_minute - result.first_warning == 27

    # A report at the scheduled/actual departure cannot count as an advance warning.
    late = replay_details("normal", 12, [(0, 0)] * 22 + [(100, 0)] * 2, (100, 0))
    assert late.missed and late.departure_minute == 22
    assert late.first_red is None and late.first_fixed is None


def test_longer_freeze_reports_remaining_misses_without_threshold_changes():
    rows = [replay(profile, gap, [(6, 0)] + [None] * 19, (19, 0))
            for profile in PROFILES for gap in GAPS]
    assert score(rows) == (0, 4, 0, 13)
