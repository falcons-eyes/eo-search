"""Failure handling helpers: circuit breaker, bounded admission gate, small LRU map.

Nothing here knows about HTTP or the LLM protocol; api.py and llm.py wire them in.
All objects are used from the event loop only, except `LRU`, which is thread-safe.
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Hashable
from contextlib import asynccontextmanager
from typing import Generic, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class Busy(Exception):
    """No capacity right now. `retry_after` is a whole number of seconds (>= 1)."""

    def __init__(self, retry_after: int):
        super().__init__(f"busy, retry after {retry_after}s")
        self.retry_after = max(1, int(retry_after))


class Pass:
    """Permission for one upstream call, from CircuitBreaker.allow(). Pass it back to
    record_success / record_failure / release_probe so that only the call that was let
    through as the half-open probe can close or re-open the breaker."""

    __slots__ = ("gen", "probe")

    def __init__(self, gen: int, probe: bool):
        self.gen = gen
        self.probe = probe


class CircuitBreaker:
    """Classic three-state breaker.

    closed     every call is allowed; `failures` counts consecutive failures.
    open       after `threshold` consecutive failures; calls are refused for `reset_after` s.
    half_open  after that, exactly one probe call is let through. Its success closes the
               breaker, its failure opens it again for another `reset_after` s.

    Each trip starts a new generation. Outcomes of calls let through before the trip
    (stale passes) do not change the state, so a slow call that fails late cannot re-open
    the breaker under a probe, and only the probe's own pass can end the half-open state.
    Callers decide which failures count (see LLMClient for the LLM policy).
    """

    def __init__(self, threshold: int = 5, reset_after: float = 30.0, clock: Callable[[], float] = time.monotonic):
        self.threshold = max(1, threshold)
        self.reset_after = max(0.0, reset_after)
        self.clock = clock
        self.failures = 0
        self.opened_at: float | None = None
        self._gen = 0
        self._probe: Pass | None = None
        self.trips = 0

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        if self.clock() - self.opened_at >= self.reset_after:
            return "half_open"
        return "open"

    def allow(self) -> Pass | None:
        """A Pass if a call may go upstream now, else None. In half_open, only one caller
        at a time gets a (probe) pass."""
        st = self.state
        if st == "closed":
            return Pass(self._gen, False)
        if st == "half_open" and self._probe is None:
            self._probe = Pass(self._gen, True)
            return self._probe
        return None

    def retry_after(self) -> int:
        if self.opened_at is None:
            return 1
        return max(1, math.ceil(self.reset_after - (self.clock() - self.opened_at)))

    def _stale(self, p: Pass | None) -> bool:
        if p is None:
            return False
        if p.gen != self._gen:
            return True
        # Same generation while open/half-open: only the probe's pass is current.
        return self.opened_at is not None and p is not self._probe

    def record_success(self, p: Pass | None = None) -> None:
        if self._stale(p):
            return
        self.failures = 0
        self.opened_at = None
        self._probe = None

    def record_failure(self, p: Pass | None = None) -> None:
        if self._stale(p):
            return
        self.failures += 1
        probe_failed = p is not None and p.probe
        if probe_failed or (self.opened_at is None and self.failures >= self.threshold):
            self._gen += 1
            self.trips += 1
            self.opened_at = self.clock()
            self._probe = None

    def release_probe(self, p: Pass | None = None) -> None:
        """The call ended without a verdict (e.g. the client went away, or the failure was
        request-specific). If it was the probe, let another caller probe."""
        if p is not None and p is self._probe:
            self._probe = None

    def health(self) -> str:
        """ok | degraded | down."""
        st = self.state
        if st == "open":
            return "down"
        if st == "half_open" or self.failures:
            return "degraded"
        return "ok"


class SlotGate:
    """At most `capacity` holders at once, with a bounded, time-limited queue.

    `slot()` raises Busy at once when the queue is full or the estimated wait is longer
    than `max_wait`, and after `timeout` seconds of waiting otherwise. Slots are always
    released, also when the holder is cancelled (e.g. the client disconnected).
    """

    def __init__(self, capacity: int, max_queue: int, max_wait: float, name: str = "gate",
                 initial_hold: float = 0.0):
        self.capacity = max(1, capacity)
        self.max_queue = max(0, max_queue)
        self.max_wait = max(0.0, max_wait)
        self.name = name
        self._sem = asyncio.Semaphore(self.capacity)
        self.in_use = 0
        self.waiting = 0
        # Of those, callers of try_slot (short optional work such as a query rewrite).
        # They are admitted callers that already hold a reservation, so position() leaves
        # them out instead of counting the same caller twice.
        self.aux_in_use = 0
        self.aux_waiting = 0
        # Admitted callers that will need a slot soon (e.g. answers still searching).
        self.reserved = 0
        self.rejected = 0
        # Moving average of how long a slot is held (main work only, see try_slot); it
        # drives the wait estimate. `initial_hold` seeds it so that a cold start estimates too.
        self._hold = max(0.0, initial_hold)
        self._samples = 1 if initial_hold > 0 else 0

    @property
    def free(self) -> int:
        return self.capacity - self.in_use

    def est_wait(self) -> float:
        """Rough seconds until a newly queued caller would get a slot."""
        if self.in_use < self.capacity or not self._samples:
            return 0.0
        return self._hold * (self.waiting + 1) / self.capacity

    def retry_after(self, position: int | None = None) -> int:
        """Seconds until a caller at queue `position` (default: behind the current waiters)
        would likely get a slot."""
        hold = self._hold if self._samples else 5.0
        pos = self.waiting + 1 if position is None else max(1, position)
        return min(60, max(1, math.ceil(hold * pos / self.capacity)))

    def position(self) -> int:
        """Queue position of a caller admitted now (<= 0: a slot is free). Counts main
        holders and waiters plus reservations; aux (try_slot) users are reserved already."""
        main = (self.in_use - self.aux_in_use) + (self.waiting - self.aux_waiting)
        return main + self.reserved + 1 - self.capacity

    def saturated(self) -> bool:
        return self.in_use >= self.capacity and (
            self.waiting >= self.max_queue or (self.max_wait > 0 and self.est_wait() > self.max_wait)
        )

    def admit_saturated(self) -> bool:
        """Would a new caller, admitted now, wait too long? Counts reservations too, so a
        burst of arrivals is refused at the door instead of timing out in the queue."""
        position = self.position()
        if position <= 0:
            return False
        if position > self.max_queue:
            return True
        return bool(self.max_wait > 0 and self._samples and self._hold * position / self.capacity > self.max_wait)

    def reserve(self) -> "Reservation":
        self.reserved += 1
        return Reservation(self)

    def _note_hold(self, seconds: float) -> None:
        self._samples += 1
        a = 0.2 if self._samples > 5 else 1.0 / self._samples
        self._hold += a * (seconds - self._hold)

    async def _acquire(self, timeout: float | None, aux: bool = False) -> float:
        if self.saturated():
            self.rejected += 1
            raise Busy(self.retry_after())
        wait = self.max_wait if timeout is None else timeout
        self.waiting += 1
        self.aux_waiting += aux
        try:
            if wait > 0:
                await asyncio.wait_for(self._sem.acquire(), timeout=wait)
            elif self._sem.locked():
                raise asyncio.TimeoutError
            else:
                await self._sem.acquire()
        except asyncio.TimeoutError:
            self.rejected += 1
            raise Busy(self.retry_after()) from None
        finally:
            self.waiting -= 1
            self.aux_waiting -= aux
        self.in_use += 1
        self.aux_in_use += aux
        return time.monotonic()

    def _release(self, t0: float, note: bool = True, aux: bool = False) -> None:
        self.in_use -= 1
        self.aux_in_use -= aux
        self._sem.release()
        if note:
            self._note_hold(time.monotonic() - t0)

    @asynccontextmanager
    async def slot(self, timeout: float | None = None) -> AsyncIterator[None]:
        t0 = await self._acquire(timeout)
        completed = False
        try:
            yield
            completed = True
        except Exception:
            completed = True  # an error is still a measured hold; a cancellation is not
            raise
        finally:
            # A hold cut short by a disconnect would drag the estimate down; skip it.
            self._release(t0, note=completed)

    @asynccontextmanager
    async def try_slot(self, timeout: float) -> AsyncIterator[bool]:
        """Like slot(), but yields False instead of raising Busy. For short optional work,
        whose hold time is not counted in the wait estimate."""
        try:
            t0 = await self._acquire(timeout, aux=True)
        except Busy:
            yield False
            return
        try:
            yield True
        finally:
            self._release(t0, note=False, aux=True)

    def snapshot(self) -> dict:
        return {"in_use": self.in_use, "waiting": self.waiting, "reserved": self.reserved,
                "aux_in_use": self.aux_in_use,
                "capacity": self.capacity, "rejected": self.rejected}


class Reservation:
    """A place in SlotGate demand; release() is idempotent."""

    def __init__(self, gate: SlotGate):
        self.gate = gate
        self.live = True

    def release(self) -> None:
        if self.live:
            self.live = False
            self.gate.reserved -= 1


class LRU(Generic[K, V]):
    """Thread-safe bounded mapping; the least recently used entry is dropped first."""

    def __init__(self, size: int):
        self.size = max(1, size)
        self._d: OrderedDict[K, V] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: K) -> V | None:
        with self._lock:
            v = self._d.get(key)
            if v is not None:
                self._d.move_to_end(key)
            return v

    def put(self, key: K, value: V) -> None:
        with self._lock:
            self._d[key] = value
            self._d.move_to_end(key)
            while len(self._d) > self.size:
                self._d.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()

    def __len__(self) -> int:
        return len(self._d)


class RateLimitedLog:
    """Emit at most one message per `every` seconds per key (for repeated degradation warnings)."""

    def __init__(self, every: float = 60.0):
        self.every = every
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def ok(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if now - self._last.get(key, -1e9) < self.every:
                return False
            self._last[key] = now
            return True
