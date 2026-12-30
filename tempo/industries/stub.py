"""What every stand-in service call does: take `settings.activity_duration` seconds.

It heartbeats while it waits, so Temporal notices a killed Worker within the
Activity's heartbeat timeout.
"""
import asyncio

from temporalio import activity

from tempo import settings


async def work() -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + settings.activity_duration
    while (left := end - loop.time()) > 0:
        activity.heartbeat()
        await asyncio.sleep(min(0.5, left))


async def unit() -> None:
    """One unit of a long Activity's work. It does not heartbeat: the Activity decides whether to."""
    await asyncio.sleep(settings.activity_duration)
