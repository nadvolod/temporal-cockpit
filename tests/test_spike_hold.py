import asyncio
import time
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from temporalio import activity, workflow
from temporalio.api.enums.v1 import EventType
from temporalio.client import Client
from temporalio.worker import Worker

# The Workflow below is defined in this module, so the sandbox re-imports it;
# these test-only modules (httpx, grpc) must not be imported inside the sandbox.
with workflow.unsafe.imports_passed_through():
    from cockpit.control import next_lane
    from cockpit.gate import Gate
    from cockpit.proxy import Proxy, Traffic
    from tests.helpers import wait_until


@activity.defn
async def quick() -> str:
    return "ok"


@workflow.defn
class TwoSteps:
    @workflow.run
    async def run(self) -> str:
        await workflow.execute_activity(quick, start_to_close_timeout=timedelta(seconds=2))
        return await workflow.execute_activity(quick, start_to_close_timeout=timedelta(seconds=2))


@pytest.fixture
def mode():
    return "auto"


@pytest_asyncio.fixture
async def rig(env, mode):
    tq = uuid.uuid4().hex
    events, gate = [], Gate()
    # Set the mode before the Worker polls: a poll forwarded in auto mode is already
    # waiting at the server and is not held by a later switch to step or slow.
    await gate.set_mode(mode)
    proxy = Proxy(env.client.service_client.config.target_host, tq, gate, events.append)
    port = await proxy.start()
    client = await Client.connect(f"127.0.0.1:{port}")
    worker = Worker(client, task_queue=tq, workflows=[TwoSteps], activities=[quick],
                    disable_eager_activity_execution=True,
                    sticky_queue_schedule_to_start_timeout=timedelta(minutes=30))
    ids: list[str] = []

    async def feed_readiness():  # what the controller's loop does in Slow motion
        while True:
            lane, _ = await next_lane(env.client, tq, 0, ids)
            await gate.set_ready({lane} if lane else set())
            await asyncio.sleep(0.1)

    feeder = asyncio.create_task(feed_readiness()) if mode == "slow" else None
    async with worker:
        if mode == "step":
            # release() only grants a Next to a poll already held, so wait for them.
            await wait_until(lambda: gate.waiting["wf"] > 0 and gate.waiting["act"] > 0)
        yield SimpleNamespace(tq=tq, gate=gate, events=events, env=env, ids=ids)
    if feeder:
        feeder.cancel()
    await proxy.stop()


def tasks(rig, lane):
    return [e for e in rig.events if e.phase == "task" and e.lane == lane]


async def step_until_done(rig, handle, timeout=30.0):
    """Press Next on whichever lane has a held poll until the Workflow finishes."""
    deadline = time.monotonic() + timeout
    result = asyncio.create_task(handle.result())
    while not result.done():
        assert time.monotonic() < deadline, "workflow did not finish"
        for lane in ("workflow", "activity"):
            await rig.gate.release(lane)
            await asyncio.sleep(0.3)
    return result.result()


@pytest.mark.parametrize("mode", ["step"])
async def test_held_longer_than_start_to_close_causes_no_timeout(rig):
    await rig.gate.set_mode("step")
    handle = await rig.env.client.start_workflow(TwoSteps.run, id=uuid.uuid4().hex, task_queue=rig.tq)
    await rig.gate.release("workflow")
    await wait_until(lambda: len(tasks(rig, "workflow")) >= 1)
    await wait_until(lambda: rig.gate.waiting["act"] > 0)
    await asyncio.sleep(4)  # twice the Activity's start_to_close_timeout
    assert await step_until_done(rig, handle) == "ok"
    types = [e.event_type async for e in handle.fetch_history_events()]
    assert EventType.EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT not in types
    assert all(t.attempt == 1 for t in tasks(rig, "activity"))


@pytest.mark.parametrize("mode", ["step"])
async def test_one_release_delivers_exactly_one_activity(rig):
    await rig.gate.set_mode("step")
    handles = [await rig.env.client.start_workflow(TwoSteps.run, id=uuid.uuid4().hex, task_queue=rig.tq)
               for _ in range(2)]
    for _ in range(2):
        await rig.gate.release("workflow")
        await asyncio.sleep(0.5)
    await wait_until(lambda: rig.gate.waiting["act"] > 0)
    before = len(tasks(rig, "activity"))
    await rig.gate.release("activity")
    await asyncio.sleep(1.0)
    assert len(tasks(rig, "activity")) - before == 1
    await rig.gate.set_mode("auto")
    for h in handles:
        await h.result()


