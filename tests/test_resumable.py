import asyncio
import uuid
from pathlib import Path

import pytest
from temporalio.api.enums.v1 import EventType
from temporalio.worker import Worker

from cockpit import knobs, settings
from cockpit.control import BAD_ADDRESS, FIXED_ADDRESS
from cockpit.features.orders import activities
from cockpit.features.orders.models import DemoSettings, Order
from cockpit.features.resumable import workflows
from cockpit.features.resumable.stepper import RESUMABLE_STEPPER
from cockpit.features.resumable.steps import ResumableStepBuilder
from cockpit.features.resumable.workflows import ResumableOrderWorkflow
from cockpit.linemap import build
from cockpit.steps import Ev, OrderView, new_steps

NAMES = {f.__name__ for f in activities.ALL} | {"ship_to_address"}


@pytest.fixture(autouse=True)
def fast_settings():
    settings.update({"activity_duration": 0.0, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


async def test_parks_after_retries_then_ships_the_correction(env):
    tq = uuid.uuid4().hex
    async with Worker(env.client, task_queue=tq, workflows=[ResumableOrderWorkflow],
                      activities=[*activities.ALL, activities.ship_to_address]):
        order = Order(id=f"order-{uuid.uuid4().hex[:6]}", items=["lamp"], total=59, address=BAD_ADDRESS)
        handle = await env.client.start_workflow(ResumableOrderWorkflow.run,
                                                 args=[order, DemoSettings(max_attempts=1)],
                                                 id=order.id, task_queue=tq)
        for _ in range(100):
            if await handle.query(ResumableOrderWorkflow.get_status) == "awaiting correction":
                break
            await asyncio.sleep(0.1)
        assert await handle.query(ResumableOrderWorkflow.get_status) == "awaiting correction"
        await handle.signal(ResumableOrderWorkflow.retry_with_correction, "  ")  # ignored
        await asyncio.sleep(0.3)
        assert await handle.query(ResumableOrderWorkflow.get_status) == "awaiting correction"
        await handle.signal(ResumableOrderWorkflow.retry_with_correction, FIXED_ADDRESS)
        assert await handle.result() == "completed"
        ships = [e async for e in handle.fetch_history_events()
                 if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED
                 and e.activity_task_scheduled_event_attributes.activity_type.name == "ship_to_address"]
        assert len(ships) == 2  # the same Workflow ran it again, no restart


@pytest.fixture
def builder():
    wf = build(Path(workflows.__file__), NAMES, set(knobs.KNOBS), "resumable/workflows.py")
    act = build(Path(activities.__file__), NAMES, set(knobs.KNOBS), "resumable/activities.py")
    return ResumableStepBuilder(wf, act)


def test_steps_park_then_resume(builder):
    v = OrderView("order-1", 59, "lamp", {"max_attempts": 1}, steps=new_steps(RESUMABLE_STEPPER),
                  workflow="ResumableOrderWorkflow")
    builder.apply(v, Ev("scheduled", "charge_payment"))
    assert v.steps["correct"].status == "pending"  # charge comes before the correction row
    builder.apply(v, Ev("attempt", "ship_to_address", attempt=1))
    assert v.steps["ship"].status == "running"
    builder.apply(v, Ev("attempt_failed", "ship_to_address", attempt=1, message="no ZIP code"))
    step = builder.apply(v, Ev("failed", "ship_to_address", message="Activity task failed"))
    assert v.steps["ship"].status == "failed" and step.excerpts[0].ranges == builder.wf.handlers
    step = builder.apply(v, Ev("waiting"))
    assert v.status == "waiting" and v.awaiting == "correction" and v.steps["correct"].status == "waiting"
    assert step.excerpts[0].highlight == builder.wf.waits
    step = builder.apply(v, Ev("signaled", "retry_with_correction"))
    assert v.status == "running" and v.steps["correct"].status == "done" and v.steps["ship"].status == "pending"
    assert builder.wf.signals["retry_with_correction"] in step.excerpts[0].highlight


def test_good_address_skips_the_correction_row(builder):
    v = OrderView("order-1", 59, "lamp", {}, steps=new_steps(RESUMABLE_STEPPER), workflow="ResumableOrderWorkflow")
    builder.apply(v, Ev("scheduled", "send_confirmation"))
    assert v.steps["correct"].status == "skipped"


async def test_ship_to_address_needs_a_zip():
    order = Order("order-1", ["lamp"], 59)
    with pytest.raises(activities.AddressNotFound):
        await activities.ship_to_address(order, BAD_ADDRESS)
