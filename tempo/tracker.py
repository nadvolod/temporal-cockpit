"""Follows each order's Event History and the proxy's traffic, and turns both into steps."""
import asyncio
import json
import logging
import re
from collections import deque
from dataclasses import asdict
from typing import Callable

from temporalio.api.enums.v1 import EventType
from temporalio.api.history.v1 import HistoryEvent
from temporalio.client import ActivityFailureError
from temporalio.converter import decode_search_attributes

from tempo.industries.demo import DemoSettings
from tempo.proxy import Traffic
from tempo.steps import Ev, OrderView, RemoteView, Step, StepBuilder, new_steps

log = logging.getLogger(__name__)
E = EventType
TERMINAL = ("completed", "compensated", "failed", "cancelled")


def _started_link(e: HistoryEvent):
    """The Workflow a Nexus Operation started, as Temporal links it on NexusOperationStarted."""
    return next((l.workflow_event for l in e.links if l.HasField("workflow_event")), None)


def _upserted(e: HistoryEvent) -> dict:
    """The Search Attributes an UpsertWorkflowSearchAttributes event set: name -> value."""
    attrs = decode_search_attributes(e.upsert_workflow_search_attributes_event_attributes.search_attributes)
    return {k: v[0] if len(v) == 1 else v for k, v in attrs.items()}


def _camel(event_type: int) -> str:
    name = EventType.Name(event_type).removeprefix("EVENT_TYPE_")
    return "".join(part.capitalize() for part in name.split("_"))


