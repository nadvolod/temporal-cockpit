"""Runtime settings that Activities read, e.g. `settings.payment_failure_rate`.

The Worker process keeps these in step with Tempo control panel via `follow()`.
"""
import asyncio

import httpx

from tempo import knobs

_values: dict = {**knobs.defaults("runtime"), **knobs.defaults("worker")}


def __getattr__(name: str):
    try:
        return _values[name]
    except KeyError:
        raise AttributeError(name) from None


def update(values: dict) -> None:
    _values.update({k: v for k, v in values.items() if k in _values})


async def load(url: str, tries: int = 20, interval: float = 0.25) -> None:
    """Read the settings once, before the Worker starts: "worker" knobs are only read then."""
    async with httpx.AsyncClient(timeout=2) as http:
        for _ in range(tries):
            try:
                response = await http.get(url)
                response.raise_for_status()
                update(response.json())
                return
            except (httpx.HTTPError, ValueError, AttributeError):
                await asyncio.sleep(interval)  # the app may still be starting: keep the defaults if it never answers


async def follow(url: str, interval: float = 0.25) -> None:
    async with httpx.AsyncClient(timeout=2) as http:
        while True:
            try:
                response = await http.get(url)
                response.raise_for_status()
                update(response.json())
            except (httpx.HTTPError, ValueError, AttributeError):
                pass  # unreachable, bad JSON or not an object: keep the last good values
            await asyncio.sleep(interval)
