import uuid

import pytest
from temporalio.api.operatorservice.v1 import ListNexusEndpointsRequest
from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest

from cockpit import knobs, settings
from cockpit.industries.demo import DemoSettings
from cockpit.industries.ecommerce.models import Order
from cockpit.industries.partner import ensure
from cockpit.industries.partner_worker import partner_worker
from cockpit.registry import load_industry
from tests.helpers import make_worker

ECOMMERCE = load_industry("ecommerce")
TEAM = ECOMMERCE.team


@pytest.fixture(autouse=True)
def fast_settings():
    settings.update({"activity_duration": 0.0, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


async def test_ensure_creates_the_namespace_and_endpoint_once(env, industry):
    team = industry.team
    await ensure(env.client, team)
    await ensure(env.client, team)
    await env.client.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=team.namespace))
    found = await env.client.operator_service.list_nexus_endpoints(ListNexusEndpointsRequest(name=team.endpoint))
    assert [(e.spec.target.worker.namespace, e.spec.target.worker.task_queue) for e in found.endpoints] \
        == [(team.namespace, team.task_queue)]


async def test_ensure_skips_an_existing_endpoint(env, monkeypatch):
    await ensure(env.client, TEAM)
    calls = []

    async def create(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(env.client.operator_service, "create_nexus_endpoint", create)
    await ensure(env.client, TEAM)
    assert calls == []  # a duplicate create logs an ERROR on the server


async def test_tracker_follows_the_shipment_in_the_shipping_namespace(env, shipping):
    from cockpit.catalog import build_catalog
    from cockpit.registry import discover
    from cockpit.steps import builders_for
    from cockpit.tracker import Tracker
    from tests.helpers import wait_until

    cat = build_catalog(discover(), ECOMMERCE)
    builders = builders_for(ECOMMERCE, cat.maps)
    builder = builders["OrderWorkflow"]
    builder.variants = builders
    statuses = []
    tracker = Tracker(builder, lambda: statuses.extend(v.status for v in tracker.orders.values()), cat.steppers)
    tracker.clients[TEAM.namespace] = shipping
    orders_tq = uuid.uuid4().hex
    order = Order(id=f"nx-{uuid.uuid4().hex[:8]}", items=["lamp"], total=59)
    nexus = ECOMMERCE.workflows["nexus"]
    async with make_worker(env.client, orders_tq, [nexus]), partner_worker(shipping, TEAM):
        view = await tracker.place(env.client, order, DemoSettings(), orders_tq, nexus, ECOMMERCE.steppers["nexus"])
        await wait_until(lambda: view.status == "completed" and view.remote and view.remote.status == "completed",
                         timeout=30)
    assert view.remote.id == f"ship-{order.id}" and view.remote.namespace == TEAM.namespace
    assert view.remote.workflow == "ShipmentWorkflow" and view.remote.step == "ship"
    assert {k: s.status for k, s in view.remote.steps.items()} == {"label": "done", "pickup": "done"}
    assert view.steps["ship"].status == "done"
    texts = [h["text"] for h in view.history]
    assert any(t.startswith("NexusOperationScheduled  shipping/ShippingService.ship") for t in texts)
    assert any(t == f"NexusOperationStarted  shipping/ship-{order.id}" for t in texts)
    assert any("ActivityTaskScheduled  create_label" in h["text"] for h in view.remote.history)
    assert "waiting" not in statuses
