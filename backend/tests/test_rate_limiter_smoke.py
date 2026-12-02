import asyncio
from uuid import uuid4

from app.execution.rate_limiter import SlidingWindowLimiter


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


async def test_31st_limited_and_retry_after():
    clock = FakeClock()
    lim = SlidingWindowLimiter(clock=clock)
    sid = uuid4()
    for i in range(30):
        assert (await lim.admit(sid)).admitted
        clock.t += 0.5
    a = await lim.admit(sid)  # first admitted at 1000, now 1015
    assert not a.admitted and a.retry_after_s == 45


async def test_limited_does_not_extend_and_window_rolls():
    clock = FakeClock()
    lim = SlidingWindowLimiter(clock=clock)
    sid = uuid4()
    for _ in range(30):
        await lim.admit(sid)
    for _ in range(10):
        clock.t += 5
        assert not (await lim.admit(sid)).admitted
    clock.t = 1060.0  # exactly 60s after: half-open window drops t=1000
    assert (await lim.admit(sid)).admitted


async def test_sessions_independent_and_sweep():
    clock = FakeClock()
    lim = SlidingWindowLimiter(clock=clock)
    a, b = uuid4(), uuid4()
    for _ in range(30):
        await lim.admit(a)
    assert (await lim.admit(b)).admitted
    clock.t += 61
    assert lim.sweep() == 2


async def test_concurrent_never_exceeds_limit():
    lim = SlidingWindowLimiter(clock=FakeClock())
    sid = uuid4()
    res = await asyncio.gather(*(lim.admit(sid) for _ in range(100)))
    assert sum(r.admitted for r in res) == 30
