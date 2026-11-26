import json

import httpx
import pytest

from fakeprovider.core import frames, parse, plan
from fakeprovider.server import Fakes
from gateway.providers import OpenAICompatible, ProviderError
from gateway.providers.base import make_client
from gateway.types import ModelRequest
from tests.helpers import MSG, serve

BODY = json.dumps({"messages": MSG}).encode()


def run(spec, body=BODY):
    return frames(plan(parse(spec), body), body)


@pytest.mark.parametrize("spec", ["n=20;seed=1;ttft=5;itl=3;jitter=2", "cut=3;seed=2", "bytes=3",
                                  "p_429=0.5;p_cut=0.5;seed=9", "badframe=1;badusage=1"])
def test_same_seed_same_bytes(spec):
    assert run(spec) == run(spec)


def test_different_seed_or_body_differs():
    assert run("seed=1") != run("seed=2")
    assert run("seed=1") != run("seed=1", b'{"messages":[]}')


def test_probabilities_are_respected():
    sc = parse("p_429=0.3;seed=4")
    hits = sum(plan(sc, str(i).encode()).get("status") == 429 for i in range(2000))
    assert 520 < hits < 680


def test_unknown_key_rejected():
    with pytest.raises(ValueError):
        parse("tftt=3")


@pytest.mark.parametrize("spec,code", [
    ("status=429;retry_after=2", "rate_limited"), ("status=503", "unavailable"),
    ("cut=2", "transport"), ("badjson=1", "bad_payload"), ("nofinish=1", "truncated_stream"),
])
async def test_over_the_wire_failures(spec, code):
    async with serve(Fakes(spec)) as port:
        p = OpenAICompatible(f"http://127.0.0.1:{port}/v1", "m", "k", make_client(True))
        with pytest.raises(ProviderError) as e:
            [d async for d in p.stream(ModelRequest(MSG, 5))]
        assert e.value.code == code and "SECRET" not in repr(e.value)
        if "retry_after" in spec:
            assert e.value.retry_after == 2
        await p.client.aclose()


@pytest.mark.parametrize("spec", ["n=8", "n=8;bytes=1", "n=8;bytes=2;badframe=1"])
async def test_over_the_wire_ok(spec):
    async with serve(Fakes(spec)) as port:
        p = OpenAICompatible(f"http://127.0.0.1:{port}/v1", "m", "k", make_client(True))
        ds = [d async for d in p.stream(ModelRequest(MSG, 5))]
        assert len("".join(d.text for d in ds).split()) == 8
        assert [d.usage.output for d in ds if d.usage] == [8]
        async with httpx.AsyncClient() as c:
            log = (await c.get(f"http://127.0.0.1:{port}/log")).json()
        assert log[0]["auth"] and "messages" not in json.dumps(log)
        await p.client.aclose()
