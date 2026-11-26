import sqlite3

import pytest

from gateway.engine import Engine, candidates
from gateway.pricing import Price, PriceBook, reconcile_usage
from gateway.providers import Delta, Fake, Usage
from tests.helpers import M, call, clean


@pytest.fixture
def book(ledger):
    b = PriceBook(ledger.db)
    b.add("m", 1_000_000, 2_000_000, 100_000, 100.0, "u")
    b.add("m", 3_000_000, 4_000_000, 300_000, 200.0, "u")  # price change in the middle of a day
    return b


def test_past_is_recomputed_with_past_price(book):
    assert book.at("m", 99.9) is None
    assert book.at("m", 150).input == 1_000_000
    assert book.at("m", 199.999).output == 2_000_000
    assert book.at("m", 200).output == 4_000_000


def test_overlap_rejected_by_database(book, ledger):
    with pytest.raises(sqlite3.IntegrityError):
        book.add("m", 1, 1, 1, 150.0, "u")
    with pytest.raises(sqlite3.IntegrityError), ledger.tx() as db:
        db.execute("INSERT INTO price_version VALUES ('x','m',0,101,'USD',1,1,1,'u')")


def test_rounding_up_and_cached():
    p = Price(3, 0, 1)
    assert p.cost(1, 0) == 1  # 0.000003 micro-dollars rounds up, never to zero
    assert Price(1_000_000, 0, 100_000).cost(10, 0, 4) == 7  # 6 + 0.4
    assert Price(1_000_000, 0, 0).cost(10, 0, 99) == 0  # cached is clamped to the input


def test_floats_refused(book):
    with pytest.raises(ValueError):
        book.add("m", 1.5, 1, 1, 300.0, "u")


def test_unpriced_model_is_never_a_candidate(book):
    assert [m.name for m in candidates([M("m", None), M("new", None)], 0, False, book=book)] == [
        "m"]


async def test_charge_matches_provider_usage(ledger, book):
    m = M("m", Fake("x", Delta(usage=Usage(1000, 10, 400))))
    e = Engine([m], ledger, book=book)
    tr = []
    c = call()
    c.req.messages = [{"role": "user", "content": "a" * 2000}]
    [d async for d in e.run(c, tr)]
    want = 600 * 3 + 120 + 40
    assert tr[0]["usage_source"] == "provider" and tr[0]["cost_micros"] == want
    assert ledger.balance("spend:t") == want
    assert reconcile_usage(tr, book) == []
    assert reconcile_usage([{**tr[0], "cost_micros": 1}], book)[0]["recomputed"] == want
    clean(ledger)


@pytest.mark.parametrize("u", [Usage(10**9, 1), Usage(1, 10**9), Usage(5, 1, 9)])
async def test_implausible_usage_is_not_charged_but_queued(ledger, u):
    tr = []
    [d async for d in Engine([M("a", Fake("x", Delta(usage=u)))], ledger).run(call(), tr)]
    assert tr[0]["usage_source"] == "estimated"
    with ledger.tx() as db:
        assert db.execute("SELECT reason FROM recon").fetchall() == [("implausible_usage",)]
    clean(ledger)


async def test_rate_limited_attempt_is_free_but_timeout_is_not(ledger):
    from gateway.types import ProviderError
    tr = []
    e = Engine([M("a", Fake(ProviderError("rate_limited", True))), M("b", Fake("x"), price=2_000_000)],
               ledger)
    [d async for d in e.run(call(), tr)]
    assert tr[0]["cost_micros"] == 0
    tr = []
    e = Engine([M("a", Fake(5.0, "x"), ttft_timeout=0.02), M("b", Fake("x"), price=2_000_000)],
               ledger)
    [d async for d in e.run(call(), tr)]
    assert tr[0]["outcome"] == "timeout" and tr[0]["cost_micros"] > 0
    clean(ledger)
