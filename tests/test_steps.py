from pathlib import Path

import pytest

from cockpit import knobs
from cockpit.features.orders import activities, workflows
from cockpit.linemap import build
from cockpit.steps import Ev, OrderView, StepBuilder

NAMES = {f.__name__ for f in activities.ALL}


@pytest.fixture
def builder():
    wf = build(Path(workflows.__file__), NAMES, set(knobs.KNOBS), "workflows.py")
    act = build(Path(activities.__file__), NAMES, set(knobs.KNOBS), "activities.py")
    return StepBuilder(wf, act)


@pytest.fixture
def view():
    return OrderView(id="order-1", total=59, items="lamp", settings={"max_attempts": 3})


def test_scheduled_points_at_the_call_site(builder, view):
    step = builder.apply(view, Ev("scheduled", "reserve_inventory"))
    assert step.active == "workflow"
    assert step.excerpts[0].highlight == builder.wf.calls["reserve_inventory"]
    assert step.excerpts[1].file == "activities.py" and not step.excerpts[1].active


def test_attempt_marks_running_and_highlights_body(builder, view):
    step = builder.apply(view, Ev("attempt", "charge_payment", attempt=2))
    assert view.steps["charge"].status == "running" and view.steps["charge"].attempt == 2
    assert step.active == "activity"
    assert step.excerpts[1].highlight == [builder.act.functions["charge_payment"]]
    assert "attempt 2" in step.label


def test_failed_attempt_highlights_the_raising_line(builder, view):
    line = next(n for n, t in enumerate(builder.act.source.splitlines(), 1) if "raise PaymentGatewayError" in t)
    trace = f'  File "/x/cockpit/features/orders/activities.py", line {line}, in charge_payment\n'
    step = builder.apply(view, Ev("attempt_failed", "charge_payment", attempt=1, message="gateway timeout", stack_trace=trace))
    assert view.steps["charge"].status == "retry"
    assert step.excerpts[1].highlight == [(line, line)]
    assert "retry" in step.label.lower()


def test_last_attempt_says_no_retries_left(builder, view):
    step = builder.apply(view, Ev("attempt_failed", "charge_payment", attempt=3, message="gateway timeout"))
    assert "no retries left" in step.label.lower()


def test_scheduling_charge_skips_unrequested_approval(builder, view):
    builder.apply(view, Ev("scheduled", "charge_payment"))
    assert view.steps["approve"].status == "skipped"


def test_waiting_then_signal(builder, view):
    step = builder.apply(view, Ev("waiting"))
    assert view.status == "waiting" and view.steps["approve"].status == "waiting"
    assert step.excerpts[0].highlight == builder.wf.waits
    step = builder.apply(view, Ev("signaled", "approve"))
    assert view.status == "running" and view.steps["approve"].status == "done"
    assert builder.wf.signals["approve"] in step.excerpts[0].ranges


def test_accepted_update_shows_validator_and_handler(builder, view):
    step = builder.apply(view, Ev("updated", "apply_coupon"))
    assert step.key == "update"
    assert step.excerpts[0].ranges == [builder.wf.validators["apply_coupon"], builder.wf.updates["apply_coupon"]]
    assert step.excerpts[0].highlight == [builder.wf.updates["apply_coupon"]]


def test_completed_reserve_points_at_registering_the_undo(builder, view):
    step = builder.apply(view, Ev("completed", "reserve_inventory"))
    assert view.steps["reserve"].status == "done"
    assert step.excerpts[0].highlight == builder.wf.refs["release_inventory"][:1]


def test_saga_flow(builder, view):
    builder.apply(view, Ev("completed", "reserve_inventory"))
    builder.apply(view, Ev("completed", "charge_payment"))
    step = builder.apply(view, Ev("failed", "ship_order", message="address rejected"))
    assert view.status == "compensating" and view.steps["ship"].status == "failed"
    assert step.key == "compensation"
    builder.apply(view, Ev("scheduled", "refund_payment"))
    assert view.steps["charge"].status == "compensating"
    builder.apply(view, Ev("completed", "refund_payment"))
    assert view.steps["charge"].status == "compensated"
    builder.apply(view, Ev("wf_failed"))
    assert view.status == "compensated"


