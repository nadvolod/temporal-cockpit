import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from temporalio.client import Client, WorkflowFailureError

from cockpit import knobs, settings
from cockpit.features.orders.models import DemoSettings, Order
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.gate import Gate
from cockpit.proxy import Proxy
from tests.helpers import make_worker


@pytest.fixture(autouse=True)
def fast_settings():
    settings.update({"activity_duration": 0.0, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


@pytest_asyncio.fixture
async def proxied(env):
    tq = uuid.uuid4().hex
    events, gate = [], Gate()
    proxy = Proxy(env.client.service_client.config.target_host, tq, gate, events.append)
    port = await proxy.start()
    client = await Client.connect(f"127.0.0.1:{port}")
    yield SimpleNamespace(tq=tq, gate=gate, proxy=proxy, client=client, events=events, env=env)
    await proxy.stop()


async def run_order(p, demo=DemoSettings()):
    order = Order(id=f"order-{uuid.uuid4().hex[:6]}", items=["lamp"], total=59)
    handle = await p.env.client.start_workflow(
        OrderWorkflow.run, args=[order, demo], id=order.id, task_queue=p.tq)
    return order.id, handle


async def test_worker_through_proxy_completes_order(proxied):
    async with make_worker(proxied.client, proxied.tq):
        order_id, handle = await run_order(proxied)
        assert await handle.result() == "completed"
    tasks = [e for e in proxied.events if e.phase == "task" and e.lane == "activity"]
    assert [t.activity for t in tasks] == ["reserve_inventory", "charge_payment", "ship_order", "send_confirmation"]
    assert all(t.workflow_id == order_id and t.attempt == 1 for t in tasks)
    reported = [e for e in proxied.events if e.phase == "reported" and e.outcome == "commands"]
    assert any("COMMAND_TYPE_SCHEDULE_ACTIVITY_TASK" in e.commands for e in reported)


async def test_retry_attempts_and_failures_are_visible(proxied):
    settings.update({"payment_failure_rate": 1.0})
    async with make_worker(proxied.client, proxied.tq):
        _, handle = await run_order(proxied, DemoSettings(max_attempts=3))
        with pytest.raises(WorkflowFailureError):
            await handle.result()
    charge = [e for e in proxied.events if e.phase == "task" and e.activity == "charge_payment"]
    assert [t.attempt for t in charge] == [1, 2, 3]
    failed = [e for e in proxied.events if e.outcome == "failed" and e.activity == "charge_payment"]
    assert len(failed) == 3
    assert failed[0].failure == "gateway timeout"
    assert "activities.py" in failed[0].stack_trace
    assert failed[0].non_retryable is False
