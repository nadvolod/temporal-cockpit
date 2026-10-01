import asyncio
import itertools
import json
import shutil
import socket
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from temporalio.testing import WorkflowEnvironment

from cockpit import knobs, settings
from cockpit.control import Controller, next_lane
from cockpit.features.orders import activities, workflows
from cockpit.gate import Gate
from cockpit.hub import Hub
from cockpit.linemap import build
from cockpit.proxy import Traffic
from cockpit.steps import OrderView, StepBuilder
from cockpit.supervisor import Supervisor
from cockpit.tracker import Tracker
from tests.helpers import make_worker, wait_until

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


async def test_next_lane_reports_workflow_task_waiting(ctl, env):
    placed = await ctl.action("place_order")
    lane, _ = await next_lane(env.client, [placed["order_id"]], 0)
    assert lane == "workflow"


async def test_next_lane_with_nothing_running(env):
    lane, reason = await next_lane(env.client, [], 0)
    assert lane is None and reason == "Nothing to run. Place an order."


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


async def test_next_lane_with_a_pending_query(env):
    assert await next_lane(env.client, [], 1) == ("workflow", "A Query is waiting for the Worker.")


async def test_killing_the_worker_resets_sticky_queues(env):
    """A killed Worker leaves its sticky queue without a poller. Without a reset, the
    next Workflow task waits there until the sticky timeout and then times out."""
    c = Controller(Gate(), Tracker(StepBuilder(build(Path(workflows.__file__), NAMES, set(knobs.KNOBS), "workflows.py"),
                                               build(Path(activities.__file__), NAMES, set(knobs.KNOBS), "activities.py")),
                                   lambda: None), Hub(), task_queue="orders")
    c.client = env.client
    c._seq = itertools.count(90_000)  # other tests' orders may still be running under the time-based ids
    sup = Supervisor({"COCKPIT_PROXY": env.client.service_client.config.target_host,
                      "COCKPIT_SETTINGS_URL": "http://127.0.0.1:1/"}, c.on_worker)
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
    c._pending_queries = 1
    await c._refresh_next()
    assert not q.empty()


async def test_slow_motion_polls_only_a_lane_with_a_task_and_counts_down_to_it(ctl):
    await ctl.set_mode("slow")
    assert ctl.gate.ready == set()
    assert ctl.hub.state["slow_next_at"] is None  # no countdown; the page shows the reason
    assert ctl.hub.state["next"]["reason"] == "Nothing to run. Place an order."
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


def _described(wf_task_state=None):
    from temporalio.api.enums.v1 import PendingWorkflowTaskState, WorkflowExecutionStatus
    from temporalio.api.workflowservice.v1 import DescribeWorkflowExecutionResponse
    raw = DescribeWorkflowExecutionResponse()
    raw.workflow_execution_info.status = WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_RUNNING
    if wf_task_state is not None:
        raw.pending_workflow_task.state = getattr(PendingWorkflowTaskState, wf_task_state)
    client = type("C", (), {"get_workflow_handle": lambda self, _id: _FakeHandle(raw)})()
    return client


async def test_next_lane_says_a_workflow_task_is_running():
    client = _described("PENDING_WORKFLOW_TASK_STATE_STARTED")
    assert await next_lane(client, ["order-1"], 0) == (None, "The Worker is running a Workflow task.")


async def test_next_lane_with_nothing_pending_waits_for_a_signal():
    assert await next_lane(_described(), ["order-1"], 0) == (None, "Waiting for a Signal.")
