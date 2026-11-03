import asyncio
import contextlib

import pytest

from cockpit.gate import LANES, Gate, lanes_with


async def admitted_soon(task, within=0.1) -> bool:
    await asyncio.sleep(within)
    return task.done()


async def cancel_pending(*tasks) -> None:
    for task in tasks:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_auto_admits_immediately():
    gate = Gate()
    assert await gate.admit("act") is None


async def test_step_holds_until_release_of_that_lane():
    gate = Gate(release_deadline=2.0)
    await gate.set_mode("step")
    task = asyncio.create_task(gate.admit("act"))
    assert not await admitted_soon(task)
    await gate.release("workflow")
    assert not await admitted_soon(task)
    await gate.release("activity")
    assert await admitted_soon(task)
    assert task.result() == 2.0


async def test_workflow_release_admits_one_normal_and_one_sticky():
    gate = Gate()
    await gate.set_mode("step")
    normal = [asyncio.create_task(gate.admit("wf")) for _ in range(2)]
    sticky = asyncio.create_task(gate.admit("wf-sticky"))
    await asyncio.sleep(0.05)
    await gate.release("workflow")
    await asyncio.sleep(0.1)
    assert sum(t.done() for t in normal) == 1
    assert sticky.done()
    await cancel_pending(*normal)


async def test_one_in_flight_per_kind():
    gate = Gate()
    await gate.set_mode("step")
    first, second = asyncio.create_task(gate.admit("act")), asyncio.create_task(gate.admit("act"))
    await asyncio.sleep(0.05)
    await gate.release("activity")
    await gate.release("activity")
    await asyncio.sleep(0.1)
    assert sum(t.done() for t in (first, second)) == 1
    await gate.finished("act", gated=True)
    await asyncio.sleep(0.1)
    assert first.done() and second.done()


async def test_switching_to_auto_frees_everyone():
    gate = Gate()
    await gate.set_mode("step")
    tasks = [asyncio.create_task(gate.admit(k)) for k in ("wf", "wf-sticky", "act")]
    await asyncio.sleep(0.05)
    await gate.set_mode("auto")
    await asyncio.sleep(0.05)
    assert all(t.done() and t.result() is None for t in tasks)


async def test_slow_spaces_deliveries():
    gate = Gate(slow_interval=0.3)
    await gate.set_mode("slow")
    await gate.delivered()
    await gate.set_ready({"activity"})
    task = asyncio.create_task(gate.admit("act"))
    assert not await admitted_soon(task, 0.15)
    assert await admitted_soon(task, 0.3)


async def test_cancelled_admit_cleans_up():
    gate = Gate()
    await gate.set_mode("step")
    task = asyncio.create_task(gate.admit("act"))
    await asyncio.sleep(0.05)
    assert gate.waiting["act"] == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert gate.waiting["act"] == 0


async def test_release_with_no_waiting_poll_leaves_no_ticket():
    gate = Gate()
    await gate.set_mode("step")
    await gate.release("activity")  # nobody waiting yet
    task = asyncio.create_task(gate.admit("act"))
    assert not await admitted_soon(task)
    await cancel_pending(task)


async def test_kinds_not_held_pass_straight_through():
    gate = Gate(hold_kinds=("act",))
    await gate.set_mode("step")
    assert await gate.admit("wf") is None


async def test_slow_spaces_deliveries_across_lanes():
    gate = Gate(slow_interval=0.3)
    await gate.set_mode("slow")
    await gate.delivered()
    await gate.set_ready({"workflow", "activity"})
    tasks = {k: asyncio.create_task(gate.admit(k)) for k in ("wf", "act")}
    await asyncio.sleep(0.15)
    assert not any(t.done() for t in tasks.values())
    await asyncio.sleep(0.25)
    done = [k for k, t in tasks.items() if t.done()]
    assert len(done) == 1
    first, second = done[0], next(k for k in tasks if k not in done)
    await gate.delivered()
    await gate.set_ready({"workflow", "activity"})
    await gate.finished(first, gated=True)
    assert not await admitted_soon(tasks[second], 0.15)
    assert await admitted_soon(tasks[second], 0.3)