@pytest.mark.parametrize("mode", ["step"])
async def test_release_with_nothing_waiting_returns_clean_empty(rig):
    await rig.gate.set_mode("step")
    await wait_until(lambda: rig.gate.waiting["act"] > 0)
    await rig.gate.release("activity")
    await wait_until(lambda: any(e.phase == "empty" and e.lane == "activity" for e in rig.events),
                     timeout=rig.gate.release_deadline + 3)
    await rig.gate.set_mode("auto")
    handle = await rig.env.client.start_workflow(TwoSteps.run, id=uuid.uuid4().hex, task_queue=rig.tq)
    assert await handle.result() == "ok"


@pytest.mark.parametrize("mode", ["step"])
async def test_sticky_workflow_tasks_are_held_and_released(rig):
    await rig.gate.set_mode("step")
    handle = await rig.env.client.start_workflow(TwoSteps.run, id=uuid.uuid4().hex, task_queue=rig.tq)
    assert await step_until_done(rig, handle) == "ok"
    assert any(t.sticky for t in tasks(rig, "workflow")), "expected a sticky workflow task"


@pytest.mark.parametrize("mode", ["slow"])
async def test_slow_mode_spaces_task_delivery(rig):
    rig.gate.slow_interval = 1.0
    await rig.gate.set_mode("slow")
    rig.ids.append(uuid.uuid4().hex)
    handle = await rig.env.client.start_workflow(TwoSteps.run, id=rig.ids[0], task_queue=rig.tq)
    assert await handle.result() == "ok"
    times = [e.at for e in rig.events if e.phase == "task"]
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert gaps and min(gaps) >= 0.9
    # the slot isn't spent on a poll of a lane with nothing waiting
    assert max(gaps) < 2.0, gaps
    assert not [e for e in rig.events if e.phase == "empty"]


@pytest.mark.parametrize("mode", ["step"])
async def test_holding_a_sticky_workflow_task_causes_no_timeout(rig):
    """Step mode may hold a sticky Workflow task for minutes. The SDK's default
    sticky schedule-to-start timeout (10s) would time it out and add a WorkflowTaskTimedOut."""
    await rig.gate.set_mode("step")
    handle = await rig.env.client.start_workflow(TwoSteps.run, id=uuid.uuid4().hex, task_queue=rig.tq)
    await rig.gate.release("workflow")
    await wait_until(lambda: len(tasks(rig, "workflow")) >= 1)
    # no workflow-lane poll may still be in flight, or it would take the next task at once
    await wait_until(lambda: rig.gate._inflight["wf"] == rig.gate._inflight["wf-sticky"] == 0,
                     timeout=rig.gate.release_deadline + 3)
    await wait_until(lambda: rig.gate.waiting["act"] > 0)
    await rig.gate.release("activity")
    await wait_until(lambda: len(tasks(rig, "activity")) >= 1)
    # the next Workflow task is now on the sticky queue, held by the Gate
    await wait_until(lambda: any(e.phase == "reported" and e.lane == "activity" for e in rig.events))
    await asyncio.sleep(15)
    assert await step_until_done(rig, handle) == "ok"
    types = [e.event_type async for e in handle.fetch_history_events()]
    assert EventType.EVENT_TYPE_WORKFLOW_TASK_TIMED_OUT not in types
    assert any(t.sticky for t in tasks(rig, "workflow")), "expected a sticky workflow task"


@pytest.mark.parametrize("mode", ["step"])
async def test_every_workflow_task_needs_its_own_release(rig):
    """A workflow-lane release admits a normal and a sticky poll. Once one of them
    takes a task, the other must not stay open to take the next one unprompted."""
    await rig.gate.set_mode("step")
    handle = await rig.env.client.start_workflow(TwoSteps.run, id=uuid.uuid4().hex, task_queue=rig.tq)
    for i in range(3):  # TwoSteps has three Workflow tasks
        await wait_until(lambda: rig.gate.waiting["wf"] > 0 and rig.gate.waiting["wf-sticky"] > 0)
        rig.events.append(Traffic("next", "workflow"))
        await rig.gate.release("workflow")
        await wait_until(lambda: len(tasks(rig, "workflow")) == i + 1)
        if i == 2:
            break
        await wait_until(lambda: rig.gate.waiting["act"] > 0)
        rig.events.append(Traffic("next", "activity"))
        await rig.gate.release("activity")
        await wait_until(lambda: any(e.phase == "reported" and e.lane == "activity" for e in rig.events[-20:]))
        await asyncio.sleep(1.5)  # time for a stray poll to take the next Workflow task
        assert len(tasks(rig, "workflow")) == i + 1, "a Workflow task arrived without a Next"
    assert await handle.result() == "ok"
    releases = 0
    for e in rig.events:
        if e.phase == "next" and e.lane == "workflow":
            releases += 1
        if e.phase == "task" and e.lane == "workflow":
            releases -= 1
            assert releases == 0, "a Workflow task arrived without its own release"
