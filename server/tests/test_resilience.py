"""Unit tests for eo_search.resilience, the LLM client's retry/breaker/timeouts (fake
upstream via httpx.MockTransport) and the diverse-pick algorithm."""

import asyncio
import json
import random

import httpx
import pytest

from eo_search.config import Settings
from eo_search.llm import LLMClient, LLMError, LLMUnavailable
from eo_search.resilience import LRU, Busy, CircuitBreaker, SlotGate

# ---------------------------------------------------------------- breaker


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_breaker_opens_after_threshold_and_probes_once():
    clk = Clock()
    b = CircuitBreaker(threshold=3, reset_after=30, clock=clk)
    assert b.state == "closed" and b.health() == "ok" and b.allow()
    b.record_failure()
    b.record_failure()
    assert b.state == "closed" and b.health() == "degraded" and b.allow()
    b.record_failure()
    assert b.state == "open" and b.health() == "down" and not b.allow()
    assert b.retry_after() == 30
    clk.t += 10
    assert b.retry_after() == 20 and not b.allow()
    clk.t += 20
    assert b.state == "half_open" and b.health() == "degraded"
    probe = b.allow()
    assert probe is not None and probe.probe   # the probe
    assert b.allow() is None                   # only one probe at a time
    b.record_failure(probe)                    # probe failed: open again for a full period
    assert b.state == "open" and b.retry_after() == 30 and b.trips == 2
    clk.t += 30
    probe = b.allow()
    assert probe
    b.record_success(probe)
    assert b.state == "closed" and b.failures == 0 and b.health() == "ok"


def test_breaker_success_resets_count_and_probe_can_be_released():
    clk = Clock()
    b = CircuitBreaker(threshold=2, reset_after=5, clock=clk)
    b.record_failure()
    b.record_success()
    b.record_failure()
    assert b.state == "closed"  # failures must be consecutive
    b.record_failure()
    clk.t += 5
    probe = b.allow()
    assert probe and not b.allow()
    b.release_probe(probe)  # e.g. the client disconnected before any verdict
    assert b.allow()


def test_breaker_probe_is_owned_by_its_pass():
    """Review L3: only the probe's own pass can close or re-open a half-open breaker;
    late outcomes of calls let through before the trip change nothing."""
    clk = Clock()
    b = CircuitBreaker(threshold=2, reset_after=5, clock=clk)
    early = [b.allow() for _ in range(3)]       # three calls in flight while closed
    b.record_failure(early[0])
    b.record_failure(early[1])                  # trips
    assert b.state == "open" and b.trips == 1
    clk.t += 5
    probe = b.allow()
    assert probe and probe.probe
    b.record_failure(early[2])                  # stale: must not re-open under the probe
    assert b.state == "half_open" and b.trips == 1
    b.release_probe(early[2])                   # not the probe: the probe stays taken
    assert b.allow() is None
    b.record_success(early[2])                  # stale success does not close either
    assert b.state == "half_open"
    b.record_success(probe)
    assert b.state == "closed"
    # A late failure from before the trip does not count in the new period.
    b.record_failure(early[0])
    assert b.failures == 0


# ---------------------------------------------------------------- gate


def test_gate_limits_concurrency_and_rejects_when_queue_full():
    async def run():
        g = SlotGate(capacity=2, max_queue=1, max_wait=5)
        peak = inflight = 0
        release = asyncio.Event()

        async def hold():
            nonlocal peak, inflight
            async with g.slot():
                inflight += 1
                peak = max(peak, inflight)
                await release.wait()
                inflight -= 1

        tasks = [asyncio.create_task(hold()) for _ in range(3)]  # 2 run, 1 queued
        await asyncio.sleep(0.01)
        assert g.in_use == 2 and g.waiting == 1 and g.saturated()
        with pytest.raises(Busy) as e:
            async with g.slot():
                pass
        assert e.value.retry_after >= 1 and g.rejected == 1
        release.set()
        await asyncio.gather(*tasks)
        assert peak == 2 and g.in_use == 0 and g.waiting == 0 and not g.saturated()

    asyncio.run(run())


def test_gate_times_out_and_frees_slot_on_cancel():
    async def run():
        g = SlotGate(capacity=1, max_queue=10, max_wait=60)
        started = asyncio.Event()

        async def hold_forever():
            async with g.slot():
                started.set()
                await asyncio.sleep(3600)

        t = asyncio.create_task(hold_forever())
        await started.wait()
        with pytest.raises(Busy):
            async with g.slot(timeout=0.05):
                pass
        async with g.try_slot(0.01) as ok:
            assert ok is False
        assert g.waiting == 0
        t.cancel()  # e.g. the client went away
        await asyncio.gather(t, return_exceptions=True)
        assert g.in_use == 0
        async with g.try_slot(0.01) as ok:
            assert ok is True and g.in_use == 1
        assert g.in_use == 0

    asyncio.run(run())


