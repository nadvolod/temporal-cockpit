"""The Heartbeats Lesson: a long Activity hears a cancel only when it heartbeats, and a retry
resumes from its last heartbeat's details. Each Workflow test runs once per Industry."""
import asyncio
import dataclasses
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from temporalio.client import Client, WorkflowExecutionStatus, WorkflowFailureError
from temporalio.exceptions import CancelledError
from temporalio.testing import ActivityEnvironment

from tempo import knobs, settings
from tempo.gate import Gate
from tempo.industries.demo import DemoSettings
from tempo.linemap import build
from tempo.proxy import Proxy
from tempo.registry import load_industry
from tempo.steps import Ev, HeartbeatStepBuilder, OrderView, new_steps
from tests.helpers import make_worker, scheduled_activities, wait_until

# Industry -> (the services module, the object doing the long work, its per-unit method, its undo)
WORK = {"ecommerce": ("warehouse", "pack_item", "unpack"),
        "finance": ("ledger", "post", "unpost"),
        "travel": ("seats", "assign", "release")}
UNIT = 0.5  # seconds per unit: 8 units outlast the SDK's heartbeat throttle (0.8 x 3s)


@pytest.fixture(autouse=True)
def slow_enough_to_cancel():
    settings.update({"activity_duration": UNIT, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


@pytest.fixture
def work(industry, monkeypatch):
    """Records each unit done and each undo, in the Industry's long Activity."""
    services = __import__(f"tempo.industries.{industry.id}.services", fromlist=["x"])
    obj_name, step_name, undo_name = WORK[industry.id]
    obj = getattr(services, obj_name)
    done = SimpleNamespace(units=[], undone=[])
    step, undo = getattr(obj, step_name), getattr(obj, undo_name)

    async def record_step(run, n):
        await step(run, n)
        done.units.append(n)

    async def record_undo(run, count):
        await undo(run, count)
        done.undone.append(count)

    monkeypatch.setattr(obj, step_name, record_step)
    monkeypatch.setattr(obj, undo_name, record_undo)
    return done


async def start(env, industry, tq, heartbeats=True):
    run = industry.sample("small", f"{industry.noun}-{uuid.uuid4().hex[:6]}", DemoSettings())
    return await env.client.start_workflow(industry.workflows["heartbeat"].run,
                                           args=[run, DemoSettings(heartbeats=heartbeats)], id=run.id, task_queue=tq)


async def cancel_mid_step(handle, work, after=2):
    await wait_until(lambda: len(work.units) >= after, timeout=15)
    await handle.cancel()
    with pytest.raises(WorkflowFailureError) as err:
        await handle.result()
    assert isinstance(err.value.cause, CancelledError)
    assert (await handle.describe()).status == WorkflowExecutionStatus.CANCELED


def undo(industry, row):
    return next(a for a, r in industry.compensates.items() if r == row)


async def test_with_heartbeats_the_cancel_stops_the_activity_and_it_cleans_up(env, industry, work):
    n = industry.names
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, [industry.workflows["heartbeat"]], industry=industry):
        handle = await start(env, industry, tq)
        await cancel_mid_step(handle, work)
        await wait_until(lambda: work.undone, timeout=10)
    assert work.undone[0] < 8 and len(work.units) < 8  # stopped part-way, and put back what it had done
    assert await scheduled_activities(handle) == [n["reserve"], n["charge"], n["pack"],
                                                  undo(industry, "charge"), undo(industry, "reserve")]


async def test_without_heartbeats_the_run_is_canceled_but_the_activity_never_hears_it(env, industry, work):
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, [industry.workflows["heartbeat"]], industry=industry):
        handle = await start(env, industry, tq, heartbeats=False)
        await cancel_mid_step(handle, work)
        await wait_until(lambda: len(work.units) == 8, timeout=15)  # it kept going to the end
    assert work.undone == []


async def test_a_retry_resumes_from_the_last_heartbeats_details(industry, work):
    activity_fn = next(a for a in industry.activities if a.__name__ == industry.names["pack"])
    env = ActivityEnvironment()
    env.info = dataclasses.replace(env.info, heartbeat_details=[3], attempt=2)
    beats = []
    env.on_heartbeat = lambda *details: beats.append(details[0])
    run = industry.sample("small", "run-1", DemoSettings())
    assert await env.run(activity_fn, run, True) == 8
    assert work.units == [4, 5, 6, 7, 8] and beats == [4, 5, 6, 7, 8]


async def test_without_heartbeats_the_activity_reports_nothing(industry, work):
    activity_fn = next(a for a in industry.activities if a.__name__ == industry.names["pack"])
    env = ActivityEnvironment()
    beats = []
    env.on_heartbeat = lambda *details: beats.append(details)
    assert await env.run(activity_fn, industry.sample("small", "run-1", DemoSettings()), False) == 8
    assert beats == []


# --- what the page sees ---------------------------------------------------------

