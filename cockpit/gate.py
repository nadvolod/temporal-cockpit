"""Decides when a held Worker poll may be forwarded to Temporal.

auto: forward at once.  slow: one delivery every `slow_interval` seconds.
step: forward only after `release(lane)`.
A paced poll is forwarded with a short deadline so it can't grab a later task.
The server rejects a poll deadline of 2s or less, so the default is 5s
(see docs/spike-findings.md).
"""
import asyncio
import time

KINDS = ("wf", "wf-sticky", "act")
LANES = {"workflow": ("wf", "wf-sticky"), "activity": ("act",)}


class Gate:
    def __init__(self, slow_interval: float = 5.0, release_deadline: float = 5.0,
                 hold_kinds: tuple[str, ...] = KINDS, clock=time.monotonic):
        self.mode = "auto"
        self.slow_interval = slow_interval
        self.release_deadline = release_deadline
        self.hold_kinds = hold_kinds
        self._clock = clock
        self._cond = asyncio.Condition()
        self._tickets = dict.fromkeys(KINDS, 0)
        self._inflight = dict.fromkeys(KINDS, 0)
        self.waiting = dict.fromkeys(KINDS, 0)
        self.last_delivery = float("-inf")

    async def set_mode(self, mode: str) -> None:
        async with self._cond:
            self.mode = mode
            self._tickets = dict.fromkeys(KINDS, 0)
            self._cond.notify_all()

    async def release(self, lane: str) -> None:
        # Only kinds with a poll waiting get a ticket, so no ticket is left over to
        # release a poll that arrives later without a Next.
        async with self._cond:
            for kind in LANES[lane]:
                if self.waiting[kind] > self._tickets[kind]:
                    self._tickets[kind] += 1
            self._cond.notify_all()

    async def delivered(self) -> None:
        async with self._cond:
            self.last_delivery = self._clock()
            self._cond.notify_all()

    def next_slot_in(self) -> float:
        return max(0.0, self.last_delivery + self.slow_interval - self._clock())

    async def admit(self, kind: str) -> float | None:
        if kind not in self.hold_kinds:
            return None
        async with self._cond:
            self.waiting[kind] += 1
            try:
                while True:
                    if self.mode == "auto":
                        return None
                    if self.mode == "step" and self._inflight[kind] == 0 and self._tickets[kind] > 0:
                        self._tickets[kind] -= 1
                        self._inflight[kind] += 1
                        return self.release_deadline
                    # Slow motion spaces deliveries across both lanes, so only one
                    # poll of any kind is in flight at a time.
                    if self.mode == "slow" and sum(self._inflight.values()) == 0:
                        wait = self.next_slot_in()
                        if wait <= 0:
                            self._inflight[kind] += 1
                            return self.release_deadline
                        await self._wait(wait)
                        continue
                    await self._cond.wait()
            finally:
                self.waiting[kind] -= 1
                # A ticket whose poll was cancelled must not release a later poll.
                self._tickets[kind] = min(self._tickets[kind], self.waiting[kind])

    async def finished(self, kind: str, gated: bool) -> None:
        if not gated:
            return
        async with self._cond:
            self._inflight[kind] = max(0, self._inflight[kind] - 1)
            self._cond.notify_all()

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._cond.wait(), seconds)
        except TimeoutError:
            pass