class Tracker:
    def __init__(self, builder: StepBuilder | None, on_change: Callable[[], None], steppers: dict | None = None):
        self.builder = builder
        self.steppers = steppers or {}
        self._remote_of: dict[str, OrderView] = {}
        self.on_change = on_change
        self.orders: dict[str, OrderView] = {}
        self.focus: Step | None = None
        self.traffic: deque[dict] = deque(maxlen=80)
        self._scheduled: dict[str, dict[int, str]] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._unmapped: set[str] = set()
        self.clients: dict = {}  # keyed by Namespace, filled by the Controller

    async def place(self, client, run, demo: DemoSettings, task_queue: str, workflow: type,
                    stepper: list, namespace: str = "default", service: str = "dev") -> OrderView:
        """Start `workflow` with `run` (an Order, Transfer or Booking) and follow it. `namespace` and
        `service` say where `client` starts it: another team's Namespace, or Temporal Cloud."""
        view = OrderView(run.id, run.total, run.summary, asdict(demo),
                         steps=new_steps(stepper), workflow=workflow.__name__, namespace=namespace, service=service)
        handle = await client.start_workflow(workflow.run, args=[run, demo], id=run.id, task_queue=task_queue)
        self.orders[run.id] = view  # every run stays until the Industry changes: dropping one hides it
        self._tasks[run.id] = asyncio.create_task(self._follow(handle, view))
        self.on_change()
        return view

    async def place_activity(self, client, run, demo: DemoSettings, task_queue: str, start, stepper: list,
                             key: str) -> OrderView:
        """Start a Standalone Activity with `start` (an Industry's run_standalone) and follow it.
        It has no Event History: its attempts come from the proxy's traffic, its end from result()."""
        view = OrderView(run.id, run.total, run.summary, asdict(demo), steps=new_steps(stepper),
                         workflow=key, kind="activity")
        self.orders[run.id] = view
        try:
            handle = await start(client, run, demo, task_queue)
        except Exception:
            self.orders.pop(run.id, None)
            raise
        view.run_id = handle.run_id or ""
        self._apply(view, Ev("started"))
        self._tasks[run.id] = asyncio.create_task(self._follow_activity(handle, view, stepper[0][2]))
        return view

    async def _follow_activity(self, handle, view: OrderView, activity: str) -> None:
        try:
            await handle.result()
        except asyncio.CancelledError:
            raise
        except ActivityFailureError as err:
            cause = err.cause
            self._apply(view, Ev("failed", activity, message=str(getattr(cause, "message", None) or cause or err)))
            return
        except Exception:
            log.exception("could not follow Standalone Activity %s", view.id)
            return
        self._apply(view, Ev("completed", activity))

    def clear(self) -> None:
        """Take every run off the page. Their Workflows carry on in Temporal."""
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()
        self._remote_of.clear()
        self.orders.clear()
        self.focus = None
        self.on_change()

    def active_ids(self) -> list[str]:
        """Orders that have not finished yet."""
        return [k for k, v in self.orders.items() if v.status not in TERMINAL]

    async def _follow(self, handle, view: OrderView, remote: bool = False) -> None:
        try:
            async for event in handle.fetch_history_events(wait_new_event=True):
                (self._on_remote_history if remote else self._on_history)(view, event)
                if event.event_type in (E.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED,
                                        E.EVENT_TYPE_WORKFLOW_EXECUTION_FAILED,
                                        E.EVENT_TYPE_WORKFLOW_EXECUTION_TERMINATED,
                                        E.EVENT_TYPE_WORKFLOW_EXECUTION_TIMED_OUT,
                                        E.EVENT_TYPE_WORKFLOW_EXECUTION_CANCELED):
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("history stream for %s ended", view.id)

    def history_text(self, view: OrderView, e: HistoryEvent) -> dict:
        text, cls = _camel(e.event_type), ""
        t = e.event_type
        if t == E.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
            text += f"  {e.activity_task_scheduled_event_attributes.activity_type.name}"
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_STARTED:
            text += f"  attempt {e.activity_task_started_event_attributes.attempt}"
        elif t in (E.EVENT_TYPE_ACTIVITY_TASK_COMPLETED, E.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED):
            cls = "e-ok"
        elif t in (E.EVENT_TYPE_ACTIVITY_TASK_FAILED, E.EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT,
                   E.EVENT_TYPE_WORKFLOW_EXECUTION_FAILED):
            cls = "e-fail"
        elif t in (E.EVENT_TYPE_WORKFLOW_EXECUTION_CANCEL_REQUESTED, E.EVENT_TYPE_ACTIVITY_TASK_CANCEL_REQUESTED,
                   E.EVENT_TYPE_ACTIVITY_TASK_CANCELED, E.EVENT_TYPE_WORKFLOW_EXECUTION_CANCELED):
            cls = "e-sig"
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_SIGNALED:
            text += f"  {e.workflow_execution_signaled_event_attributes.signal_name}"
            cls = "e-sig"
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED:
            text += f"  {e.workflow_execution_update_accepted_event_attributes.accepted_request.input.name}"
            cls = "e-sig"
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_COMPLETED:
            cls = "e-sig"
        elif t in (E.EVENT_TYPE_WORKFLOW_TASK_SCHEDULED, E.EVENT_TYPE_WORKFLOW_TASK_STARTED,
                   E.EVENT_TYPE_WORKFLOW_TASK_COMPLETED):
            cls = "e-dim"
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_SCHEDULED:
            a = e.nexus_operation_scheduled_event_attributes
            text += f"  {a.endpoint}/{a.service}.{a.operation}"
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_STARTED:
            link = _started_link(e)
            if link:
                text += f"  {link.namespace}/{link.workflow_id}"
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_COMPLETED:
            cls = "e-ok"
        elif t == E.EVENT_TYPE_TIMER_STARTED:
            text += f"  {e.timer_started_event_attributes.start_to_fire_timeout.ToSeconds()}s"
            cls = "e-sig"
        elif t == E.EVENT_TYPE_TIMER_FIRED:
            cls = "e-sig"
        elif t == E.EVENT_TYPE_UPSERT_WORKFLOW_SEARCH_ATTRIBUTES:
            text += "  " + ", ".join(f"{k}={v}" for k, v in _upserted(e).items())
            cls = "e-sig"
        elif t in (E.EVENT_TYPE_NEXUS_OPERATION_FAILED, E.EVENT_TYPE_NEXUS_OPERATION_TIMED_OUT,
                   E.EVENT_TYPE_NEXUS_OPERATION_CANCELED):
            cls = "e-fail"
        return {"n": e.event_id, "text": text, "cls": cls}

    def _on_history(self, view: OrderView, e: HistoryEvent) -> None:
        view.history.append(self.history_text(view, e))
        sched = self._scheduled.setdefault(view.id, {})
        t = e.event_type
        ev = None
        if t == E.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED:
            ev = Ev("started")
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
            name = e.activity_task_scheduled_event_attributes.activity_type.name
            sched[e.event_id] = name
            ev = Ev("scheduled", name)
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_COMPLETED:
            ev = Ev("completed", sched.get(e.activity_task_completed_event_attributes.scheduled_event_id))
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_FAILED:
            a = e.activity_task_failed_event_attributes
            ev = Ev("failed", sched.get(a.scheduled_event_id), message=a.failure.message)
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_TIMED_OUT:
            ev = Ev("failed", sched.get(e.activity_task_timed_out_event_attributes.scheduled_event_id),
                    message="timed out")
        elif t == E.EVENT_TYPE_TIMER_STARTED:
            ev = Ev("timer_started", message=str(e.timer_started_event_attributes.start_to_fire_timeout.ToSeconds()))
        elif t == E.EVENT_TYPE_TIMER_FIRED:
            ev = Ev("timer_fired")
        elif t == E.EVENT_TYPE_UPSERT_WORKFLOW_SEARCH_ATTRIBUTES:
            ev = Ev("upserted", message=json.dumps(_upserted(e)))
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_SIGNALED:
            ev = Ev("signaled", e.workflow_execution_signaled_event_attributes.signal_name)
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED:
            ev = Ev("updated", e.workflow_execution_update_accepted_event_attributes.accepted_request.input.name)
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_CANCEL_REQUESTED:
            ev = Ev("cancel_requested")
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_CANCEL_REQUESTED:
            # the Workflow asked to cancel it: with TRY_CANCEL its await raises at once
            a = e.activity_task_cancel_requested_event_attributes
            ev = Ev("activity_error", sched.get(a.scheduled_event_id), message="cancelled")
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_CANCELED:
            ev = Ev("wf_canceled")
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED:
            ev = Ev("wf_completed")
        elif t in (E.EVENT_TYPE_WORKFLOW_EXECUTION_FAILED, E.EVENT_TYPE_WORKFLOW_EXECUTION_TERMINATED,
                   E.EVENT_TYPE_WORKFLOW_EXECUTION_TIMED_OUT):
            ev = Ev("wf_failed")
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_SCHEDULED:
            ev = Ev("nexus_scheduled", e.nexus_operation_scheduled_event_attributes.operation)
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_STARTED:
            self._follow_remote(view, e)
            ev = Ev("nexus_started")
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_COMPLETED:
            ev = Ev("nexus_completed")
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_FAILED:
            ev = Ev("nexus_failed", message=e.nexus_operation_failed_event_attributes.failure.message)
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_TIMED_OUT:
            ev = Ev("nexus_failed", message="timed out")
        elif t == E.EVENT_TYPE_NEXUS_OPERATION_CANCELED:
            ev = Ev("nexus_failed", message="canceled")
        self._apply(view, ev)

    def _follow_remote(self, view: OrderView, e: HistoryEvent) -> None:
        link = _started_link(e)
        client = self.clients.get(link.namespace) if link else None
        if client is None or view.remote is not None:
            return
        view.remote = RemoteView(link.workflow_id, link.namespace)
        self._remote_of[link.workflow_id] = view
        handle = client.get_workflow_handle(link.workflow_id)
        self._tasks[link.workflow_id] = asyncio.create_task(self._follow(handle, view, remote=True))

    def _on_remote_history(self, view: OrderView, e: HistoryEvent) -> None:
        r = view.remote
        r.history.append(self.history_text(view, e))
        sched = self._scheduled.setdefault(r.id, {})
        t = e.event_type
        ev = None
        if t == E.EVENT_TYPE_WORKFLOW_EXECUTION_STARTED:
            r.workflow = e.workflow_execution_started_event_attributes.workflow_type.name
            r.steps = new_steps(self.steppers.get(r.workflow, []))
            ev = Ev("remote_started")
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
            name = e.activity_task_scheduled_event_attributes.activity_type.name
            sched[e.event_id] = name
            ev = Ev("remote_scheduled", name)
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_COMPLETED:
            ev = Ev("remote_completed", sched.get(e.activity_task_completed_event_attributes.scheduled_event_id))
        elif t == E.EVENT_TYPE_ACTIVITY_TASK_FAILED:
            a = e.activity_task_failed_event_attributes
            ev = Ev("remote_failed", sched.get(a.scheduled_event_id), message=a.failure.message)
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED:
            r.status, ev = "completed", Ev("remote_done")
        elif t in (E.EVENT_TYPE_WORKFLOW_EXECUTION_FAILED, E.EVENT_TYPE_WORKFLOW_EXECUTION_TERMINATED,
                   E.EVENT_TYPE_WORKFLOW_EXECUTION_TIMED_OUT):
            r.status, ev = "failed", Ev("remote_done")
        self._apply(view, ev)

    def on_traffic(self, t: Traffic) -> None:
        self.traffic.append(t.to_json())
        view = self.orders.get(t.workflow_id or "")
        ev = None
        remote_parent = self._remote_of.get(t.workflow_id or "")
        if remote_parent and t.phase == "task" and (t.lane or "").endswith("activity"):
            view, ev = remote_parent, Ev("remote_attempt", t.activity, t.attempt or 1)
        elif view and t.phase == "task" and (t.lane or "").endswith("nexus"):
            ev = Ev("nexus_task", t.activity)
        elif view and t.phase == "task" and t.lane == "activity":
            ev = Ev("attempt", t.activity, t.attempt or 1, t.details or "")
        elif view and t.phase == "heartbeat":
            ev = Ev("heartbeat", t.activity, t.attempt or 1, t.details or "", cancel=t.outcome == "cancel_requested")
        elif view and t.phase == "reported" and t.lane == "activity" and t.outcome in ("completed", "canceled"):
            ev = Ev("reported", t.activity, t.attempt or 1, t.outcome)
        elif view and t.lane == "activity" and t.outcome == "failed":
            ev = Ev("attempt_failed", t.activity, t.attempt or 1, t.failure or "", t.stack_trace or "",
                    t.non_retryable)
        elif view and t.outcome == "commands" and not t.commands and not t.messages and view.status == "running":
            ev = Ev("waiting")
        self._apply(view, ev)
        if ev is None:
            self.on_change()

    def _apply(self, view: OrderView | None, ev: Ev | None) -> None:
        if view is None or ev is None or self.builder is None or self.orders.get(view.id) is not view:
            return
        step = self.builder.apply(view, ev)
        if step and not any(x.ranges for x in step.excerpts) and step.key not in self._unmapped:
            self._unmapped.add(step.key)  # spec §10: log each mapping gap once
            log.warning("no source lines found for step %s", step.key)
        if step:
            self.focus = step
        self.on_change()
