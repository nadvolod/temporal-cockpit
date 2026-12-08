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

from tempo import knobs, settings
from tempo.industries.demo import DemoSettings
from tempo.industries.ecommerce.models import Order
from tempo.industries.ecommerce.workflows import OrderWorkflow
from tempo.gate import Gate
from tempo import proxy as proxy_module
from tempo.proxy import ACT_CANCELED, POLL_ACT, WF_FAILED, Proxy, _Task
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


from temporalio.api.enums.v1 import TaskQueueKind
from temporalio.api.nexus.v1 import Link, Request, StartOperationRequest
from tempo.gate import lanes_with
from tempo.proxy import POLL_NEXUS, POLL_WF, _caller_id

QUEUES = {("default", "orders"): "", ("shipping", "shipping"): "shipping:"}


def _req(cls, namespace, queue, **queue_kw):
    return cls(namespace=namespace, task_queue=TaskQueue(name=queue, **queue_kw)).SerializeToString()


def test_kind_reads_namespace_and_queue():
    p = Proxy("127.0.0.1:1", QUEUES, Gate(lanes=lanes_with(["shipping"])))
    assert p._kind(POLL_WF, _req(rr.PollWorkflowTaskQueueRequest, "default", "orders")) == "wf"
    assert p._kind(POLL_WF, _req(rr.PollWorkflowTaskQueueRequest, "shipping", "orders")) is None
    assert p._kind(POLL_ACT, _req(rr.PollActivityTaskQueueRequest, "shipping", "shipping")) == "shipping:act"
    assert p._kind(POLL_NEXUS, _req(rr.PollNexusTaskQueueRequest, "shipping", "shipping")) == "shipping:nexus"
    # the orders queue has no Nexus lane, so such a poll goes straight through
    assert p._kind(POLL_NEXUS, _req(rr.PollNexusTaskQueueRequest, "default", "orders")) is None
    sticky = rr.PollWorkflowTaskQueueRequest(namespace="shipping", task_queue=TaskQueue(
        name="sticky-1", kind=TaskQueueKind.TASK_QUEUE_KIND_STICKY, normal_name="shipping")).SerializeToString()
    assert p._kind(POLL_WF, sticky) == "shipping:wf-sticky"


def test_a_plain_queue_name_means_the_default_namespace():
    p = Proxy("127.0.0.1:1", "orders", Gate())
    assert p._kind(POLL_ACT, _req(rr.PollActivityTaskQueueRequest, "default", "orders")) == "act"


def test_caller_id_comes_from_the_operation_link():
    msg = rr.PollNexusTaskQueueResponse(request=Request(start_operation=StartOperationRequest(
        service="ShippingService", operation="ship",
        links=[Link(url="temporal:///namespaces/default/workflows/order-7/run-1/history?eventID=5")])))
    assert _caller_id(msg) == "order-7"


def test_abandoned_nexus_tasks_last_until_handed_out_again():
    p = Proxy("127.0.0.1:1", QUEUES, Gate(lanes=lanes_with(["shipping"])))
    p._remember(b"n1", _Task("order-1", "ShippingService.ship", 0, "shipping:nexus"))
    p._remember(b"a1", _Task("ship-order-1", "create_label", 1, "shipping:activity"))
    assert p.outstanding_nexus() == {"order-1"}
    p.abandon_nexus("shipping")
    assert p.outstanding_nexus() == set()
    assert set(p.abandoned_nexus()) == {"order-1"}
    assert b"a1" in p._tasks  # only Nexus tasks are abandoned
    p._remember(b"n2", _Task("order-1", "ShippingService.ship", 0, "shipping:nexus"))
    assert p.abandoned_nexus() == {}


@pytest_asyncio.fixture
async def nexus_proxied(env, shipping):
    from tempo.registry import load_industry
    team = load_industry("ecommerce").team
    tq = uuid.uuid4().hex
    events, gate = [], Gate(lanes=lanes_with(["shipping"]))
    proxy = Proxy(env.client.service_client.config.target_host,
                  {("default", tq): "", (team.namespace, team.task_queue): "shipping:"}, gate, events.append)
    port = await proxy.start()
    orders = await Client.connect(f"127.0.0.1:{port}")
    ship = await Client.connect(f"127.0.0.1:{port}", namespace=team.namespace)
    yield SimpleNamespace(tq=tq, gate=gate, proxy=proxy, orders=orders, ship=ship, events=events, env=env,
                          team=team)
    await proxy.stop()


