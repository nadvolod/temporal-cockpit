"""Ends the Worker process when the Cockpit app that started it is gone.

An app that dies uncleanly can't kill its Worker child. Left running, that Worker
would attach to the next run's proxy, so it exits once its parent changes.
"""
import asyncio
import os


def exit_with_parent(interval: float = 1.0) -> asyncio.Task:
    parent = os.getppid()

    async def watch() -> None:
        while os.getppid() == parent:
            await asyncio.sleep(interval)
        os._exit(0)  # no graceful shutdown: there is no app left to report to

    return asyncio.create_task(watch())
