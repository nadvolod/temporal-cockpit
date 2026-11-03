import asyncio
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from temporalio.api.failure.v1 import Failure
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import request_response_pb2 as rr
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import WorkflowAlreadyStartedError

from cockpit import knobs, settings
from cockpit.features.orders.models import DemoSettings, Order
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.gate import Gate
from cockpit import proxy as proxy_module
from cockpit.proxy import ACT_CANCELED, POLL_ACT, WF_FAILED, Proxy, _Task
from tests.helpers import make_worker, wait_until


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


async def test_upstream_error_details_pass_through(proxied):
    first = await proxied.client.start_workflow(
        OrderWorkflow.run, args=[Order(id="dup", items=["lamp"], total=1), DemoSettings()],
        id=f"dup-{proxied.tq}", task_queue=proxied.tq)
    with pytest.raises(WorkflowAlreadyStartedError):
        await proxied.client.start_workflow(
            OrderWorkflow.run, args=[Order(id="dup", items=["lamp"], total=1), DemoSettings()],
            id=f"dup-{proxied.tq}", task_queue=proxied.tq)
    await first.terminate()


class FakeContext:
    def __init__(self, *remaining):
        self._remaining = list(remaining)

    def invocation_metadata(self):
        return ()

    def time_remaining(self):
        return self._remaining.pop(0) if len(self._remaining) > 1 else self._remaining[0]


def poll_act(tq):
    return rr.PollActivityTaskQueueRequest(task_queue=TaskQueue(name=tq)).SerializeToString()


async def test_released_poll_uses_deadline_left_after_hold():
    gate = Gate(release_deadline=10.0)
    await gate.set_mode("step")
    proxy = Proxy("unused:1", "tq", gate)
    timeouts = []

    async def fake_call(method, request, timeout, *rest):
        timeouts.append(timeout)
        return b""

    proxy._call = fake_call
    forwarding = asyncio.create_task(
        proxy.forward(POLL_ACT, poll_act("tq"), FakeContext(60.0, 3.0)))
    await wait_until(lambda: gate.waiting["act"] == 1)
    await gate.release("activity")
    await forwarding
    assert timeouts == [3.0]


async def test_admit_that_wins_the_timeout_race_is_finished():
    class LateGate:
        finished_calls = []

        async def admit(self, kind):
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                return 2.0  # admitted just as the poll's deadline ran out

        async def finished(self, kind, gated):
            self.finished_calls.append((kind, gated))

    gate = LateGate()
    proxy = Proxy("unused:1", "tq", gate)
    assert await proxy.forward(POLL_ACT, poll_act("tq"), FakeContext(1.05)) == b""
    await wait_until(lambda: gate.finished_calls == [("act", True)])


async def test_failed_and_canceled_responses_are_reported():
    events = []
    proxy = Proxy("unused:1", "tq", Gate(), events.append)
    proxy._tasks[b"wf"] = _Task("order-1", None, 1)
    proxy._tasks[b"act"] = _Task("order-1", "ship_order", 2)
    proxy._on_respond(WF_FAILED, rr.RespondWorkflowTaskFailedRequest(
        task_token=b"wf", failure=Failure(message="boom", stack_trace="workflows.py")).SerializeToString())
    proxy._on_respond(ACT_CANCELED, rr.RespondActivityTaskCanceledRequest(
        task_token=b"act").SerializeToString())
    assert [(e.lane, e.outcome, e.failure, e.stack_trace) for e in events] == [
        ("workflow", "failed", "boom", "workflows.py"), ("activity", "canceled", None, None)]
    assert proxy._tasks == {}


async def test_task_memory_evicts_oldest_first(monkeypatch):
    monkeypatch.setattr(proxy_module, "_MAX_TASKS", 2)
    proxy = Proxy("unused:1", "tq", Gate())
    for token in (b"a", b"b", b"c"):
        proxy._remember(token, _Task("w", None, 1))
    assert list(proxy._tasks) == [b"b", b"c"]


async def test_stop_without_start_is_harmless():
    await Proxy("unused:1", "tq", Gate()).stop()


def lanes_in_flight(proxy):
    return {lane for lane, _ in proxy._polls.values()}


async def test_recall_stops_auto_polls_from_taking_tasks(proxied):
    async with make_worker(proxied.client, proxied.tq):
        # In auto mode the Worker's polls go straight upstream and wait there.
        await wait_until(lambda: lanes_in_flight(proxied.proxy) == {"workflow", "activity"})
        await proxied.gate.set_mode("step")
        recalled = await proxied.proxy.recall()
        assert recalled >= 1
        assert len([e for e in proxied.events if e.phase == "recalled"]) == recalled

        order_id, handle = await run_order(proxied)
        await asyncio.sleep(3)
        assert [e for e in proxied.events if e.phase == "task"] == []

        await wait_until(lambda: proxied.gate.waiting["wf"] > 0)
        await proxied.gate.release("workflow")
        await wait_until(lambda: any(e.phase == "task" for e in proxied.events))
        await asyncio.sleep(1)
        tasks = [e for e in proxied.events if e.phase == "task"]
        assert [(t.lane, t.workflow_id) for t in tasks] == [("workflow", order_id)]

        await proxied.gate.set_mode("auto")
        assert await handle.result() == "completed"


async def test_recall_with_nothing_in_flight_returns_zero():
    assert await Proxy("unused:1", "tq", Gate()).recall() == 0


async def test_recall_leaves_a_poll_whose_response_has_arrived():
    class AnsweredCall:
        def cancel(self):
            return False  # grpc: the response is already here and must reach the Worker

    events = []
    proxy = Proxy("unused:1", "tq", Gate(), events.append)
    call = AnsweredCall()
    proxy._polls[call] = ("activity", False)
    assert await proxy.recall() == 0
    assert proxy._recalled == set()
    assert events == []


async def test_auto_admit_overtaken_by_a_mode_switch_is_held_again():
    class SwitchingGate(Gate):
        async def admit(self, kind):
            if self.mode == "auto":
                # The switch to step lands after the admit, before forward() resumes.
                self.mode = "step"
                return None
            return await super().admit(kind)

    gate = SwitchingGate(release_deadline=3.0)
    proxy = Proxy("unused:1", "tq", gate)
    timeouts = []

    async def fake_call(method, request, timeout, *rest):
        timeouts.append(timeout)
        return b""

    proxy._call = fake_call
    forwarding = asyncio.create_task(proxy.forward(POLL_ACT, poll_act("tq"), FakeContext(60.0)))
    await wait_until(lambda: gate.waiting["act"] == 1)
    assert timeouts == []  # nothing went upstream ungated
    await gate.release("activity")
    await forwarding
    assert timeouts == [3.0]
