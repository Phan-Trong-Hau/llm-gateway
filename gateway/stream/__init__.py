"""Incremental SSE parser and a bounded hand-off queue."""

import asyncio
import codecs
import contextlib
import time


class SSETooLarge(Exception):
    pass


class SSEParser:
    """Bytes in, event data out. Handles CR, LF, CRLF and splits at any byte, UTF-8 included.

    A network chunk is not an event: it may hold half of one or several."""

    def __init__(self, max_event: int = 1 << 20):
        self._dec = codecs.getincrementaldecoder("utf-8")("strict")
        self._line: list[str] = []
        self._size = 0
        self._data: list[str] = []
        self._data_size = 0
        self._cr = False
        self._start = True
        self.max = max_event

    def feed(self, chunk: bytes, final: bool = False) -> list[str]:
        text = self._dec.decode(chunk, final)
        if self._start and text:
            self._start = False
            text = text.removeprefix("﻿")
        if self._cr and text:
            self._cr = False
            text = text.removeprefix("\n")
        if text.endswith("\r"):
            self._cr = True
        out: list[str] = []
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        for i, part in enumerate(lines):
            self._line.append(part)
            self._size += len(part)
            if self._size + self._data_size > self.max:
                raise SSETooLarge
            if i < len(lines) - 1:
                line = "".join(self._line)
                self._line, self._size = [], 0
                self._on_line(line, out)
        return out

    def _on_line(self, line: str, out: list[str]) -> None:
        if not line:
            if self._data:
                out.append("\n".join(self._data))
            self._data, self._data_size = [], 0
        elif line.startswith("data:"):
            v = line[5:].removeprefix(" ")
            self._data.append(v)
            self._data_size += len(v)
        # comments, event:, id: and retry: are not used by chat APIs


class Pipe:
    """Bounded by item count and by bytes. A slow reader blocks the writer, so the provider
    socket stops being read: memory per request has a ceiling."""

    def __init__(self, max_items: int = 64, max_bytes: int = 256 * 1024):
        self.max_items, self.max_bytes = max_items, max_bytes
        self.items: list[tuple[object, int]] = []
        self.bytes = 0
        self.peak_bytes = 0
        self.error: BaseException | None = None
        self.closed = False
        self._wake = asyncio.Event()
        self._room = asyncio.Event()

    async def put(self, item, size: int, deadline: float) -> None:
        while self.items and (len(self.items) >= self.max_items
                              or self.bytes + size > self.max_bytes):
            self._room.clear()
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            async with asyncio.timeout(left):
                await self._room.wait()
        self.items.append((item, size))
        self.bytes += size
        self.peak_bytes = max(self.peak_bytes, self.bytes)
        self._wake.set()

    def close(self, error: BaseException | None = None) -> None:
        self.error, self.closed = error, True
        self._wake.set()

    async def get(self):
        """Next item; StopAsyncIteration at the end; the producer's error after its items."""
        while not self.items:
            if self.closed:
                if self.error is not None:
                    raise self.error
                raise StopAsyncIteration
            self._wake.clear()
            await self._wake.wait()
        item, size = self.items.pop(0)
        self.bytes -= size
        self._room.set()
        return item


async def cancel_and_wait(task: asyncio.Task) -> None:
    """Cancel and wait for cleanup, without hiding cancellation of the caller."""
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await asyncio.wait({task})
