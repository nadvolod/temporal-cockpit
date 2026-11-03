from pathlib import Path

import pytest

from cockpit import knobs
from cockpit.industries.ecommerce import activities, resumable
from cockpit.industries.ecommerce.industry import BAD_ADDRESS
from cockpit.industries.ecommerce.models import Order
from cockpit.industries.ecommerce.stepper import RESUMABLE_STEPPER
from cockpit.linemap import build
from cockpit.steps import Ev, OrderView, ResumableStepBuilder, new_steps

NAMES = {f.__name__ for f in activities.ALL} | {"ship_to_address"}


@pytest.fixture
def builder():
    wf = build(Path(resumable.__file__), NAMES, set(knobs.KNOBS), "resumable")
    act = build(Path(activities.__file__), NAMES, set(knobs.KNOBS), "activities")
    return ResumableStepBuilder(wf, act, who="ResumableOrderWorkflow", stepper=RESUMABLE_STEPPER)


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
