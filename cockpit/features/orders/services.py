"""Stand-ins for inventory, payments, shipping and email. Not shown on screen.

Each call takes `settings.activity_duration` seconds and heartbeats, so Temporal
notices a killed Worker within the Activity's heartbeat timeout.
"""
import asyncio

from temporalio import activity

from cockpit import settings


async def _work() -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + settings.activity_duration
    while (left := end - loop.time()) > 0:
        activity.heartbeat()
        await asyncio.sleep(min(0.5, left))


class _Inventory:
    async def reserve(self, items: list[str]) -> None:
        await _work()

    async def release(self, items: list[str]) -> None:
        await _work()


class _Payments:
    async def charge(self, order_id: str, amount: int) -> str:
        await _work()
        return f"ch_{order_id}"

    async def refund(self, order_id: str) -> None:
        await _work()


class _Shipping:
    async def create_label(self, order) -> str:
        await _work()
        return f"lbl_{order.id}"

    async def schedule_pickup(self, label: str) -> str:
        await _work()
        return f"pickup_{label}"


class _Email:
    async def send(self, to: str, subject: str) -> None:
        await _work()


inventory, payments, shipping, email = _Inventory(), _Payments(), _Shipping(), _Email()