def test_gate_estimates_wait_from_hold_times():
    async def run():
        g = SlotGate(capacity=1, max_queue=100, max_wait=0.5)
        for _ in range(3):
            async with g.slot():
                await asyncio.sleep(0.05)
        assert 0.03 < g._hold < 0.2
        g._hold = 1.0  # pretend each answer takes 1 s
        blocker = asyncio.Event()

        async def hold():
            async with g.slot():
                await blocker.wait()

        t = asyncio.create_task(hold())
        await asyncio.sleep(0.01)
        assert g.est_wait() == 1.0 and g.saturated()  # 1 s > max_wait 0.5 s: refuse at once
        with pytest.raises(Busy):
            async with g.slot():
                pass
        blocker.set()
        await t

    asyncio.run(run())


def test_gate_cold_start_estimate_and_admission():
    async def run():
        # 2 slots, answers assumed to take 8 s, nobody should wait more than 20 s.
        g = SlotGate(capacity=2, max_queue=12, max_wait=20, initial_hold=8)
        tickets = []
        admitted = 0
        while not g.admit_saturated():
            tickets.append(g.reserve())
            admitted += 1
        # Positions 1..5 wait <= 8*5/2 = 20 s; the 8th caller (position 6) is refused.
        assert admitted == 7 and g.position() == 6 and g.retry_after(g.position()) == 24
        for t in tickets:
            t.release()
            t.release()  # idempotent
        assert g.reserved == 0 and not g.admit_saturated()
        # Optional work does not change the estimate.
        async with g.try_slot(0.1) as ok:
            assert ok
        assert g._hold == 8

    asyncio.run(run())


def test_lru_is_bounded():
    c = LRU(3)
    for i in range(10):
        c.put(i, str(i))
    assert len(c) == 3 and c.get(0) is None and c.get(9) == "9"
    c.get(7)
    c.put(10, "10")
    assert c.get(7) == "7" and c.get(8) is None


# ---------------------------------------------------------------- LLM client (fake upstream)


def _settings(**kw):
    base = dict(llm_base_url="http://llm.test/v1", llm_model="m", llm_api_key="k", llm_retry_backoff=0.01,
                llm_breaker_failures=3, llm_breaker_reset=60, llm_first_token_timeout=2, llm_read_timeout=2,
                llm_total_timeout=10)
    base.update(kw)
    return Settings(**base)


def _sse_body(pieces):
    out = b"".join(f"data: {json.dumps({'choices': [{'delta': {'content': p}}]})}\n\n".encode() for p in pieces)
    return out + b"data: [DONE]\n\n"


