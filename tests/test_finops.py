import random

from gateway.events import Outbox
from gateway.finops import anomalies, attempts, forecast, reconcile, showback
from gateway.providers import Fake
from tests.helpers import DOWN, URL, M, body, client, services


async def test_showback_equals_the_ledger(ledger):
    sv = services(ledger, M("a", Fake(DOWN)), M("b", Fake("x"), price=2_000_000),
                  outbox=Outbox(ledger.db))
    async with client(sv) as c:
        for i in range(20):
            await c.post(URL, json=body(f"q{i}"))
    await sv.drain()
    with ledger.tx() as db:
        evs = attempts(db)
    sb = showback(evs)
    assert sb["t//a"]["failed_cost_micros"] == sb["t//a"]["cost_micros"] > 0
    r = reconcile(evs, {"t": ledger.balance("spend:t")})
    assert r["t"]["explained"] and r["t"]["gap"] == 0


def test_late_settle_is_named_not_hidden():
    evs = [{"tenant": "t", "cost_micros": 5, "late_settle": True},
           {"tenant": "t", "cost_micros": 7}]
    r = reconcile(evs, {"t": 7})
    assert r["t"]["explained"] and r["t"]["late_settle_excluded"] == 5


def test_forecast_and_anomaly():
    rng = random.Random(49)
    daily = [1000 + rng.randrange(-100, 100) for _ in range(30)]
    f = forecast(daily, 10)
    assert f["band"][0] <= f["projected_total"] <= f["band"][1]
    assert anomalies(daily) == []
    daily[25] = 5000
    assert anomalies(daily) == [25]
