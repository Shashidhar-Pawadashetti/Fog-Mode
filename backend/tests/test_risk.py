from risk import assess, transition, walking_p80

def test_risk_increases_with_delay():
    assert assess(20, 0, 0, 1, 6, 2, .15) < .1
    amber = assess(20, 12, 0, 1, 6, 2, .15)
    assert .25 < amber < .60
    assert assess(20, 25, 0, 1, 6, 2, .15) > .95

def test_hysteresis():
    assert transition("CLEAR", .42, 20, "normal") == ("CLEAR", "AMBER", 1)
    assert transition("CLEAR", .42, 20, "normal", "AMBER", 1) == ("AMBER", None, 0)
    assert transition("AMBER", .20, 20, "normal")[0] == "AMBER"
    assert transition("AMBER", .10, 20, "normal")[0] == "CLEAR"
    assert transition("AMBER", .70, 20, "normal")[0] == "RED"
    assert transition("RED", .45, 20, "normal")[0] == "RED"
    assert transition("RED", .10, 20, "normal")[0] == "CLEAR"

def test_profiles_and_freshness():
    assert walking_p80(6, 2, "step-free") > walking_p80(6, 2, "normal")
    assert assess(20, 8, 15, 1, 6, 2, .15) > assess(20, 8, 0, 1, 6, 2, .15)