class Upstream:
    """Scripted fake chat endpoint: each request takes the next behaviour from `script`."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = 0

    async def __call__(self, request):
        self.requests += 1
        body = json.loads(request.content)
        assert request.headers["authorization"] == "Bearer k"
        kind = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if kind == "ok":
            if body["stream"]:
                return httpx.Response(200, content=_sse_body(["안녕", "하세요"]))
            return httpx.Response(200, json={"choices": [{"message": {"content": "짧은 답"}}]})
        if kind == "refused":
            raise httpx.ConnectError("refused")
        if kind == "slow":
            async def slow():
                await asyncio.sleep(5)
                yield _sse_body(["늦음"])
            return httpx.Response(200, content=slow())
        if kind == "midway":
            async def broken():
                yield _sse_body(["첫 조각"]).split(b"data: [DONE]")[0]
                raise httpx.ReadError("reset")
            return httpx.Response(200, content=broken())
        return httpx.Response(int(kind))


async def _collect(client, n=None):
    out = []
    async for p in client.stream([{"role": "user", "content": "q"}]):
        out.append(p)
    return out


def test_llm_retries_once_before_first_token():
    async def run():
        up = Upstream(["503", "ok"])
        c = LLMClient(_settings(), transport=httpx.MockTransport(up))
        assert await _collect(c) == ["안녕", "하세요"]
        assert up.requests == 2 and c.retries == 1
        assert c.breaker.failures == 0 and c.health() == "ok"  # success resets the count
        up2 = Upstream(["refused", "ok"])
        c2 = LLMClient(_settings(), transport=httpx.MockTransport(up2))
        assert await _collect(c2) == ["안녕", "하세요"] and up2.requests == 2
        # Not retried: a 4xx is not a transient failure.
        up3 = Upstream(["400", "ok"])
        c3 = LLMClient(_settings(), transport=httpx.MockTransport(up3))
        with pytest.raises(LLMError):
            await _collect(c3)
        assert up3.requests == 1

    asyncio.run(run())


def test_llm_no_retry_after_tokens_were_streamed():
    async def run():
        up = Upstream(["midway", "ok"])
        c = LLMClient(_settings(), transport=httpx.MockTransport(up))
        got = []
        with pytest.raises(LLMError):
            async for p in c.stream([{"role": "user", "content": "q"}]):
                got.append(p)
        assert got == ["첫 조각"] and up.requests == 1 and c.retries == 0

    asyncio.run(run())


def test_llm_first_token_timeout_is_not_retried():
    async def run():
        up = Upstream(["slow"])
        c = LLMClient(_settings(llm_first_token_timeout=0.1), transport=httpx.MockTransport(up))
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        with pytest.raises(LLMError, match="first token timeout"):
            await _collect(c)
        assert loop.time() - t0 < 1.0 and up.requests == 1

    asyncio.run(run())


def test_llm_breaker_opens_and_fails_fast_then_recovers():
    async def run():
        up = Upstream(["500"])
        c = LLMClient(_settings(llm_breaker_failures=3, llm_breaker_reset=0.2), transport=httpx.MockTransport(up))
        with pytest.raises(LLMError):
            await _collect(c)          # attempt + retry: 2 failures
        assert up.requests == 2 and c.health() == "degraded"
        with pytest.raises(LLMError):
            await _collect(c)          # 3rd failure opens the breaker; no retry while open
        assert c.breaker.state == "open" and c.health() == "down" and not c.available()
        n = up.requests
        with pytest.raises(LLMUnavailable):
            await _collect(c)
        with pytest.raises(LLMUnavailable):
            await c.complete([{"role": "user", "content": "q"}])
        assert up.requests == n        # nothing sent upstream while open
        await asyncio.sleep(0.25)
        up.script = ["ok"]
        assert c.breaker.state == "half_open"
        assert await _collect(c) == ["안녕", "하세요"]  # the probe succeeds
        assert c.breaker.state == "closed" and c.health() == "ok"
        assert await c.complete([{"role": "user", "content": "q"}]) == "짧은 답"
        await c.aclose()

    asyncio.run(run())


def test_llm_errors_never_contain_the_url_or_key():
    async def run():
        up = Upstream(["refused"])
        c = LLMClient(_settings(llm_retries=0), transport=httpx.MockTransport(up))
        with pytest.raises(LLMError) as e:
            await _collect(c)
        assert "llm.test" not in str(e.value) and "Bearer" not in str(e.value)

    asyncio.run(run())


def test_llm_not_configured():
    c = LLMClient(Settings(llm_base_url="", llm_model=""))
    assert c.health() == "down" and not c.available()


# ---------------------------------------------------------------- diverse pick


def _select_linear(idx, ranked, n, max_per_video=2, same_video_discount=0.7):
    """The v2 O(n * pool) implementation, kept here as the reference."""
    score = dict(ranked)
    pool = [i for i, _ in ranked]
    chosen, per_video = [], {}
    while len(chosen) < n and pool:
        best_pos, best_eff = -1, -1.0
        for pos, i in enumerate(pool):
            taken = per_video.get(idx.video_ids[i])
            eff = score[i] * (same_video_discount ** len(taken)) if taken else score[i]
            if eff > best_eff:
                best_pos, best_eff = pos, eff
        best = pool.pop(best_pos)
        taken = per_video.setdefault(idx.video_ids[best], [])
        if len(taken) >= max_per_video:
            continue
        if any(abs(int(idx.seqs[best]) - int(idx.seqs[j])) <= 1 for j in taken):
            continue
        taken.append(best)
        chosen.append((best, score[best]))
    return chosen


def test_heap_select_matches_linear_scan():
    import numpy as np

    class Idx:
        pass

    from eo_search.index import SearchIndex

    rng = random.Random(7)
    for trial in range(40):
        n_chunks = rng.randint(5, 300)
        idx = Idx()
        idx.video_ids = [f"v{rng.randint(0, max(1, n_chunks // 4))}" for _ in range(n_chunks)]
        idx.seqs = np.array([rng.randint(0, 40) for _ in range(n_chunks)])
        ids = rng.sample(range(n_chunks), k=rng.randint(1, n_chunks))
        # Include ties on purpose.
        ranked = sorted(((i, round(rng.random(), 2)) for i in ids), key=lambda t: -t[1])
        for n in (1, 10, 200):
            assert SearchIndex.select(idx, ranked, n) == _select_linear(idx, ranked, n), (trial, n)
