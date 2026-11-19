import asyncio
import time
from datetime import timedelta

from temporalio.api.enums.v1 import EventType
from temporalio.worker import Worker

import httpx

from tempo.registry import load_industry, load_industries


def fake_apis(monkeypatch, delay: float = 0.0) -> list[str]:
    """Point every Industry's API-calling Activity at an in-process API; returns the paths called."""
    called = []

    async def answer(request: httpx.Request) -> httpx.Response:
        called.append(request.url.path)
        await asyncio.sleep(delay)
        return httpx.Response(200, json={"id": request.url.params.get("id"), "result": "ok"})

    for industry in load_industries():
        module = __import__(industry.modules["api"], fromlist=["http"])
        monkeypatch.setattr(module, "http", httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    return called


def make_worker(client, task_queue: str, workflows=None, industry=None) -> Worker:
    """A Worker for one Industry's Workflows and Activities; Ecommerce's main Workflow by default."""
    industry = industry or load_industry("ecommerce")
    return Worker(
        client,
        task_queue=task_queue,
        workflows=workflows or [industry.workflows["main"]],
        activities=industry.activities,
        disable_eager_activity_execution=True,
        sticky_queue_schedule_to_start_timeout=timedelta(minutes=30),
    )


async def scheduled_activities(handle) -> list[str]:
    return [
        e.activity_task_scheduled_event_attributes.activity_type.name
        async for e in handle.fetch_history_events()
        if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED
    ]


async def wait_until(predicate, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise TimeoutError("condition not met")
        await asyncio.sleep(0.05)