async def test_nexus_order_traffic_is_attributed_to_both_teams(nexus_proxied):
    from tempo.industries.ecommerce.nexus import NexusOrderWorkflow
    from tempo.industries.partner_worker import partner_worker
    p = nexus_proxied
    order = Order(id=f"nx-{uuid.uuid4().hex[:8]}", items=["lamp"], total=59)
    async with make_worker(p.orders, p.tq, [NexusOrderWorkflow]), partner_worker(p.ship, p.team):
        handle = await p.env.client.start_workflow(
            NexusOrderWorkflow.run, args=[order, DemoSettings()], id=order.id, task_queue=p.tq)
        assert await handle.result() == "completed"
    nexus = [e for e in p.events if e.phase == "task" and e.lane == "shipping:nexus"]
    assert [(e.workflow_id, e.activity, e.team) for e in nexus] == [(order.id, "ShippingService.ship", "shipping")]
    answered = [e for e in p.events if e.phase == "reported" and e.lane == "shipping:nexus"]
    assert [(e.workflow_id, e.outcome) for e in answered] == [(order.id, "completed")]
    ship_acts = [e.activity for e in p.events if e.phase == "task" and e.lane == "shipping:activity"
                 and e.workflow_id == f"ship-{order.id}"]
    assert ship_acts == ["create_label", "schedule_pickup"]
    assert all(e.team == "main" for e in p.events if e.lane in ("workflow", "activity"))
    assert p.proxy.outstanding_nexus() == set()


async def test_recall_includes_the_shipping_polls(nexus_proxied):
    from tempo.industries.partner_worker import partner_worker
    p = nexus_proxied
    async with partner_worker(p.ship, p.team):
        await wait_until(lambda: {lane for lane, _ in p.proxy._polls.values()}
                         >= {"shipping:workflow", "shipping:activity", "shipping:nexus"}, timeout=10)
        await p.gate.set_mode("step")
        await p.proxy.recall()
        recalled = {e.lane for e in p.events if e.phase == "recalled"}
        assert {"shipping:workflow", "shipping:activity", "shipping:nexus"} <= recalled
        await p.gate.set_mode("auto")


async def test_a_gated_poll_taking_a_task_cancels_only_its_own_teams_sibling():
    class Call:
        def __init__(self):
            self.cancelled = False

        def cancel(self):
            self.cancelled = True
            return True

    proxy = Proxy("unused:1", QUEUES, Gate(lanes=lanes_with(["shipping"])))
    orders, shipping = Call(), Call()
    proxy._gated_wf[orders] = ("workflow", False)
    proxy._gated_wf[shipping] = ("shipping:workflow", True)
    response = rr.PollWorkflowTaskQueueResponse(task_token=b"t1").SerializeToString()
    await proxy._on_poll_response(POLL_WF, "shipping:workflow", False, response, gated=True)
    assert shipping.cancelled and not orders.cancelled


def test_abandoned_nexus_entries_expire_after_the_redelivery_window():
    now = [1000.0]
    p = Proxy("127.0.0.1:1", QUEUES, Gate(lanes=lanes_with(["shipping"])), clock=lambda: now[0])
    p._remember(b"n1", _Task("order-1", "ShippingService.ship", 0, "shipping:nexus"))
    p.abandon_nexus("shipping")
    now[0] = 1005.0
    assert set(p.abandoned_nexus()) == {"order-1"}
    now[0] = 1013.0
    assert p.abandoned_nexus() == {}


def test_a_nexus_task_held_past_the_redelivery_window_is_no_longer_held():
    now = [1000.0]
    p = Proxy("127.0.0.1:1", QUEUES, Gate(lanes=lanes_with(["shipping"])), clock=lambda: now[0])
    p._remember(b"n1", _Task("order-1", "ShippingService.ship", 0, "shipping:nexus"))
    now[0] = 1005.0
    assert p.outstanding_nexus() == {"order-1"}
    now[0] = 1013.0
    assert p.outstanding_nexus() == set()


# The frontend rejects a long poll whose deadline is 2s or less with FAILED_PRECONDITION
# "Context timeout is too short." (docs/spike-findings.md), and the SDK treats that as
# fatal: the Worker shuts down. A held poll must never be forwarded that close to its end.

async def test_poll_released_too_late_is_answered_empty_not_forwarded():
    gate = Gate(release_deadline=3.0)
    await gate.set_mode("step")
    proxy = Proxy("unused:1", "tq", gate)
    timeouts = []

    async def fake_call(method, request, timeout, *rest):
        timeouts.append(timeout)
        return b""

    proxy._call = fake_call
    # The hold took the Worker's poll down to 1.5s: the server would refuse it.
    forwarding = asyncio.create_task(
        proxy.forward(POLL_ACT, poll_act("tq"), FakeContext(60.0, 1.5)))
    await wait_until(lambda: gate.waiting["act"] == 1)
    await gate.release("activity")
    assert await forwarding == b""
    assert timeouts == []
    assert gate._inflight["act"] == 0  # the lane is free for the next Next