async def test_cancelled_admit_does_not_leave_its_ticket():
    gate = Gate()
    await gate.set_mode("step")
    task = asyncio.create_task(gate.admit("act"))
    await asyncio.sleep(0.05)
    await gate.release("activity")
    await cancel_pending(task)
    later = asyncio.create_task(gate.admit("act"))
    assert not await admitted_soon(later)
    await cancel_pending(later)


async def test_extra_finished_does_not_block_the_next_poll():
    gate = Gate()
    await gate.set_mode("step")
    first = asyncio.create_task(gate.admit("act"))
    await asyncio.sleep(0.05)
    await gate.release("activity")
    assert await admitted_soon(first)
    await gate.finished("act", gated=True)
    await gate.finished("act", gated=True)
    second = asyncio.create_task(gate.admit("act"))
    await asyncio.sleep(0.05)
    await gate.release("activity")
    assert await admitted_soon(second)


async def test_slow_admits_only_a_lane_with_a_task_waiting():
    gate = Gate(slow_interval=0.3)
    await gate.set_mode("slow")
    act = asyncio.create_task(gate.admit("act"))
    assert not await admitted_soon(act)  # nothing known to be waiting yet
    await gate.set_ready({"workflow"})
    assert not await admitted_soon(act)
    await gate.set_ready({"activity"})
    assert await admitted_soon(act)


async def test_slow_delivery_needs_fresh_readiness():
    gate = Gate(slow_interval=0.1)
    await gate.set_mode("slow")
    await gate.set_ready({"activity"})
    await gate.delivered()
    act = asyncio.create_task(gate.admit("act"))
    assert not await admitted_soon(act, 0.3)  # the lane's task was just delivered
    await gate.set_ready({"activity"})
    assert await admitted_soon(act)


async def test_slow_workflow_lane_admits_a_normal_and_a_sticky_poll():
    # Readiness can't say which Workflow queue holds the task, so both go out.
    gate = Gate(slow_interval=0.1)
    await gate.set_mode("slow")
    await gate.set_ready({"workflow"})
    polls = [asyncio.create_task(gate.admit(k)) for k in ("wf", "wf-sticky", "act")]
    await asyncio.sleep(0.1)
    assert [t.done() for t in polls] == [True, True, False]
    await cancel_pending(polls[2])


def test_lanes_with_no_team_is_todays_lanes():
    assert lanes_with([]) == LANES


def test_lanes_with_a_team_adds_its_three_lanes():
    lanes = lanes_with(["shipping"])
    assert lanes["shipping:workflow"] == ("shipping:wf", "shipping:wf-sticky")
    assert lanes["shipping:activity"] == ("shipping:act",)
    assert lanes["shipping:nexus"] == ("shipping:nexus",)


async def test_team_lanes_are_held_and_released_on_their_own():
    gate = Gate(lanes=lanes_with(["shipping"]))
    await gate.set_mode("step")
    nexus = asyncio.create_task(gate.admit("shipping:nexus"))
    orders_act = asyncio.create_task(gate.admit("act"))
    assert not await admitted_soon(nexus)
    await gate.release("shipping:nexus")
    assert await admitted_soon(nexus)
    assert not orders_act.done()
    await cancel_pending(orders_act)


async def test_slow_motion_keeps_one_lane_in_flight_across_team_lanes():
    gate = Gate(slow_interval=0.0, lanes=lanes_with(["shipping"]))
    await gate.set_mode("slow")
    await gate.set_ready({"shipping:nexus", "activity"})
    nexus = asyncio.create_task(gate.admit("shipping:nexus"))
    act = asyncio.create_task(gate.admit("act"))
    await asyncio.sleep(0.1)
    assert sum(t.done() for t in (nexus, act)) == 1
    first = nexus if nexus.done() else act
    await gate.finished("shipping:nexus" if first is nexus else "act", gated=True)
    await gate.set_ready({"shipping:nexus", "activity"})  # delivery clears ready; the controller refreshes it
    await asyncio.sleep(0.1)
    assert nexus.done() and act.done()
