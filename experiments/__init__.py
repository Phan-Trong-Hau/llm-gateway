"""Week 36: stable assignment, sample-ratio-mismatch check, and the peeking trap (simulated)."""

import hashlib
import math
import random


def bucket(unit: str, salt: str, buckets: int = 10_000) -> int:
    """Same unit, same salt: same bucket forever; a new salt reshuffles."""
    return int.from_bytes(hashlib.sha256(f"{salt}:{unit}".encode()).digest()[:8], "big") % buckets


def arm(unit: str, salt: str, percent: float) -> str:
    return "treatment" if bucket(unit, salt) < percent * 100 else "control"


def srm_p(n_a: int, n_b: int, share_a: float) -> float:
    """Chi-square goodness of fit with 1 degree of freedom."""
    n = n_a + n_b
    ea, eb = n * share_a, n * (1 - share_a)
    x = (n_a - ea) ** 2 / ea + (n_b - eb) ** 2 / eb
    return math.erfc(math.sqrt(x / 2))


def z_test_p(sa, na, sb, nb) -> float:
    pa, pb = sa / na, sb / nb
    pp = (sa + sb) / (na + nb)
    se = math.sqrt(pp * (1 - pp) * (1 / na + 1 / nb)) or 1e-12
    return math.erfc(abs(pa - pb) / se / math.sqrt(2))


def aa(runs=2000, n=2000, rate=0.8, alpha=0.05, seed=36, peeks=1):
    """A/A: both arms identical. Returns the false positive rate; peeks>1 stops at the first
    significant look, which is the 'look every day and stop' mistake."""
    rng, fp = random.Random(seed), 0
    for _ in range(runs):
        sa = sb = na = nb = 0
        hit = False
        for k in range(1, peeks + 1):
            m = n * k // peeks
            while na < m:
                sa += rng.random() < rate
                sb += rng.random() < rate
                na += 1
                nb += 1
            if z_test_p(sa, na, sb, nb) < alpha:
                hit = True
                break
        fp += hit
    return fp / runs