async def test_gate_wait_gives_up_while_a_safe_deadline_is_left():
    gate = Gate(release_deadline=3.0)
    await gate.set_mode("step")
    proxy = Proxy("unused:1", "tq", gate)
    limits = []

    async def fake_admit(kind, limit):
        limits.append(limit)
        return False, None

    proxy._admit = fake_admit
    assert await proxy.forward(POLL_ACT, poll_act("tq"), FakeContext(60.0)) == b""
    # gives up with at least release_deadline + margin of the Worker's deadline left
    assert limits and 60.0 - limits[0] >= 3.0 + proxy_module.DEADLINE_MARGIN


async def test_auto_admit_after_a_long_hold_is_not_forwarded_too_short():
    gate = Gate(release_deadline=3.0)
    await gate.set_mode("step")
    proxy = Proxy("unused:1", "tq", gate)
    timeouts = []

    async def fake_call(method, request, timeout, *rest):
        timeouts.append(timeout)
        return b""

    proxy._call = fake_call
    forwarding = asyncio.create_task(
        proxy.forward(POLL_ACT, poll_act("tq"), FakeContext(60.0, 1.5)))
    await wait_until(lambda: gate.waiting["act"] == 1)
    await gate.set_mode("auto")  # the instructor switches back after a long hold
    assert await forwarding == b""
    assert timeouts == []


class _RejectingCall:
    def __init__(self, err):
        self._err = err

    def __await__(self):
        raise self._err
        yield  # pragma: no cover

    def cancel(self):
        return False


class _RejectingChannel:
    def __init__(self, err):
        self.err = err

    def unary_unary(self, method):
        return lambda request, timeout=None, metadata=None: _RejectingCall(self.err)


class AbortingContext(FakeContext):
    aborted = None

    async def abort(self, code, details="", trailing=()):
        self.aborted = (code, details)
        raise RuntimeError("aborted")


def _too_short():
    import grpc
    return grpc.aio.AioRpcError(grpc.StatusCode.FAILED_PRECONDITION, grpc.aio.Metadata(),
                                grpc.aio.Metadata(), "Context timeout is too short.")


@pytest.mark.parametrize("mode", ["step", "auto"])
async def test_too_short_rejection_of_a_poll_is_an_empty_poll_not_a_fatal_error(mode):
    gate = Gate(release_deadline=3.0)
    await gate.set_mode(mode)
    proxy = Proxy("unused:1", "tq", gate)
    proxy._channel = _RejectingChannel(_too_short())
    context = AbortingContext(60.0)
    forwarding = asyncio.create_task(proxy.forward(POLL_ACT, poll_act("tq"), context))
    if mode == "step":
        await wait_until(lambda: gate.waiting["act"] == 1)
        await gate.release("activity")
    assert await forwarding == b""
    assert context.aborted is None
    assert gate._inflight["act"] == 0


async def test_other_failed_preconditions_still_reach_the_worker():
    import grpc
    gate = Gate(release_deadline=3.0)
    await gate.set_mode("step")
    proxy = Proxy("unused:1", "tq", gate)
    proxy._channel = _RejectingChannel(grpc.aio.AioRpcError(
        grpc.StatusCode.FAILED_PRECONDITION, grpc.aio.Metadata(), grpc.aio.Metadata(), "something else"))
    context = AbortingContext(60.0)
    forwarding = asyncio.create_task(proxy.forward(POLL_ACT, poll_act("tq"), context))
    await wait_until(lambda: gate.waiting["act"] == 1)
    await gate.release("activity")
    with pytest.raises(RuntimeError):
        await forwarding
    assert context.aborted == (grpc.StatusCode.FAILED_PRECONDITION, "something else")


async def test_a_late_answer_temporal_rejects_still_counts_as_reported(proxied, monkeypatch):
    """A timed-out attempt answers after Temporal stopped waiting. Temporal refuses the answer, but
    the Worker has let go of the call, so the proxy must report it or the call looks open forever."""
    from tempo.industries.ecommerce.timer import TimerOrderWorkflow
    from tests.helpers import fake_apis
    fake_apis(monkeypatch, delay=2)
    order = Order(id=f"order-{uuid.uuid4().hex[:6]}", items=["lamp"], total=59)
    demo = DemoSettings(timer_seconds=1, timer_mode="timeout", api_timeout=1, max_attempts=1)
    async with make_worker(proxied.client, proxied.tq, workflows=[TimerOrderWorkflow]):
        handle = await proxied.env.client.start_workflow(TimerOrderWorkflow.run, args=[order, demo], id=order.id,
                                                         task_queue=proxied.tq)
        assert await handle.result() == "completed"
        api = lambda e: e.lane == "activity" and e.activity == "quote_shipping"
        await wait_until(lambda: any(api(e) and e.phase == "reported" for e in proxied.events), timeout=10)
    handed = [e for e in proxied.events if api(e) and e.phase == "task"]
    reported = [e for e in proxied.events if api(e) and e.phase == "reported"]
    assert len(handed) == len(reported) == 1 and reported[0].outcome == "rejected"
