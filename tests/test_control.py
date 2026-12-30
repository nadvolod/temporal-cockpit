import asyncio
import itertools
import json
import os
import shutil
import socket
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from temporalio.testing import WorkflowEnvironment

from tempo import knobs, settings
from tempo.control import Controller, manual, new_phase, next_lane, worker_metrics
from tempo.industries.ecommerce import activities, workflows
from tempo.gate import Gate
from tempo.hub import Hub
from tempo.linemap import build
from tempo.proxy import Traffic
from tempo.steps import OrderView, StepBuilder
from tempo.supervisor import Supervisor
from tempo.tracker import Tracker
from tests.helpers import fake_apis, make_worker, wait_until

NAMES = {f.__name__ for f in activities.ALL}


@pytest.fixture(autouse=True)
def fast_settings():
    settings.update({"activity_duration": 0.0, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


@pytest_asyncio.fixture
async def ctl(env):
    builder = StepBuilder(build(Path(workflows.__file__), NAMES, set(knobs.KNOBS), "workflows.py"),
                          build(Path(activities.__file__), NAMES, set(knobs.KNOBS), "activities.py"))
    hub = Hub()
    tq = uuid.uuid4().hex
    c = Controller(Gate(), Tracker(builder, lambda: c.publish()), hub, task_queue=tq)
    c.client = env.client
    c._seq = itertools.count(uuid.uuid4().int % 10**9)  # earlier tests' orders may still be running
    yield c


async def test_order_survives_worker_absence(ctl, env):
    result = await ctl.action("place_order")
    order_id = result["order_id"]
    await asyncio.sleep(1)
    assert ctl.tracker.orders[order_id].status == "running"
    async with make_worker(env.client, ctl.task_queue):
        await wait_until(lambda: ctl.tracker.orders[order_id].status == "completed", timeout=20)
    view = ctl.tracker.orders[order_id]
    assert all(view.steps[k].status in ("done", "skipped") for k in view.steps)
    assert any("WorkflowExecutionCompleted" in h["text"] for h in view.history)


async def test_snapshot_reaches_subscribers(ctl):
    q = ctl.hub.subscribe()
    ctl.publish()
    snap = json.loads(await asyncio.wait_for(q.get(), 1))
    assert snap["mode"] == "auto" and "orders" in snap and "settings" in snap


async def test_query_without_worker_times_out(ctl):
    placed = await ctl.action("place_order")
    out = await ctl.action("query_status", placed["order_id"])
    assert out["error"] == "No Worker answered the Query"
    assert ctl._manual["cli"] == f"temporal workflow query --workflow-id {placed['order_id']} --name get_status"


async def test_next_lane_reports_workflow_task_waiting(ctl, env):
    placed = await ctl.action("place_order")
    lane, _ = await next_lane(env.client, ctl.task_queue, 0, [placed["order_id"]])
    assert lane == "workflow"


async def test_next_lane_with_nothing_running(env):
    lane, reason = await next_lane(env.client, uuid.uuid4().hex, 0)
    assert lane is None and reason == "Nothing to run. Start a Workflow."


async def test_step_mode_sets_one_second_and_restores(ctl):
    await ctl.set_settings({"activity_duration": 3.0})
    await ctl.set_mode("step")
    assert ctl.settings["activity_duration"] == 1.0
    await ctl.set_mode("auto")
    assert ctl.settings["activity_duration"] == 3.0


async def test_connect_loop_survives_missing_server():
    c = Controller(Gate(), Tracker(None, lambda: None), Hub())
    task = asyncio.create_task(c.connect_loop("127.0.0.1:1", interval=0.1))
    await asyncio.sleep(0.5)
    assert c.temporal_ok is False and not task.done()
    task.cancel()


class FakeProxy:
    def __init__(self, gate: Gate):
        self.gate = gate
        self.calls: list[str] = []

    async def recall(self) -> int:
        self.calls.append(self.gate.mode)
        return 0


async def test_leaving_auto_recalls_forwarded_polls_after_the_gate_switches():
    gate = Gate()
    c = Controller(gate, Tracker(None, lambda: None), Hub())
    c.proxy = FakeProxy(gate)
    await c.set_mode("step")
    assert c.proxy.calls == ["step"]
    await c.set_mode("auto")
    assert c.proxy.calls == ["step"]


@pytest.fixture
def tracker():
    builder = StepBuilder(build(Path(workflows.__file__), NAMES, set(knobs.KNOBS), "workflows.py"),
                          build(Path(activities.__file__), NAMES, set(knobs.KNOBS), "activities.py"))
    t = Tracker(builder, lambda: None)
    t.orders["order-1"] = OrderView("order-1", 129, "keyboard", {"max_attempts": 5})
    return t


def test_activity_task_traffic_starts_an_attempt(tracker):
    tracker.on_traffic(Traffic("task", "activity", workflow_id="order-1", activity="reserve_inventory", attempt=1))
    assert tracker.orders["order-1"].steps["reserve"].status == "running"
    assert tracker.focus.key == "reserve_inventory"


def test_activity_failure_traffic_marks_a_retry(tracker):
    tracker.on_traffic(Traffic("reported", "activity", workflow_id="order-1", activity="charge_payment",
                               attempt=1, outcome="failed", failure="card declined"))
    assert tracker.orders["order-1"].steps["charge"].status == "retry"
    assert tracker.focus.label.startswith("Attempt 1 raised card declined")


def test_workflow_task_failure_traffic_is_not_an_activity_attempt(tracker):
    tracker.on_traffic(Traffic("reported", "workflow", workflow_id="order-1", outcome="failed",
                               failure="nondeterminism"))
    assert tracker.focus is None
    assert all(s.status == "pending" for s in tracker.orders["order-1"].steps.values())
    assert len(tracker.traffic) == 1


def test_empty_workflow_task_completion_means_waiting(tracker):
    tracker.on_traffic(Traffic("reported", "workflow", workflow_id="order-1", outcome="commands", commands=[]))
    assert tracker.orders["order-1"].status == "waiting"
    assert tracker.focus.key == "approve"


def test_workflow_task_answering_an_update_is_not_waiting(tracker):
    tracker.on_traffic(Traffic("reported", "workflow", workflow_id="order-1", outcome="commands",
                               commands=[], messages=2))
    assert tracker.orders["order-1"].status == "running"


async def test_update_without_worker_times_out(ctl):
    placed = await ctl.action("place_order")
    out = await ctl.action("send_update", placed["order_id"])
    assert out["error"] == "No Worker answered the Update"
    assert ctl._manual["cli"].endswith("--name apply_coupon --input '\"SAVE20\"'")
    assert ctl._manual["fields"] == [["Name", "apply_coupon"], ["Data", '"SAVE20"']]
    assert ctl._pending_messages == 0


async def test_next_lane_with_a_pending_query(env):
    assert await next_lane(env.client, uuid.uuid4().hex, 1) == ("workflow", "A Query or Update is waiting for the Worker.")


async def test_killing_the_worker_resets_sticky_queues(env):
    """A killed Worker leaves its sticky queue without a poller. Without a reset, the
    next Workflow task waits there until the sticky timeout and then times out."""
    c = Controller(Gate(), Tracker(StepBuilder(build(Path(workflows.__file__), NAMES, set(knobs.KNOBS), "workflows.py"),
                                               build(Path(activities.__file__), NAMES, set(knobs.KNOBS), "activities.py")),
                                   lambda: None), Hub(), task_queue="tempo")
    c.client = env.client
    c._seq = itertools.count(90_000)  # other tests' orders may still be running under the time-based ids
    sup = Supervisor({"TEMPO_PROXY": env.client.service_client.config.target_host,
                      "TEMPO_SETTINGS_URL": "http://127.0.0.1:1/"}, c.on_worker)
    await sup.start()
    try:
        oid = (await c.action("place_large_order"))["order_id"]
        texts = lambda: [h["text"] for h in c.tracker.orders[oid].history]
        # parked on wait_condition: the Workflow task after reserve completed on this Worker
        await wait_until(lambda: "ActivityTaskCompleted" in texts()
                         and "WorkflowTaskCompleted" in texts()[texts().index("ActivityTaskCompleted"):], timeout=20)
        await sup.kill()
        await asyncio.sleep(1)
        await env.client.get_workflow_handle(oid).signal(workflows.OrderWorkflow.approve)
        await sup.start()
        await wait_until(lambda: any("charge_payment" in t for t in texts()), timeout=6)
        assert not any("WorkflowTaskTimedOut" in t for t in texts())
    finally:
        await sup.kill()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_connect_loop_notices_temporal_going_away_and_coming_back():
    port = _free_port()
    c = Controller(Gate(), Tracker(None, lambda: None), Hub())
    first = await WorkflowEnvironment.start_local(dev_server_existing_path=shutil.which("temporal"), port=port)
    task = asyncio.create_task(c.connect_loop(f"127.0.0.1:{port}", interval=0.1))
    try:
        await wait_until(lambda: c.temporal_ok, timeout=10)
        await first.shutdown()
        await wait_until(lambda: not c.temporal_ok, timeout=10)
        async with await WorkflowEnvironment.start_local(dev_server_existing_path=shutil.which("temporal"), port=port):
            await wait_until(lambda: c.temporal_ok, timeout=20)
    finally:
        task.cancel()


async def test_refresh_next_publishes_only_when_readiness_changes(env):
    """Step mode refreshes Next twice a second; an unchanged answer must not re-render the page."""
    c = Controller(Gate(), Tracker(None, lambda: None), Hub())
    c.client = env.client
    c.mode = "step"
    await c._refresh_next()  # settle on "Nothing to run"
    q = c.hub.subscribe()
    await c._refresh_next()
    await asyncio.sleep(0.05)
    assert q.empty()
    c._pending_messages = 1
    await c._refresh_next()
    assert not q.empty()


async def test_slow_motion_polls_only_a_lane_with_a_task_and_counts_down_to_it(ctl):
    await ctl.set_mode("slow")
    assert ctl.gate.ready == set()
    assert ctl.hub.state["slow_next_at"] is None  # no countdown; the page shows the reason
    assert ctl.hub.state["next"]["reason"] == "Nothing to run. Start a Workflow."
    await ctl.action("place_order")  # no Worker here, so its first Workflow task waits
    await ctl._refresh_next()
    assert ctl.gate.ready == {"workflow"}
    ctl.publish()
    assert ctl.hub.state["slow_next_at"] is not None


class _FakeHandle:
    def __init__(self, raw):
        self.raw = raw

    async def describe(self):
        return type("D", (), {"raw_description": self.raw})()


async def _no_activities(self, query):
    """No Standalone Activities on the task queue."""
    return
    yield


def _described(wf_task_state=None):
    from temporalio.api.enums.v1 import PendingWorkflowTaskState, WorkflowExecutionStatus
    from temporalio.api.workflowservice.v1 import DescribeWorkflowExecutionResponse
    raw = DescribeWorkflowExecutionResponse()
    raw.workflow_execution_info.status = WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_RUNNING
    if wf_task_state is not None:
        raw.pending_workflow_task.state = getattr(PendingWorkflowTaskState, wf_task_state)
    async def list_workflows(self, query):
        yield type("W", (), {"id": "order-1"})()
    client = type("C", (), {"get_workflow_handle": lambda self, _id: _FakeHandle(raw),
                            "list_workflows": list_workflows, "list_activities": _no_activities})()
    return client


async def test_next_lane_says_a_workflow_task_is_running():
    client = _described("PENDING_WORKFLOW_TASK_STATE_STARTED")
    assert await next_lane(client, "orders", 0) == (None, "The Worker is running a Workflow task.")


async def test_next_lane_with_nothing_pending_waits_for_a_signal():
    assert await next_lane(_described(), "orders", 0) == (None, "Waiting for a Signal.")


async def test_running_orders_are_never_dropped(ctl, env):
    """Placing many orders at once must not drop a running one from the page."""
    q = ctl.hub.subscribe()
    ids = [(await ctl.action("place_order"))["order_id"] for _ in range(9)]
    assert all(ctl.tracker.orders[i].status == "running" for i in ids)
    while not q.empty():
        snap = json.loads(q.get_nowait())
    assert [o["id"] for o in snap["orders"]] == list(reversed(ids))  # newest first
    async with make_worker(env.client, ctl.task_queue):
        await wait_until(lambda: all(ctl.tracker.orders[i].status == "completed" for i in ids), timeout=30)


class _StartOnly:
    """A client whose orders start but whose history never arrives."""
    async def start_workflow(self, *args, **kwargs):
        class _Handle:
            async def fetch_history_events(self, **kwargs):
                await asyncio.Event().wait()
                yield  # pragma: no cover
        return _Handle()


async def test_no_order_is_ever_dropped():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.ecommerce.models import Order
    t = Tracker(None, lambda: None)
    for n in range(25):
        t.orders[f"done-{n}"] = OrderView(f"done-{n}", 1, "lamp", {}, status=("completed", "compensated", "failed")[n % 3])
        if n in (3, 10, 20):
            t.orders[f"run-{n}"] = OrderView(f"run-{n}", 1, "lamp", {}, status=("running", "waiting", "compensating")[n % 3])
    followers = {k: asyncio.create_task(asyncio.sleep(60)) for k in t.orders}
    t._tasks.update(followers)
    before = list(t.orders)
    await t.place(_StartOnly(), Order(id="new", items=["lamp"], total=1), DemoSettings(), "tq",
                  ECOMMERCE.workflows["main"], ECOMMERCE.steppers["main"])
    assert list(t.orders) == [*before, "new"]  # all 28 kept; the snapshot lists them newest first
    assert not any(f.cancelled() for f in followers.values())
    c = Controller(Gate(), t, Hub())
    c.publish()
    assert [o["id"] for o in c.hub.state["orders"]] == ["new", *reversed(before)]
    for task in t._tasks.values():
        task.cancel()


async def test_next_lane_sees_orders_the_tracker_does_not_hold(ctl, env):
    """An order running on Tempo's task queue counts even if the page never placed it."""
    from tempo.industries.demo import DemoSettings
    from tempo.industries.ecommerce.models import Order
    order = Order(id=f"order-{uuid.uuid4().hex[:8]}", items=["lamp"], total=59)
    await env.client.start_workflow(workflows.OrderWorkflow.run, args=[order, DemoSettings()],
                                    id=order.id, task_queue=ctl.task_queue)
    assert order.id not in ctl.tracker.orders
    await ctl.set_mode("slow")

    async def ready():
        for _ in range(40):
            await ctl._refresh_next()
            if ctl.gate.ready == {"workflow"}:
                return True
            await asyncio.sleep(0.1)
        return False

    assert await ready(), ctl._next


async def test_slow_motion_finishes_a_burst_of_orders(env):
    """Regression: in Slow motion every placed order must finish, however many are placed at once."""
    from temporalio.client import Client
    from temporalio.api.enums.v1 import WorkflowExecutionStatus
    from tempo.proxy import Proxy
    builder = StepBuilder(build(Path(workflows.__file__), NAMES, set(knobs.KNOBS), "workflows.py"),
                          build(Path(activities.__file__), NAMES, set(knobs.KNOBS), "activities.py"))
    tq = uuid.uuid4().hex
    gate = Gate(slow_interval=0.25)
    c = Controller(gate, Tracker(builder, lambda: c.publish()), Hub(), task_queue=tq)
    c.client = env.client
    c._seq = itertools.count(uuid.uuid4().int % 10**9)  # earlier tests' orders may still be running
    await c.set_mode("slow")  # before the Worker polls, so its polls are held
    proxy = Proxy(env.client.service_client.config.target_host, tq, gate, c.on_traffic)
    port = await proxy.start()
    c.proxy = proxy
    loop = asyncio.create_task(c.connect_loop(env.client.service_client.config.target_host, interval=0.2))
    try:
        async with make_worker(await Client.connect(f"127.0.0.1:{port}"), tq):
            ids = [(await c.action("place_order"))["order_id"] for _ in range(12)]
            statuses = {}

            async def all_done() -> bool:
                for i in ids:
                    d = await env.client.get_workflow_handle(i).describe()
                    statuses[i] = d.raw_description.workflow_execution_info.status
                return all(s == WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_COMPLETED
                           for s in statuses.values())

            deadline = asyncio.get_running_loop().time() + 120
            while not await all_done():
                assert asyncio.get_running_loop().time() < deadline, (statuses, c._next)
                await asyncio.sleep(0.5)
            await wait_until(lambda: all(c.tracker.orders[i].status == "completed" for i in ids), timeout=10)
    finally:
        loop.cancel()
        await proxy.stop()


from tempo.control import TeamCheck


def _fake_client(raws: dict):
    """A client whose list_workflows returns `raws`' ids and whose describe returns the raw."""
    async def list_workflows(self, query):
        for i in raws:
            yield type("W", (), {"id": i})()
    return type("C", (), {"get_workflow_handle": lambda self, i: _FakeHandle(raws[i]),
                          "list_workflows": list_workflows, "list_activities": _no_activities})()


def _running(**pending):
    from datetime import datetime, timezone
    from temporalio.api.enums.v1 import (PendingActivityState, PendingNexusOperationState,
                                         PendingWorkflowTaskState, WorkflowExecutionStatus)
    from temporalio.api.workflowservice.v1 import DescribeWorkflowExecutionResponse
    raw = DescribeWorkflowExecutionResponse()
    raw.workflow_execution_info.status = WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_RUNNING
    at = pending.get("at", datetime(2026, 1, 1, tzinfo=timezone.utc))
    if "wf" in pending:
        raw.pending_workflow_task.state = getattr(PendingWorkflowTaskState, f"PENDING_WORKFLOW_TASK_STATE_{pending['wf']}")
        raw.pending_workflow_task.scheduled_time.FromDatetime(at)
    if "act" in pending:
        pa = raw.pending_activities.add()
        pa.state = getattr(PendingActivityState, f"PENDING_ACTIVITY_STATE_{pending['act']}")
        pa.scheduled_time.FromDatetime(at)
    if "nexus" in pending:
        po = raw.pending_nexus_operations.add()
        po.endpoint = "tempo-shipping"
        po.state = getattr(PendingNexusOperationState, f"PENDING_NEXUS_OPERATION_STATE_{pending['nexus']}")
        po.scheduled_time.FromDatetime(at)
    return raw


def _team(raws=None, running=True):
    return TeamCheck("shipping:", "shipping", _fake_client(raws or {}), "shipping", "tempo-shipping", running)


async def test_scheduled_nexus_operation_is_a_shipping_nexus_candidate():
    orders = _fake_client({"order-1": _running(nexus="SCHEDULED")})
    assert await next_lane(orders, "orders", 0, teams=[_team()]) == ("shipping:nexus", "")


async def test_a_held_nexus_task_says_the_handler_is_running():
    orders = _fake_client({"order-1": _running(nexus="SCHEDULED")})
    assert await next_lane(orders, "orders", 0, teams=[_team()], held={"order-1"}) \
        == (None, "The shipping team's handler is running.")


async def test_abandoned_nexus_task_explains_the_request_timeout():
    orders = _fake_client({"order-1": _running(nexus="SCHEDULED")})
    lane, reason = await next_lane(orders, "orders", 0, teams=[_team()], abandoned={"order-1"})
    assert lane is None
    assert reason == ("The shipping Worker stopped while holding the Nexus task. "
                      "Temporal hands it out again after its request timeout (about 10s).")


async def test_shipment_tasks_use_the_shipping_lanes_oldest_first():
    from datetime import datetime, timezone
    early, late = datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 1, 2, tzinfo=timezone.utc)
    orders = _fake_client({"order-1": _running(wf="SCHEDULED", nexus="STARTED", at=late)})
    team = _team({"ship-order-1": _running(wf="SCHEDULED", at=early)})
    assert await next_lane(orders, "orders", 0, teams=[team]) == ("shipping:workflow", "")
    team = _team({"ship-order-1": _running(act="SCHEDULED", at=early)})
    assert await next_lane(orders, "orders", 0, teams=[team]) == ("shipping:activity", "")


async def test_team_down_hides_its_lanes_and_says_so():
    orders = _fake_client({"order-1": _running(nexus="SCHEDULED")})
    assert await next_lane(orders, "orders", 0, teams=[_team(running=False)]) \
        == (None, "Waiting for the shipping team's Worker.")
    orders = _fake_client({"order-1": _running(nexus="STARTED")})
    team = _team({"ship-order-1": _running(wf="SCHEDULED")}, running=False)
    assert await next_lane(orders, "orders", 0, teams=[team]) == (None, "Waiting for the shipping team's Worker.")


async def test_shipping_task_running_and_operation_states():
    orders = _fake_client({"order-1": _running(nexus="STARTED")})
    team = _team({"ship-order-1": _running(wf="STARTED")})
    assert await next_lane(orders, "orders", 0, teams=[team]) == (None, "The shipping team's Worker is running a task.")
    assert await next_lane(orders, "orders", 0, teams=[_team()]) == (None, "Waiting for the shipping team.")
    orders = _fake_client({"order-1": _running(nexus="BACKING_OFF")})
    assert await next_lane(orders, "orders", 0, teams=[_team()]) == (None, "Nexus is retrying the call.")


async def test_an_order_waiting_on_nexus_is_not_waiting_for_a_signal():
    orders = _fake_client({"order-1": _running(nexus="STARTED")})
    _, reason = await next_lane(orders, "orders", 0, teams=[_team()])
    assert reason != "Waiting for a Signal."


from tempo.gate import lanes_with
from tempo.industries.partner_worker import partner_worker
from tempo.proxy import Proxy
from tempo.registry import load_industry

ECOMMERCE = load_industry("ecommerce")
TEAM = ECOMMERCE.team
NexusOrderWorkflow = ECOMMERCE.workflows["nexus"]


async def test_killing_the_shipping_worker_abandons_its_nexus_tasks(env):
    class FakeProxy:
        def __init__(self):
            self.abandoned = []

        def abandon_nexus(self, team):
            self.abandoned.append(team)

    c = Controller(Gate(), Tracker(None, lambda: None), Hub(), industries=[ECOMMERCE])
    c.proxy = FakeProxy()
    c.on_team_worker("shipping", True)
    c.on_team_worker("shipping", False)
    assert c.proxy.abandoned == ["shipping"]
    assert c.hub.state["workers"] == {"main": False, "shipping": False, "sellers": False, "cloud": False}


async def test_place_nexus_order_starts_the_nexus_workflow(ctl, env, shipping):
    placed = await ctl.action("place_nexus_order")
    view = ctl.tracker.orders[placed["order_id"]]
    assert view.workflow == "NexusOrderWorkflow"
    assert list(view.steps) == ["reserve", "charge", "ship", "notify"]
    desc = await env.client.get_workflow_handle(view.id).describe()
    assert desc.workflow_type == "NexusOrderWorkflow"
    await env.client.get_workflow_handle(view.id).terminate("test done")


async def test_step_walks_a_nexus_order_across_the_boundary(env, shipping):
    """One Next per hop: into the shipping Namespace and back (spec §4.1)."""
    from temporalio.client import Client, WorkflowExecutionStatus
    tq = uuid.uuid4().hex
    gate = Gate(lanes=lanes_with(["shipping"]))
    c = Controller(gate, Tracker(None, lambda: c.publish()), Hub(), task_queue=tq, industries=[ECOMMERCE])
    c.client = env.client
    c._seq = itertools.count(uuid.uuid4().int % 10**9)
    await c._setup_team(TEAM)
    c.team_running["shipping"] = True
    proxy = Proxy(env.client.service_client.config.target_host,
                  {("default", tq): "", (TEAM.namespace, TEAM.task_queue): "shipping:"}, gate, c.on_traffic)
    port = await proxy.start()
    c.proxy = proxy
    await c.set_mode("step")  # before the Workers poll, so every poll is held
    try:
        orders = await Client.connect(f"127.0.0.1:{port}")
        ship = await Client.connect(f"127.0.0.1:{port}", namespace=TEAM.namespace)
        async with make_worker(orders, tq, [NexusOrderWorkflow]), partner_worker(ship, TEAM):
            order_id = (await c.action("place_nexus_order"))["order_id"]
            released, deadline = [], asyncio.get_running_loop().time() + 120

            async def running() -> bool:  # the tracker has no step builder here, so ask Temporal
                d = await env.client.get_workflow_handle(order_id).describe()
                return d.status == WorkflowExecutionStatus.RUNNING

            while await running():
                assert asyncio.get_running_loop().time() < deadline, (released, c._next)
                out = await c.next()
                if out["released"]:
                    released.append(out["released"])
                    await wait_until(lambda: not any(gate._inflight.values()), timeout=10)
                await asyncio.sleep(0.3)
    finally:
        await proxy.stop()
    assert released[:6] == ["workflow", "activity", "workflow", "activity", "workflow", "shipping:nexus"]
    assert sorted(released[6:8]) == ["shipping:workflow", "workflow"]  # spike: either order
    assert released[8:] == ["shipping:activity", "shipping:workflow", "shipping:activity", "shipping:workflow",
                            "workflow", "activity", "workflow"]


async def test_a_stopped_team_worker_beats_the_handler_running_flag():
    orders = _fake_client({"order-1": _running(nexus="STARTED")})
    team = _team({"ship-order-1": _running(wf="STARTED")}, running=False)
    assert await next_lane(orders, "orders", 0, teams=[team]) == (None, "Waiting for the shipping team's Worker.")


async def test_team_checks_pass_the_remote_ids_the_tracker_knows():
    from tempo.steps import RemoteView
    c = Controller(Gate(), Tracker(None, lambda: None), Hub(), industries=[ECOMMERCE])
    c.team_clients["shipping"] = object()
    ns = TEAM.namespace
    for oid, status, remote_ns in [("o1", "running", ns), ("o2", "completed", ns), ("o3", "running", "other")]:
        c.tracker.orders[oid] = OrderView(id=oid, total=1, items="x", settings={}, status=status,
                                          remote=RemoteView(f"ship-{oid}", remote_ns))
    c.tracker.orders["o4"] = OrderView(id="o4", total=1, items="x", settings={})
    assert [t.also for t in c._team_checks()] == [["ship-o1"]]


async def test_bulk_orders_start_untracked_and_count_to_done(ctl, env, monkeypatch):
    monkeypatch.setattr("tempo.control.BULK", 20)
    placed = await ctl.action("place_bulk_orders")
    assert placed["total"] == 20 and not ctl.tracker.orders  # one progress bar, not 20 cards
    assert (await ctl.action("place_bulk_orders"))["error"] == "Still starting the last 1,000 orders."
    async with make_worker(env.client, ctl.task_queue):
        async def done():
            await ctl._count_bulk()
            return ctl.bulk["completed"] == 20
        for _ in range(60):
            if await done():
                break
            await asyncio.sleep(0.5)
    assert ctl.bulk == {"prefix": placed["bulk"], "total": 20, "started": 20, "running": 0, "completed": 20, "failed": 0}
    assert ctl.hub.state["bulk"]["completed"] == 20


async def test_bulk_orders_need_auto(ctl):
    await ctl.set_mode("step")
    assert (await ctl.action("place_bulk_orders"))["error"] == "Switch to Auto to place 1,000 orders."
    assert ctl.bulk is None


def test_manual_quotes_each_input_as_json():
    plain = manual("signal", "order-1", "approve")
    assert plain["cli"] == "temporal workflow signal --workflow-id order-1 --name approve"
    assert plain["where"] == "More Actions › Send a Signal" and plain["fields"] == [["Signal name", "approve"]]
    fix = manual("signal", "order-1", "retry_with_correction", "1 Main St 97403")
    assert fix["cli"] == ("temporal workflow signal --workflow-id order-1 --name retry_with_correction "
                          "--input '\"1 Main St 97403\"'")
    assert fix["fields"][1] == ["Data", '"1 Main St 97403"']


class _FakeSupervisor:
    def __init__(self):
        self.running = False

    async def start(self):
        self.running = True

    async def kill(self):
        self.running = False


async def test_switching_industry_empties_the_board_and_swaps_the_partner_worker():
    from dataclasses import replace
    other = replace(ECOMMERCE, id="other", team=replace(TEAM, id="other-team"))
    c = Controller(Gate(), Tracker(None, lambda: None), Hub(), industries=[ECOMMERCE, other])
    c.client = object()
    c.team_clients = {"shipping": object(), "other-team": object()}
    c.team_supervisors = {"shipping": _FakeSupervisor(), "other-team": _FakeSupervisor()}
    await c._start_partner()
    assert c.industry == "ecommerce" and c.team_supervisors["shipping"].running
    c.tracker.orders["order-1"] = OrderView("order-1", 1, "lamp", {})
    c._query_out = "order-1.get_status() → \"reserving\""
    await c.set_industry("other")
    assert c.hub.state["industry"] == "other" and c.hub.state["orders"] == [] and c.hub.state["query"] is None
    assert not c.team_supervisors["shipping"].running and c.team_supervisors["other-team"].running
    with pytest.raises(ValueError):
        await c.set_industry("mining")


async def test_place_uses_the_shown_industrys_workflow_and_noun(ctl):
    placed = await ctl.action("place_resumable_order")
    view = ctl.tracker.orders[placed["order_id"]]
    assert placed["order_id"].startswith(f"{ctl.ind.noun}-")
    assert view.workflow == ctl.ind.workflows["resumable"].__name__
    assert list(view.steps) == [k for k, _, _ in ctl.ind.steppers["resumable"]]
    await ctl.client.get_workflow_handle(view.id).terminate("test done")


async def test_bulk_timer_orders_sleep_on_their_timer_then_finish(ctl, env, monkeypatch):
    from tempo.industries.ecommerce.timer import TimerOrderWorkflow
    fake_apis(monkeypatch)
    monkeypatch.setattr("tempo.control.BULK", 10)
    await ctl.set_settings({"timer_seconds": 1})
    placed = await ctl.action("place_bulk_orders", role="timer")
    async with make_worker(env.client, ctl.task_queue, workflows=[TimerOrderWorkflow]):
        for _ in range(60):
            await ctl._count_bulk()
            if ctl.bulk["completed"] == 10:
                break
            await asyncio.sleep(0.5)
    assert ctl.bulk["completed"] == 10
    handle = env.client.get_workflow_handle(f"{placed['bulk']}0001")
    assert (await handle.describe()).workflow_type == "TimerOrderWorkflow"


async def test_bulk_refuses_a_workflow_it_cannot_start(ctl):
    assert "can't start the nexus Workflow" in (await ctl.action("place_bulk_orders", role="nexus"))["error"]


async def test_worker_usage_is_sampled_from_the_worker_process(ctl):
    class Sup:
        pid = os.getpid()
    ctl.supervisor = Sup()
    ctl.sample_usage()
    ctl.sample_usage()
    assert ctl.usage["rss_mb"] > 0 and ctl.usage["cpu"] >= 0
    Sup.pid = None
    ctl.sample_usage()
    assert ctl.usage is None


async def test_a_started_worker_records_the_cache_size_it_reads(ctl):
    ctl.settings["workflow_cache_size"] = 200
    ctl.on_worker(True)
    assert ctl.worker_cache == 200
    ctl.on_worker(False)
    assert ctl.worker_cache is None and ctl.usage is None


async def test_usage_is_split_into_api_calls_and_timers(ctl):
    class Sup:
        pid = os.getpid()
    ctl.supervisor = Sup()
    ctl._api_names = {"quote_shipping"}
    ctl.mode = "auto"
    ctl.bulk = {"prefix": "b-", "total": 2, "started": 2, "running": 2, "completed": 0, "failed": 0}
    ctl.phases = {k: new_phase() for k in ("activities", "timers")}

    def traffic(**kw):
        ctl.on_traffic(Traffic(lane="activity", workflow_id="b-1", **kw))

    traffic(phase="task", activity="quote_shipping")
    ctl.sample_usage()
    traffic(phase="reported", activity="quote_shipping", outcome="completed")
    ctl.sample_usage()  # the Worker was just handed a task: the Workflows are still starting their Timers
    ctl._last_task -= 5
    ctl.sample_usage()
    ctl.sample_usage()
    traffic(phase="task", activity="ship_order")  # a Timer fired: no longer "during Timers"
    ctl.sample_usage()

    p = ctl._phases_json()
    assert p["activities"]["seconds"] == 1 and p["timers"]["seconds"] == 2
    assert p["timers"]["rss_mb"] > 0


def test_worker_metrics_reads_slots_and_the_cache():
    text = """# HELP temporal_sticky_cache_size x
temporal_sticky_cache_size{namespace="default",task_queue="tempo"} 1000
temporal_worker_task_slots_available{task_queue="tempo",worker_type="ActivityWorker"} 0
temporal_worker_task_slots_available{task_queue="tempo",worker_type="WorkflowWorker"} 100
temporal_worker_task_slots_used{task_queue="tempo",worker_type="ActivityWorker"} 1000
"""
    assert worker_metrics(text) == {"activities": 1000, "slots_free": 0, "slots": 1000, "cached": 1000}


async def test_each_phase_keeps_the_most_activities_fewest_free_slots_and_most_cached(ctl):
    class Sup:
        pid = os.getpid()
    ctl.supervisor = Sup()
    ctl._api_names = {"quote_shipping"}
    ctl.bulk = {"prefix": "b-", "total": 1, "started": 1, "running": 1, "completed": 0, "failed": 0}
    ctl.phases = {k: new_phase() for k in ("activities", "timers")}
    ctl.on_traffic(Traffic("task", lane="activity", workflow_id="b-1", activity="quote_shipping"))
    for used in (400, 1000, 700):
        ctl.sample_usage({"activities": used, "slots_free": 1000 - used, "slots": 1000, "cached": used})
    p = ctl._phases_json()["activities"]
    assert (p["activities"], p["slots_free"], p["slots"], p["cached"]) == (1000, 0, 1000, 1000)


async def test_find_asks_visibility_for_runs_by_their_search_attributes(ctl, env):
    from tempo.industries.ecommerce.search import SearchableOrderWorkflow
    from tempo.industries.search_attributes import ensure
    await ensure(env.client, list(ctl.industries.values()))
    placed = await ctl.action("place_search_order")
    async with make_worker(env.client, ctl.task_queue, workflows=[SearchableOrderWorkflow]):
        await wait_until(lambda: ctl.tracker.orders[placed["order_id"]].status == "completed", timeout=20)
    view = ctl.tracker.orders[placed["order_id"]]
    assert any("UpsertWorkflowSearchAttributes" in h["text"] and "OrderStatus=completed" in h["text"]
               for h in view.history)
    query = f'WorkflowId = "{view.id}" AND OrderStatus = "completed" AND OrderTotal = {view.total}'
    for _ in range(50):
        found = await ctl.action("find_runs", query=query)
        if found["count"] == 1:
            break
        await asyncio.sleep(0.1)
    assert found == {"query": query, "count": 1, "ids": [view.id]}
    assert ctl._query_out == f"1 order match {query}: {view.id}"
    assert ctl._manual["cli"] == f"temporal workflow list --query '{query}'"
    assert (await ctl.action("find_runs"))["query"] == ctl.ind.finds[0]  # no query: the Industry's first example
    assert "can't run that query" in (await ctl.action("find_runs", query="OrderTotal >"))["error"]


async def test_a_standalone_activity_is_followed_to_its_result(env):
    from tempo.catalog import build_catalog
    from tempo.registry import discover, load_industry
    from tempo.steps import builders_for, dispatcher, standalone_key
    industry = load_industry("ecommerce")
    builder = dispatcher(builders_for(industry, build_catalog(discover(), industry).maps))
    c = Controller(Gate(), Tracker(builder, lambda: None), Hub(), task_queue=uuid.uuid4().hex)
    c.client, c._seq = env.client, itertools.count(uuid.uuid4().int % 10**9)
    seen = []
    c.tracker.on_change = lambda: seen.append(c.tracker.focus and c.tracker.focus.label)
    placed = await c.action("place_standalone")
    view = c.tracker.orders[placed["order_id"]]
    assert view.kind == "activity" and view.workflow == standalone_key("ecommerce") and view.run_id
    assert seen[0].startswith("The client starts charge_payment as a Standalone Activity")
    async with make_worker(env.client, c.task_queue):
        await wait_until(lambda: view.status == "completed", timeout=20)
    assert view.steps["charge"].status == "done"
    assert c.tracker.focus.label.startswith("charge_payment returned. Temporal records the result")

    settings.update({"payment_failure_rate": 1.0})
    await c.set_settings({"max_attempts": 2})
    placed = await c.action("place_standalone")
    view = c.tracker.orders[placed["order_id"]]
    async with make_worker(env.client, c.task_queue):
        await wait_until(lambda: view.status == "failed", timeout=20)
    assert view.steps["charge"].status == "failed" and "gateway timeout" in view.steps["charge"].note


async def test_step_mode_sees_a_standalone_activity_waiting_for_the_worker(ctl, env):
    from tempo.control import next_lane
    placed = await ctl.action("place_standalone")  # no Worker on this queue yet: the Activity waits for one
    lane, reason = await next_lane(env.client, ctl.task_queue, 0, [placed["order_id"]])
    assert lane == "activity", reason
    await env.client.get_activity_handle(placed["order_id"]).terminate()


async def test_an_outside_teams_nexus_call_is_a_shipping_nexus_candidate():
    """The Outside team's run calls the shipping Endpoint from its own Namespace: Step offers that hop too."""
    orders = _fake_client({})
    sellers = TeamCheck("sellers:", "marketplace sellers", _fake_client({"sellers-1": _running(nexus="SCHEDULED")}),
                        "sellers", "")
    assert await next_lane(orders, "orders", 0, teams=[_team(), sellers]) == ("shipping:nexus", "")
    assert await next_lane(orders, "orders", 0, teams=[_team(), sellers], held={"sellers-1"}) \
        == (None, "The shipping team's handler is running.")


async def test_cancel_order_cancels_the_newest_running_heartbeat_run(ctl, env):
    settings.update({"activity_duration": 0.5})
    placed = await ctl.action("place_heartbeat_order")
    view = ctl.tracker.orders[placed["order_id"]]
    assert view.workflow == ctl.ind.workflows["heartbeat"].__name__ and view.settings["heartbeats"] is True
    async with make_worker(env.client, ctl.task_queue, workflows=[ctl.ind.workflows["heartbeat"]]):
        handle = env.client.get_workflow_handle(view.id)
        await wait_until(lambda: any("pack_order" in h["text"] for h in view.history), timeout=20)
        assert (await ctl.action("cancel_order"))["order_id"] == view.id
        await wait_until(lambda: view.status == "cancelled", timeout=20)
    assert ctl.hub.state["manual"]["cli"] == f"temporal workflow cancel --workflow-id {view.id}"
    assert (await handle.describe()).status.name == "CANCELED"


async def test_cancel_order_with_nothing_running_says_so(ctl):
    assert "running" in (await ctl.action("cancel_order"))["error"]