def test_seq_increases(builder, view):
    a = builder.apply(view, Ev("started"))
    b = builder.apply(view, Ev("scheduled", "reserve_inventory"))
    assert b.seq > a.seq


from cockpit.catalog import build_catalog
from cockpit.features.nexus.steps import NexusStepBuilder
from cockpit.registry import discover
from cockpit.steps import RemoteView, new_steps
from cockpit.features.nexus.stepper import NEXUS_STEPPER, SHIPMENT_STEPPER


@pytest.fixture
def nexus():
    maps = build_catalog(discover()).maps
    base = StepBuilder(maps["workflows.py"], maps["activities.py"])
    nb = NexusStepBuilder(maps["nexus/workflows.py"], maps["activities.py"], maps["nexus/shipping.py"])
    base.variants["NexusOrderWorkflow"] = nb
    view = OrderView(id="order-9", total=59, items="lamp", settings={"max_attempts": 3},
                     steps=new_steps(NEXUS_STEPPER), workflow="NexusOrderWorkflow")
    return base, nb, view


def test_existing_orders_still_use_the_base_builder(builder, view):
    step = builder.apply(view, Ev("scheduled", "reserve_inventory"))
    assert step.excerpts[0].who == "OrderWorkflow"


def test_nexus_scheduled_highlights_execute_operation(nexus):
    base, nb, view = nexus
    step = base.apply(view, Ev("nexus_scheduled", "ship"))
    assert view.steps["ship"].status == "running"
    assert step.excerpts[0].file == "nexus/workflows.py"
    assert step.excerpts[0].highlight == nb.wf.operations["ship"]
    assert step.team == ""


def test_nexus_task_highlights_the_handler_on_the_shipping_side(nexus):
    base, nb, view = nexus
    step = base.apply(view, Ev("nexus_task", "ShippingService.ship"))
    shipping = step.excerpts[-1]
    assert shipping.file == "nexus/shipping.py" and shipping.active
    assert shipping.highlight == [nb.shipping.functions["ship"]]
    assert shipping.who.endswith("shipping Namespace")
    assert step.team == "shipping"


def test_scheduling_reserve_does_not_need_an_approval_step(nexus):
    base, _, view = nexus
    base.apply(view, Ev("scheduled", "charge_payment"))  # base builder; must not KeyError on "approve"
    assert "approve" not in view.steps


def test_nexus_order_never_shows_awaiting_approval(nexus):
    base, _, view = nexus
    base.apply(view, Ev("nexus_started"))
    assert base.apply(view, Ev("waiting")) is None
    assert view.status == "running"


def test_shipment_activity_steps_fill_the_sub_stepper(nexus):
    base, nb, view = nexus
    view.remote = RemoteView("ship-order-9", "shipping", "ShipmentWorkflow", steps=new_steps(SHIPMENT_STEPPER))
    base.apply(view, Ev("remote_started"))
    assert view.remote.step == "ship"
    step = base.apply(view, Ev("remote_scheduled", "create_label"))
    assert step.excerpts[0].highlight == nb.shipping.calls["create_label"] and step.team == "shipping"
    step = base.apply(view, Ev("remote_attempt", "create_label", attempt=1))
    assert view.remote.steps["label"].status == "running"
    assert step.excerpts[-1].highlight == [nb.shipping.functions["create_label"]]
    base.apply(view, Ev("remote_completed", "create_label"))
    assert view.remote.steps["label"].status == "done"
    step = base.apply(view, Ev("nexus_completed"))
    assert view.steps["ship"].status == "done"
    assert step.excerpts[0].highlight == nb.wf.operations["ship"]


def test_started_label_names_the_orders_own_workflow(nexus, builder, view):
    base, nb, nview = nexus
    assert "NexusOrderWorkflow.run" in base.apply(nview, Ev("started")).label
    assert builder.apply(view, Ev("started")).label == "Workflow started: OrderWorkflow.run receives the order"
