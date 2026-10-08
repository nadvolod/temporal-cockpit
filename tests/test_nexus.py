import uuid

from temporalio.api.operatorservice.v1 import ListNexusEndpointsRequest
from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest

from cockpit import knobs, settings
from cockpit.features.nexus.setup import ENDPOINT, NAMESPACE, TASK_QUEUE, ensure
from cockpit.features.nexus.worker import shipping_worker
from cockpit.features.nexus.workflows import NexusOrderWorkflow
from cockpit.features.orders.models import DemoSettings, Order
from tests.helpers import make_worker, scheduled_activities

import pytest


@pytest.fixture(autouse=True)
def fast_settings():
    settings.update({"activity_duration": 0.0, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


async def test_ensure_creates_the_namespace_and_endpoint_once(env):
    await ensure(env.client)
    await ensure(env.client)
    await env.client.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=NAMESPACE))
    found = await env.client.operator_service.list_nexus_endpoints(ListNexusEndpointsRequest(name=ENDPOINT))
    assert [(e.spec.target.worker.namespace, e.spec.target.worker.task_queue) for e in found.endpoints] \
        == [(NAMESPACE, TASK_QUEUE)]


async def test_ensure_skips_an_existing_endpoint(env, monkeypatch):
    await ensure(env.client)
    calls = []

    async def create(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(env.client.operator_service, "create_nexus_endpoint", create)
    await ensure(env.client)
    assert calls == []  # a duplicate create logs an ERROR on the server


async def test_nexus_order_ships_through_the_shipping_namespace(env, shipping):
    orders_tq = uuid.uuid4().hex
    order = Order(id=f"nx-{uuid.uuid4().hex[:8]}", items=["lamp"], total=59)
    async with make_worker(env.client, orders_tq, [NexusOrderWorkflow]), shipping_worker(shipping):
        handle = await env.client.start_workflow(
            NexusOrderWorkflow.run, args=[order, DemoSettings()], id=order.id, task_queue=orders_tq)
        assert await handle.result() == "completed"
    shipment = shipping.get_workflow_handle(f"ship-{order.id}")
    assert await shipment.result() == f"pickup_lbl_{order.id}"
    assert await scheduled_activities(shipment) == ["create_label", "schedule_pickup"]
    assert await scheduled_activities(handle) == ["reserve_inventory", "charge_payment", "send_confirmation"]


async def test_tracker_follows_the_shipment_in_the_shipping_namespace(env, shipping):
    from cockpit.catalog import build_catalog
    from cockpit.features.nexus.feature import FEATURE
    from cockpit.features.nexus.steps import build as nexus_builder
    from cockpit.registry import discover
    from cockpit.steps import StepBuilder
    from cockpit.tracker import Tracker
    from tests.helpers import wait_until

    cat = build_catalog(discover())
    builder = StepBuilder(cat.maps["workflows.py"], cat.maps["activities.py"])
    builder.variants["NexusOrderWorkflow"] = nexus_builder(cat.maps)
    statuses = []
    tracker = Tracker(builder, lambda: statuses.extend(v.status for v in tracker.orders.values()), cat.steppers)
    tracker.clients[NAMESPACE] = shipping
    orders_tq = uuid.uuid4().hex
    order = Order(id=f"nx-{uuid.uuid4().hex[:8]}", items=["lamp"], total=59)
    async with make_worker(env.client, orders_tq, [NexusOrderWorkflow]), shipping_worker(shipping):
        view = await tracker.place(env.client, order, DemoSettings(), orders_tq, NexusOrderWorkflow, FEATURE.stepper)
        await wait_until(lambda: view.status == "completed" and view.remote and view.remote.status == "completed",
                         timeout=30)
    assert view.remote.id == f"ship-{order.id}" and view.remote.namespace == NAMESPACE
    assert view.remote.workflow == "ShipmentWorkflow" and view.remote.step == "ship"
    assert {k: s.status for k, s in view.remote.steps.items()} == {"label": "done", "pickup": "done"}
    assert view.steps["ship"].status == "done"
    texts = [h["text"] for h in view.history]
    assert any(t.startswith("NexusOperationScheduled  shipping/ShippingService.ship") for t in texts)
    assert any(t == f"NexusOperationStarted  shipping/ship-{order.id}" for t in texts)
    assert any("ActivityTaskScheduled  create_label" in h["text"] for h in view.remote.history)
    assert "waiting" not in statuses
