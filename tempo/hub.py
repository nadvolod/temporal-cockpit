"""Holds the snapshot the browser renders and fans the latest one out to SSE clients."""
import asyncio
import json


class Hub:
    def __init__(self):
        self.state: dict = {}
        self._subs: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    def snapshot(self) -> str:
        return json.dumps(self.state, default=str)

    def publish(self, **parts) -> None:
        self.state.update(parts)
        data = self.snapshot()
        for q in self._subs:
            if q.full():
                q.get_nowait()
            q.put_nowait(data)
