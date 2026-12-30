"""Every Lesson's Workflow behaviour, once per Industry (the `industry` fixture)."""
import asyncio
import uuid

import pytest
from temporalio.api.enums.v1 import EventType
from temporalio.client import WorkflowFailureError, WorkflowUpdateFailedError

from tempo import knobs, settings
from tempo.industries.demo import DemoSettings
from tempo.industries.partner_worker import partner_worker
from tests.helpers import fake_apis, make_worker, scheduled_activities

# An Update argument each Industry's validator refuses
BAD_UPDATE = {"ecommerce": "BOGUS", "finance": -5, "travel": "12345"}


@pytest.fixture(autouse=True)
def fast_settings():
    settings.update({"activity_duration": 0.0, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


async def start(env, industry, tq, kind="small", role="main", demo=DemoSettings()):
    run = industry.sample(kind, f"{industry.noun}-{uuid.uuid4().hex[:6]}", demo)
    handle = await env.client.start_workflow(industry.workflows[role].run, args=[run, demo], id=run.id,
                                             task_queue=tq)
    return run, handle


async def status_becomes(handle, status: str) -> None:
    for _ in range(100):
        if await handle.query("get_status", result_type=str) == status:
            return
        await asyncio.sleep(0.1)
    assert await handle.query("get_status", result_type=str) == status


def undo(industry, row: str) -> str:
    return next(a for a, r in industry.compensates.items() if r == row)


async def test_happy_path(env, industry):
    n = industry.names
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, industry=industry):
        _, handle = await start(env, industry, tq)
        assert await handle.result() == "completed"
        assert await scheduled_activities(handle) == [n["reserve"], n["charge"], n["ship"], n["notify"]]


async def test_retries_stop_at_max_attempts_then_compensate(env, industry):
    settings.update({"payment_failure_rate": 1.0})
    n = industry.names
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, industry=industry):
        _, handle = await start(env, industry, tq, demo=DemoSettings(max_attempts=2))
        with pytest.raises(WorkflowFailureError):
            await handle.result()
        assert await scheduled_activities(handle) == [n["reserve"], n["charge"], undo(industry, "reserve")]
        attempts = [e.activity_task_started_event_attributes.attempt
                    async for e in handle.fetch_history_events()
                    if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED]
        assert 2 in attempts


async def test_large_run_waits_for_approve_and_answers_the_query(env, industry):
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, industry=industry):
        _, handle = await start(env, industry, tq, kind="large")
        await status_becomes(handle, f"awaiting {industry.text['approval']}")
        await handle.signal("approve")
        assert await handle.result() == "completed"


async def test_update_returns_the_new_total_and_the_validator_rejects_a_bad_one(env, industry):
    tq = uuid.uuid4().hex
    update = industry.names["update"]
    async with make_worker(env.client, tq, industry=industry):
        run, handle = await start(env, industry, tq, kind="large")
        await status_becomes(handle, f"awaiting {industry.text['approval']}")
        total = await handle.execute_update(update, industry.update_arg(run.total), result_type=int)
        assert 0 < total < run.total
        with pytest.raises(WorkflowUpdateFailedError):
            await handle.execute_update(update, BAD_UPDATE[industry.id], result_type=int)
        await handle.signal("approve")
        assert await handle.result() == "completed"
        accepted = [e async for e in handle.fetch_history_events()
                    if e.event_type == EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED]
        assert len(accepted) == 1  # a rejected Update leaves no trace


async def test_saga_unwinds_in_reverse(env, industry):
    settings.update({"ship_fails": True})
    n = industry.names
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, industry=industry):
        _, handle = await start(env, industry, tq)
        with pytest.raises(WorkflowFailureError):
            await handle.result()
        assert await scheduled_activities(handle) == [
            n["reserve"], n["charge"], n["ship"], undo(industry, "charge"), undo(industry, "reserve")]


async def test_resumable_parks_after_retries_then_runs_the_correction(env, industry):
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, [industry.workflows["resumable"]], industry=industry):
        _, handle = await start(env, industry, tq, kind="resumable", role="resumable",
                                demo=DemoSettings(max_attempts=1))
        await status_becomes(handle, "awaiting correction")
        await handle.signal("retry_with_correction", "  ")  # not a correction: ignored
        await asyncio.sleep(0.3)
        assert await handle.query("get_status", result_type=str) == "awaiting correction"
        await handle.signal("retry_with_correction", industry.fixed)
        assert await handle.result() == "completed"
        fixes = [a for a in await scheduled_activities(handle) if a == industry.names["fix"]]
        assert len(fixes) == 2  # the same Workflow ran it again, no restart


