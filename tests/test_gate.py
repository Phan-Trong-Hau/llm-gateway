"""Gate on the valid split of the author-written routing data (labels from local models)."""

import json

import pytest

from eval.gate import gate
from eval.splits import open_locked, rows

PRE = json.load(open("eval/prereg.json"))
STRONG = {"default": "strong"}
CHEAP = {"default": "cheap"}
LOGISTIC = {"default": "cheap", "router": {"kind": "logistic", "weights": PRE["weights"],
                                           "threshold": PRE["threshold"]}}


def run(body, base):
    return gate(body, base, rows("valid"), PRE["delta"], PRE["min_saving"], PRE["family_guard"])


def test_bad_policies_are_blocked():
    assert not run(STRONG, CHEAP)["pass"]  # costs more and loses accuracy
    assert not run(CHEAP, CHEAP)["pass"]  # no saving: not worth a release
    bad = {"default": "cheap", "router": {"kind": "rules", "rules": [
        {"feature": "len_chars", "op": ">=", "value": 0}]}}  # sends everything to strong
    assert not run(bad, CHEAP)["pass"]


def test_router_against_always_strong():
    """Recorded result: accuracy is not worse, but on valid the saving is 25%, under the 30%
    registered beforehand, so the gate blocks it."""
    r = run(LOGISTIC, STRONG)
    assert r["checks"]["non_inferior"] and not r["checks"]["saves_enough"] and not r["pass"]


def test_locked_set_needs_the_frozen_registration():
    with pytest.raises(PermissionError):
        rows("locked")
    assert PRE["max_openings"] == 1
    assert open_locked is not None  # opening it here would add to the access log
