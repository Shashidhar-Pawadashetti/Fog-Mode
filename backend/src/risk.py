"""Pure, deterministic risk calculation and hysteresis for Fog Mode."""
import math
import random

# Walking multiplier, Amber entry, Red entry, Red exit.
PROFILES = {"normal": (1.0, .25, .60, .40), "luggage": (1.30, .22, .55, .35), "step-free": (1.65, .20, .50, .30)}
ORDER = {"CLEAR": 0, "AMBER": 1, "RED": 2}


def assess(slack_min, delay_min, age_min, stops, walk_mean, walk_spread,
           platform_change_prob, profile="normal", onward_delay=0, seed=42, n=2000):
    """Sample uncertainty; inputs in minutes, result in [0,1]. Not a calibrated forecast."""
    scale = PROFILES[profile][0]
    rng = random.Random(seed)
    mean = max(.1, walk_mean * scale)
    sd = max(.1, walk_spread * scale)
    sigma2 = math.log1p((sd / mean) ** 2)
    mu = math.log(mean) - sigma2 / 2
    spread = .5 + .5 * max(0, age_min) + .35 * max(0, stops)
    misses = 0
    for _ in range(n):
        drift = rng.gammavariate(1.5, spread / 1.5)
        arrival = max(0, delay_min + drift + rng.gauss(0, .4 + age_min * .15))
        transfer = rng.lognormvariate(mu, math.sqrt(sigma2))
        if rng.random() < platform_change_prob:
            transfer += rng.uniform(3, 5)
        departure = slack_min + max(0, onward_delay + rng.gauss(0, 1))
        misses += arrival + transfer > departure
    return round(misses / n, 4)


def walking_p80(mean, spread, profile):
    factor = PROFILES[profile][0]
    mean, spread = max(.1, mean * factor), max(.1, spread * factor)
    variance = math.log1p((spread / mean) ** 2)
    return math.exp(math.log(mean) - variance / 2 + .841621 * math.sqrt(variance))


def transition(current, p, minutes_to_arrival, profile, pending=None, streak=0, certain=False):
    """Amber requires two distinct readings; Red can escalate immediately."""
    _, amber_at, red_at, red_exit = PROFILES[profile]
    if certain or p > red_at:
        target = "RED"
    elif current == "RED" and p >= red_exit:
        target = "RED"
    elif current == "AMBER" and p >= .15:
        target = "AMBER"
    elif minutes_to_arrival <= 35 and p > amber_at:
        target = "AMBER"
    else:
        target = "CLEAR"
    if target == "AMBER" and current == "CLEAR":
        count = streak + 1 if pending == target else 1
        if count < 2:
            return current, target, count
    return target, None, 0
