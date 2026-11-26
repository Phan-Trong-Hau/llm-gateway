import asyncio
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gateway.stream import Pipe, SSEParser, SSETooLarge

DOC = 'data: {"a":"chào 😀"}\n\n: c\r\nevent: x\r\ndata: one\r\ndata: two\r\n\r\ndata:z\r\r'.encode()
WANT = ['{"a":"chào 😀"}', "one\ntwo", "z"]


def test_every_single_split():
    for i in range(len(DOC) + 1):
        p = SSEParser()
        assert p.feed(DOC[:i]) + p.feed(DOC[i:]) == WANT, i


def test_every_pair_of_splits():
    for i in range(len(DOC)):
        for j in range(i, len(DOC)):
            p = SSEParser()
            assert p.feed(DOC[:i]) + p.feed(DOC[i:j]) + p.feed(DOC[j:]) == WANT


@settings(max_examples=300, deadline=None)
@given(st.lists(st.integers(1, 9), min_size=1))
def test_arbitrary_chunking(sizes):
    p, out, at, i = SSEParser(), [], 0, 0
    while at < len(DOC):
        n = sizes[i % len(sizes)]
        out += p.feed(DOC[at:at + n])
        at, i = at + n, i + 1
    assert out == WANT


@settings(max_examples=300, deadline=None)
@given(st.binary(max_size=200))
def test_garbage_never_hangs_or_crashes_oddly(b):
    try:
        SSEParser().feed(b, True)
    except UnicodeDecodeError:
        pass


def test_event_size_is_bounded():
    p = SSEParser(max_event=1000)
    with pytest.raises(SSETooLarge):
        for _ in range(100):
            p.feed(b"data: " + b"x" * 50 + b"\n")
    with pytest.raises(SSETooLarge):
        SSEParser(max_event=1000).feed(b"x" * 2000)


async def test_pipe_backpressure_is_bounded():
    p, sent = Pipe(max_items=10, max_bytes=1000), 0

    async def writer():
        nonlocal sent
        for _ in range(1000):
            await p.put("x", 100, time.monotonic() + 5)
            sent += 1
        p.close()
    t = asyncio.create_task(writer())
    await asyncio.sleep(0.02)
    assert sent == 10 and p.bytes == 1000
    n = 0
    with pytest.raises(StopAsyncIteration):
        while True:
            await p.get()
            n += 1
    assert n == 1000 and p.peak_bytes <= 1000
    await t


async def test_pipe_blocked_writer_hits_the_deadline():
    p = Pipe(max_items=1)
    await p.put("x", 1, time.monotonic() + 1)
    with pytest.raises(TimeoutError):
        await p.put("y", 1, time.monotonic() + 0.02)


async def test_pipe_error_after_items():
    p = Pipe()
    await p.put("x", 1, time.monotonic() + 1)
    p.close(ValueError("e"))
    assert await p.get() == "x"
    with pytest.raises(ValueError):
        await p.get()
