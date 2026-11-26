"""Deficit round robin over tenants, weighted by estimated tokens, with a bounded queue."""

import asyncio
import math
import time
from collections import OrderedDict, deque

from gateway.types import GatewayError


class _Class:
    def __init__(self):
        self.queues: OrderedDict[str, deque] = OrderedDict()
        self.deficit: dict[str, float] = {}
        self.weight: dict[str, float] = {}
        self.size = 0

    def add(self, tenant, weight, w):
        if tenant not in self.queues:
            self.queues[tenant] = deque()
            self.deficit[tenant] = 0.0
        self.weight[tenant] = weight
        self.queues[tenant].append(w)
        self.size += 1

    def _drop_empty(self, tenant):
        if not self.queues[tenant]:
            del self.queues[tenant], self.deficit[tenant], self.weight[tenant]

    def remove(self, tenant, w):
        q = self.queues.get(tenant)
        if q and w in q:
            q.remove(w)
            self.size -= 1
            self._drop_empty(tenant)

    def pop(self, quantum):
        while True:
            t = next(iter(self.queues))
            w = self.queues[t][0]
            if self.deficit[t] >= w.cost:
                self.deficit[t] -= w.cost
                self.queues[t].popleft()
                self.size -= 1
                self._drop_empty(t)
                return w
            self.deficit[t] += quantum * self.weight[t]
            if self.deficit[t] < w.cost or len(self.queues) > 1:
                self.queues.move_to_end(t)


class _Waiter:
    __slots__ = ("cost", "fut")

    def __init__(self, cost, fut):
        self.cost, self.fut = cost, fut


class Scheduler:
    """limit: callable returning the current concurrency limit (adaptive or fixed).

    Two priority classes. High goes first but at most high_share of grants while low waits."""

    def __init__(self, limit, max_queue: int = 512, per_tenant: int = 128, quantum: float = 4096,
                 high_share: int = 4, max_wait: float = 5.0, clock=time.monotonic):
        self.limit, self.max_queue, self.per_tenant = limit, max_queue, per_tenant
        self.quantum, self.high_share, self.max_wait, self.clock = (quantum, high_share, max_wait,
                                                                    clock)
        self.classes = [_Class(), _Class()]
        self.inflight, self.streak, self.service = 0, 0, 0.0
        self.shed = 0

    def queued(self) -> int:
        return sum(c.size for c in self.classes)

    def _reject(self, code):
        self.shed += 1
        raise GatewayError(503, code, retry_after=max(1, math.ceil(self.expected_wait())))

    def expected_wait(self) -> float:
        """Little's law: queue length / throughput, throughput = limit / service time."""
        return self._wait(self.queued())

    def _wait(self, ahead: int) -> float:
        return (ahead + 1) * self.service / max(1, self.limit())

    def _ahead(self, tenant: str) -> int:
        """Round robin: a tenant waits for its own queue times the number of rivals, not for
        everything a noisy tenant has queued."""
        own, rivals = 0, 1
        for c in self.classes:
            own += len(c.queues.get(tenant, ()))
            rivals += len(c.queues.keys() - {tenant})
        return min(self.queued(), (own + 1) * rivals)

    def _push_out(self, tenant: str) -> bool:
        """Queue full: drop the newest waiter of the longest queue instead of the newcomer, so
        one tenant cannot occupy the shared queue."""
        cls, t, n = max(((c, t, len(q)) for c in self.classes for t, q in c.queues.items()),
                        key=lambda x: x[2])
        mine = sum(len(c.queues.get(tenant, ())) for c in self.classes)
        if t == tenant or n <= mine + 1:
            return False
        w = cls.queues[t][-1]
        cls.remove(t, w)
        if not w.fut.done():
            self.shed += 1
            w.fut.set_exception(GatewayError(503, "overloaded", retry_after=1))
        return True

    async def acquire(self, tenant: str, cost: float, weight: float = 1.0, priority: int = 0,
                      deadline: float = math.inf) -> float:
        """Returns seconds waited. The caller must call release() exactly once."""
        n = self.queued()
        if n == 0 and self.inflight < self.limit():
            self.inflight += 1
            return 0.0
        cls = self.classes[priority]
        cap = self.max_queue if priority else self.max_queue // 2  # low priority sheds first
        if len(cls.queues.get(tenant, ())) >= self.per_tenant:
            self._reject("overloaded")
        if n >= cap and not (n and self._push_out(tenant)):
            self._reject("overloaded")
        start = self.clock()
        patience = min(self.max_wait, deadline - start)
        wait = self._wait(self._ahead(tenant))
        if wait > patience or wait + self.service > deadline - start:
            self._reject("overloaded")  # would time out anyway: refuse before spending anything
        w = _Waiter(min(max(cost, 1.0), 1e6), asyncio.get_running_loop().create_future())
        cls.add(tenant, weight, w)
        self._dispatch()
        try:
            async with asyncio.timeout(patience):
                await w.fut
        except BaseException as e:
            if w.fut.done() and not w.fut.cancelled() and w.fut.exception() is None:
                self.release()  # granted at the same moment we gave up
            else:
                cls.remove(tenant, w)
            if isinstance(e, TimeoutError):
                self._reject("overloaded")
            raise
        return self.clock() - start

    def release(self, service: float | None = None) -> None:
        self.inflight -= 1
        if service is not None:
            self.service = service if not self.service else 0.9 * self.service + 0.1 * service
        self._dispatch()

    def _dispatch(self) -> None:
        while self.inflight < self.limit() and self.queued():
            low, high = self.classes
            if high.size and (not low.size or self.streak < self.high_share):
                cls, self.streak = high, self.streak + 1
            else:
                cls, self.streak = low, 0
            w = cls.pop(self.quantum)
            if not w.fut.done():
                self.inflight += 1
                w.fut.set_result(None)
