"""Runtime settings that Activities read, e.g. `settings.payment_failure_rate`.

The Worker process keeps these in step with the Cockpit control panel via `follow()`.
"""
import asyncio

import httpx

from cockpit import knobs

_values: dict = knobs.defaults("runtime")


def __getattr__(name: str):
    try:
        return _values[name]
    except KeyError:
        raise AttributeError(name) from None


def update(values: dict) -> None:
    _values.update({k: v for k, v in values.items() if k in _values})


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