@pytest_asyncio.fixture
async def proxied(env):
    tq = uuid.uuid4().hex
    events = []
    proxy = Proxy(env.client.service_client.config.target_host, tq, Gate(), events.append)
    port = await proxy.start()
    yield SimpleNamespace(tq=tq, events=events, env=env, client=await Client.connect(f"127.0.0.1:{port}"))
    await proxy.stop()


async def test_the_proxy_shows_each_heartbeat_and_the_cancel_in_its_reply(proxied, monkeypatch):
    industry = load_industry("ecommerce")
    settings.update({"activity_duration": UNIT})
    async with make_worker(proxied.client, proxied.tq, [industry.workflows["heartbeat"]], industry=industry):
        handle = await start(proxied, industry, proxied.tq)
        beats = lambda: [e for e in proxied.events if e.phase == "heartbeat" and e.activity == "pack_order"]
        await wait_until(lambda: beats(), timeout=15)
        await handle.cancel()
        await wait_until(lambda: any(e.outcome == "cancel_requested" for e in beats()), timeout=10)
    first = beats()[0]
    assert first.workflow_id == handle.id and first.activity == "pack_order" and first.lane == "activity"
    assert first.details == "1" and first.outcome == "ok"
    heard = next(e for e in beats() if e.outcome == "cancel_requested")
    assert 1 < int(heard.details) < 8  # it heard part-way: in the reply, or as NotFound once the run had ended


def _builder(industry):
    names = {a.__name__ for a in industry.activities}
    mods = {role: Path(__import__(industry.modules[role], fromlist=["x"]).__file__)
            for role in ("heartbeat", "activities")}
    wf = build(mods["heartbeat"], names, set(knobs.KNOBS), "heartbeat")
    act = build(mods["activities"], names, set(knobs.KNOBS), "activities")
    return HeartbeatStepBuilder(wf, act, who=industry.workflows["heartbeat"].__name__,
                                stepper=industry.steppers["heartbeat"], compensates=industry.compensates)


def _view(industry):
    return OrderView("run-1", 59, "lamp", {"max_attempts": 5, "heartbeats": True},
                     steps=new_steps(industry.steppers["heartbeat"]), workflow=industry.workflows["heartbeat"].__name__)


def test_the_card_shows_progress_then_the_cancel_then_the_clean_up(industry):
    b, v, pack = _builder(industry), _view(industry), industry.names["pack"]
    b.apply(v, Ev("attempt", pack, attempt=1))
    step = b.apply(v, Ev("heartbeat", pack, attempt=1, message="3"))
    assert v.steps["pack"].note == "3 of 8" and step.excerpts[1].highlight == b.act.heartbeats
    step = b.apply(v, Ev("cancel_requested"))
    assert v.steps["cancel"].status == "running" and v.status == "running"
    step = b.apply(v, Ev("activity_error", pack, message="Activity cancelled"))
    assert step.excerpts[0].highlight[0][0] == b.wf.handlers[0][0]  # the except that compensates
    step = b.apply(v, Ev("heartbeat", pack, attempt=1, message="4", cancel=True))
    assert "cancel" in v.steps["pack"].note and step.excerpts[1].highlight == b.act.cancels
    step = b.apply(v, Ev("wf_canceled"))
    assert v.status == "cancelled" and v.steps["cancel"].status == "done"
    assert step.excerpts[0].highlight == b.wf.raises[-1:]  # the re-raise, not the one for other errors
    assert v.steps["notify"].status == "skipped"


def test_a_retry_after_a_crash_says_where_it_resumed(industry):
    b, v, pack = _builder(industry), _view(industry), industry.names["pack"]
    b.apply(v, Ev("attempt", pack, attempt=1))
    b.apply(v, Ev("heartbeat", pack, attempt=1, message="3"))
    step = b.apply(v, Ev("attempt", pack, attempt=2, message="3"))
    assert v.steps["pack"].note == "resumed at 3 of 8" and "3" in step.label


def test_the_cancel_row_is_skipped_when_the_run_completes(industry):
    b, v = _builder(industry), _view(industry)
    b.apply(v, Ev("scheduled", industry.names["notify"]))
    assert v.steps["cancel"].status == "skipped"


async def test_a_waiting_heartbeat_run_is_not_waiting_for_a_signal(industry):
    b, v = _builder(industry), _view(industry)
    assert b.apply(v, Ev("waiting")) is None and v.status == "running"


def test_a_silent_activity_says_temporal_cannot_see_its_progress(industry):
    b, v, pack = _builder(industry), _view(industry), industry.names["pack"]
    v.settings["heartbeats"] = False
    b.apply(v, Ev("attempt", pack, attempt=1))
    assert "no heartbeats" in v.steps["pack"].note


def test_the_card_keeps_where_the_activity_heard_the_cancel(industry):
    b, v, pack = _builder(industry), _view(industry), industry.names["pack"]
    b.apply(v, Ev("attempt", pack, attempt=1))
    b.apply(v, Ev("heartbeat", pack, attempt=1, message="4", cancel=True))
    b.apply(v, Ev("reported", pack, attempt=1, message="canceled"))
    assert v.steps["pack"].note == "heard the cancel at 4 of 8: stopped and undone"
