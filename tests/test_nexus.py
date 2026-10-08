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
