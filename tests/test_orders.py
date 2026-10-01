import asyncio
import uuid

import pytest
from temporalio.api.enums.v1 import EventType
from temporalio.client import WorkflowFailureError

from cockpit import knobs, settings
from cockpit.features.orders.models import DemoSettings, Order
from cockpit.features.orders.workflows import OrderWorkflow
from tests.helpers import make_worker, scheduled_activities


@pytest.fixture(autouse=True)
def fast_settings():
    settings.update({"activity_duration": 0.0, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


async def start(env, tq, total=100, demo=DemoSettings()):
    order = Order(id=f"order-{uuid.uuid4().hex[:6]}", items=["keyboard"], total=total)
    return await env.client.start_workflow(
        OrderWorkflow.run, args=[order, demo], id=order.id, task_queue=tq)


async def test_happy_path(env):
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq):
        handle = await start(env, tq)
        assert await handle.result() == "completed"
        assert await scheduled_activities(handle) == [
            "reserve_inventory", "charge_payment", "ship_order", "send_confirmation"]


async def test_retries_stop_at_max_attempts_then_compensate(env):
    settings.update({"payment_failure_rate": 1.0})
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq):
        handle = await start(env, tq, demo=DemoSettings(max_attempts=2))
        with pytest.raises(WorkflowFailureError):
            await handle.result()
        assert await scheduled_activities(handle) == [
            "reserve_inventory", "charge_payment", "release_inventory"]
        attempts = [e.activity_task_started_event_attributes.attempt
                    async for e in handle.fetch_history_events()
                    if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED]
        assert 2 in attempts


async def test_large_order_waits_for_signal_and_answers_query(env):
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq):
        handle = await start(env, tq, total=689)
        for _ in range(100):
            if await handle.query(OrderWorkflow.get_status) == "awaiting approval":
                break
            await asyncio.sleep(0.1)
        assert await handle.query(OrderWorkflow.get_status) == "awaiting approval"
        await handle.signal(OrderWorkflow.approve)
        assert await handle.result() == "completed"


async def test_saga_unwinds_in_reverse(env):
    settings.update({"ship_fails": True})
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq):
        handle = await start(env, tq)
        with pytest.raises(WorkflowFailureError):
            await handle.result()
        assert await scheduled_activities(handle) == [
            "reserve_inventory", "charge_payment", "ship_order", "refund_payment", "release_inventory"]
