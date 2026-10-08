"""Decides when a held Worker poll may be forwarded to Temporal.

auto: forward at once.  step: forward only after `release(lane)`.
slow: forward on a lane the controller says has a task waiting (`set_ready`), no
sooner than `slow_interval` seconds after the previous delivery on either lane.
A paced poll is forwarded with a short deadline so it can't grab a later task.
The server rejects a poll deadline of 2s or less, so the default is 3s
(see docs/spike-findings.md).
"""
import asyncio
import time
from typing import Iterable

KINDS = ("wf", "wf-sticky", "act")
LANES = {"workflow": ("wf", "wf-sticky"), "activity": ("act",)}
LANE_OF = {kind: lane for lane, kinds in LANES.items() for kind in kinds}


def lanes_with(teams: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """Today's lanes plus, for each team, its Workflow, Activity and Nexus lanes."""
    lanes = dict(LANES)
    for t in teams:
        lanes[f"{t}:workflow"] = (f"{t}:wf", f"{t}:wf-sticky")
        lanes[f"{t}:activity"] = (f"{t}:act",)
        lanes[f"{t}:nexus"] = (f"{t}:nexus",)
    return lanes


class Gate:
    def __init__(self, slow_interval: float = 5.0, release_deadline: float = 3.0,
                 hold_kinds: tuple[str, ...] | None = None, clock=time.monotonic,
                 lanes: dict[str, tuple[str, ...]] = LANES):
        self.lanes = {lane: tuple(kinds) for lane, kinds in lanes.items()}
        self.lane_of = {kind: lane for lane, kinds in self.lanes.items() for kind in kinds}
        self.kinds = tuple(self.lane_of)
        self.mode = "auto"
        self.slow_interval = slow_interval
        self.release_deadline = release_deadline
        self.hold_kinds = self.kinds if hold_kinds is None else hold_kinds
        self._clock = clock
        self._cond = asyncio.Condition()
        self._tickets = dict.fromkeys(self.kinds, 0)
        self._inflight = dict.fromkeys(self.kinds, 0)
        self.waiting = dict.fromkeys(self.kinds, 0)
        self.last_delivery = float("-inf")
        self.ready: set[str] = set()  # slow motion: lanes with a task waiting

    async def set_mode(self, mode: str) -> None:
        async with self._cond:
            self.mode = mode
            self._tickets = dict.fromkeys(self.kinds, 0)
            self.ready = set()
            self._cond.notify_all()

    async def set_ready(self, lanes: set[str]) -> None:
        async with self._cond:
            self.ready = set(lanes)
            self._cond.notify_all()

    async def release(self, lane: str) -> None:
        # Only kinds with a poll waiting get a ticket, so no ticket is left over to
        # release a poll that arrives later without a Next.
        async with self._cond:
            for kind in self.lanes[lane]:
                if self.waiting[kind] > self._tickets[kind]:
                    self._tickets[kind] += 1
            self._cond.notify_all()

    async def delivered(self) -> None:
        async with self._cond:
            self.last_delivery = self._clock()
            self.ready = set()  # the waiting task was just delivered; wait for fresh news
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
                    # Slow motion spaces deliveries across both lanes. Only a lane with a
                    # task waiting is polled, or the slot goes to a poll that gets nothing.
                    # A Workflow task may sit on the normal or the sticky queue, so that
                    # lane sends one poll of each; the proxy cancels the one left over.
                    if self.mode == "slow" and self._slow_may_admit(kind):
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

    def _slow_may_admit(self, kind: str) -> bool:
        lane = self.lane_of[kind]
        return (lane in self.ready and self._inflight[kind] == 0
                and not any(self._inflight[k] for k in self.kinds if self.lane_of[k] != lane))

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
