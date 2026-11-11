"""What every stand-in service call does: take `settings.activity_duration` seconds.

It heartbeats while it waits, so Temporal notices a killed Worker within the
Activity's heartbeat timeout.
"""
import asyncio

from temporalio import activity

from cockpit import settings


async def work() -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + settings.activity_duration
    while (left := end - loop.time()) > 0:
        activity.heartbeat()
        await asyncio.sleep(min(0.5, left))