async def test_nexus_hands_the_ship_step_to_the_partner_team(env, industry, partner):
    n = industry.names
    team_client = await partner(industry.team)
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, [industry.workflows["nexus"]], industry=industry), \
            partner_worker(team_client, industry.team):
        _, handle = await start(env, industry, tq, role="nexus")
        assert await handle.result() == "completed"
    assert await scheduled_activities(handle) == [n["reserve"], n["charge"], n["notify"]]
    ops = [e.nexus_operation_scheduled_event_attributes async for e in handle.fetch_history_events()
           if e.event_type == EventType.EVENT_TYPE_NEXUS_OPERATION_SCHEDULED]
    assert [(o.endpoint, o.service, o.operation) for o in ops] == [
        (industry.team.endpoint, n["service"], n["operation"])]


def test_samples_fit_the_approval_threshold(industry):
    demo = DemoSettings(approval_threshold=500)
    for _ in range(20):
        assert industry.sample("small", "x", demo).total <= 500
    assert industry.sample("large", "x", demo).total > 500
    assert industry.sample("small", "x", demo).summary


async def test_timer_run_calls_the_api_sleeps_on_a_durable_timer_then_ships(env, industry, monkeypatch):
    called = fake_apis(monkeypatch)
    n = industry.names
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, workflows=[industry.workflows["timer"]], industry=industry):
        _, handle = await start(env, industry, tq, role="timer", demo=DemoSettings(timer_seconds=1))
        assert await handle.result() == "completed"
        assert await scheduled_activities(handle) == [n["api"], n["ship"], n["notify"]]
        assert len(called) == 1 and called[0].startswith("/api/demo/")
        events = [e async for e in handle.fetch_history_events()]
        started = [e for e in events if e.event_type == EventType.EVENT_TYPE_TIMER_STARTED]
        assert len(started) == 1
        assert started[0].timer_started_event_attributes.start_to_fire_timeout.ToSeconds() == 1
        assert any(e.event_type == EventType.EVENT_TYPE_TIMER_FIRED for e in events)


async def test_search_run_indexes_its_total_and_status_so_visibility_finds_it(env, industry):
    from temporalio.converter import decode_search_attributes
    from tempo.industries.search_attributes import ensure

    await ensure(env.client, [industry])
    assert await ensure(env.client, [industry]) == []  # safe to run again: nothing left to add
    status, total = industry.search_attributes
    n = industry.names
    tq = uuid.uuid4().hex
    async with make_worker(env.client, tq, workflows=[industry.workflows["search"]], industry=industry):
        run, handle = await start(env, industry, tq, role="search")
        assert await handle.result() == "completed"
        assert await scheduled_activities(handle) == [n["reserve"], n["charge"], n["ship"], n["notify"]]
        upserts = [decode_search_attributes(e.upsert_workflow_search_attributes_event_attributes.search_attributes)
                   async for e in handle.fetch_history_events()
                   if e.event_type == EventType.EVENT_TYPE_UPSERT_WORKFLOW_SEARCH_ATTRIBUTES]
        assert upserts[0] == {total.name: [run.total]}  # the total once, then the status at every step
        assert [list(u) for u in upserts[1:]] == [[status.name]] * 5
        assert upserts[-1][status.name] == ["completed"]
    query = f'WorkflowId = "{run.id}" AND {status.name} = "completed" AND {total.name} = {run.total}'
    for _ in range(50):  # Visibility catches up a moment after the run closes
        if (await env.client.count_workflows(query)).count == 1:
            break
        await asyncio.sleep(0.1)
    assert (await env.client.count_workflows(query)).count == 1
    for q in industry.finds:  # every example query is one Visibility accepts
        await env.client.count_workflows(q)


async def test_a_standalone_activity_runs_with_no_workflow_and_retries(env, industry):
    from temporalio.client import ActivityFailureError
    n = industry.names
    tq = uuid.uuid4().hex
    demo = DemoSettings(max_attempts=2)
    async with make_worker(env.client, tq, workflows=[industry.workflows["main"]], industry=industry):
        run = industry.sample("small", f"{industry.noun}-{uuid.uuid4().hex[:6]}", demo)
        handle = await industry.standalone(env.client, run, demo, tq)
        assert handle.id == run.id
        assert await handle.result()
        described = await handle.describe()
        assert described.activity_type == n["charge"] and described.attempt == 1
        assert (await env.client.count_activities(f'ActivityId = "{run.id}"')).count == 1
        assert (await env.client.count_workflows(f'WorkflowId = "{run.id}"')).count == 0  # no Workflow at all

        settings.update({"payment_failure_rate": 1.0})  # it fails every time: Temporal retries, then gives up
        bad = industry.sample("small", f"{industry.noun}-{uuid.uuid4().hex[:6]}", demo)
        handle = await industry.standalone(env.client, bad, demo, tq)
        with pytest.raises(ActivityFailureError):
            await handle.result()
        assert (await handle.describe()).attempt == 2
