import random

from eval.ope import run as ope
from experiments import aa, arm, bucket, srm_p
from gateway.db import Database
from gateway.drift import canary, latency_shift, price_change, prompt_shift, rate_shift
from gateway.pricing import PriceBook
from labs.batching import formula_check, simulate
from labs.load_routing import simulate as route


def test_assignment_is_stable_and_balanced():
    assert all(arm(f"u{i}", "exp1", 50) == arm(f"u{i}", "exp1", 50) for i in range(100))
    n = sum(arm(f"u{i}", "exp1", 10) == "treatment" for i in range(20000))
    assert 1800 < n < 2200
    moved = sum(bucket(f"u{i}", "a") != bucket(f"u{i}", "b") for i in range(1000))
    assert moved > 990


def test_srm_detects_a_broken_split():
    assert srm_p(5000, 5000, 0.5) > 0.5
    assert srm_p(5300, 4700, 0.5) < 1e-6


def test_aa_false_positive_rate_and_the_peeking_trap():
    assert 0.035 <= aa(runs=2000) <= 0.065
    assert aa(runs=1000, peeks=10) > 0.12  # looking every day and stopping inflates it


def test_ope_recovers_known_values_and_fails_without_support():
    r = ope(reps=60)
    for k, v in r.items():
        if "eps=0.2" in k:
            assert all(abs(v[m]["bias"]) < 0.01 for m in ("ips", "snips", "dr")), k
    assert abs(r["always_strong|eps=0.0"]["ips"]["bias"]) > 0.2


def test_five_injected_changes_are_detected_and_quiet_data_is_not(tmp_path):
    rng = random.Random(39)
    base = [rng.lognormvariate(5, 0.5) for _ in range(2000)]
    same = [rng.lognormvariate(5, 0.5) for _ in range(2000)]
    longer = [rng.lognormvariate(5.6, 0.5) for _ in range(2000)]
    assert not prompt_shift(base, same)[0] and prompt_shift(base, longer)[0]
    exp = {f"q{i}": f"a{i}" for i in range(20)}
    assert not canary(exp, {**exp, "q1": "x"})[0]
    assert canary(exp, {k: v + "!" for k, v in exp.items()})[0]  # model swapped behind name
    book = PriceBook(Database(str(tmp_path / "p.db")))
    book.add("m", 1, 2, 1, 0.0, "u")
    book.add("m", 1, 3, 1, 100.0, "u")
    assert price_change(book, "m", 50, 150)[0] and not price_change(book, "m", 10, 50)[0]
    assert rate_shift(20, 1000, 60, 1000)[0] and not rate_shift(20, 1000, 25, 1000)[0]
    lat = [rng.uniform(0.9, 1.1) for _ in range(500)]
    assert latency_shift(lat, [x * 2 for x in lat])[0] and not latency_shift(lat, lat)[0]


def test_batching_matches_formula_and_continuous_wins():
    f = formula_check()
    assert abs(f["formula_s"] - f["stepped_s"]) < 1e-9
    s, c = simulate("static", 1.5, n=600), simulate("continuous", 1.5, n=600)
    assert c["p99_s"] < s["p99_s"] and c["ttft_p99_s"] < s["ttft_p99_s"] / 5


def test_unbounded_affinity_overloads_one_replica():
    a = route("affinity", rate=30, prefixes=400, hot=0.3)
    b = route("affinity_bounded", rate=30, prefixes=400, hot=0.3)
    lw = route("least_work", rate=30, prefixes=400, hot=0.3)
    assert a["max_share"] > 0.45 and b["p99_ms"] < a["p99_ms"] and lw["p99_ms"] <= b["p99_ms"]
