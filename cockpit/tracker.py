"""Follows each order's Event History and the proxy's traffic, and turns both into steps."""
import asyncio
import logging
import re
from collections import deque
from dataclasses import asdict
from typing import Callable

from temporalio.api.enums.v1 import EventType
from temporalio.api.history.v1 import HistoryEvent

from cockpit.features.orders.stepper import STEPPER
from cockpit.features.orders.models import DemoSettings, Order
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.proxy import Traffic
from cockpit.steps import Ev, OrderView, Step, StepBuilder, new_steps

log = logging.getLogger(__name__)
E = EventType
TERMINAL = ("completed", "compensated", "failed")


def _camel(event_type: int) -> str:
    name = EventType.Name(event_type).removeprefix("EVENT_TYPE_")
    return "".join(part.capitalize() for part in name.split("_"))


class Tracker:
    def __init__(self, builder: StepBuilder | None, on_change: Callable[[], None]):
        self.builder = builder
        self.on_change = on_change
        self.orders: dict[str, OrderView] = {}
        self.focus: Step | None = None
        self.traffic: deque[dict] = deque(maxlen=80)
        self._scheduled: dict[str, dict[int, str]] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._unmapped: set[str] = set()
        self.clients: dict = {}  # keyed by Namespace, filled by the Controller

    async def place(self, client, order: Order, demo: DemoSettings, task_queue: str,
                    workflow=None, stepper=None) -> OrderView:
        workflow = workflow or OrderWorkflow
        view = OrderView(order.id, order.total, ", ".join(order.items), asdict(demo),
                         steps=new_steps(stepper or STEPPER), workflow=workflow.__name__)
        handle = await client.start_workflow(workflow.run, args=[order, demo], id=order.id, task_queue=task_queue)
        self.orders[order.id] = view  # every order stays: dropping one would hide it from the page
        self._tasks[order.id] = asyncio.create_task(self._follow(handle, view))
        self.on_change()
        return view

    def active_ids(self) -> list[str]:
        """Orders that have not finished yet."""
        return [k for k, v in self.orders.items() if v.status not in TERMINAL]

    async def _follow(self, handle, view: OrderView) -> None:
        try:
            async for event in handle.fetch_history_events(wait_new_event=True):
                self._on_history(view, event)
                if event.event_type in (E.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED,
                                        E.EVENT_TYPE_WORKFLOW_EXECUTION_FAILED,
                                        E.EVENT_TYPE_WORKFLOW_EXECUTION_TERMINATED,
                                        E.EVENT_TYPE_WORKFLOW_EXECUTION_TIMED_OUT):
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
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_SIGNALED:
            text += f"  {e.workflow_execution_signaled_event_attributes.signal_name}"
            cls = "e-sig"
        elif t in (E.EVENT_TYPE_WORKFLOW_TASK_SCHEDULED, E.EVENT_TYPE_WORKFLOW_TASK_STARTED,
                   E.EVENT_TYPE_WORKFLOW_TASK_COMPLETED):
            cls = "e-dim"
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
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_SIGNALED:
            ev = Ev("signaled", e.workflow_execution_signaled_event_attributes.signal_name)
        elif t == E.EVENT_TYPE_WORKFLOW_EXECUTION_COMPLETED:
            ev = Ev("wf_completed")
        elif t in (E.EVENT_TYPE_WORKFLOW_EXECUTION_FAILED, E.EVENT_TYPE_WORKFLOW_EXECUTION_TERMINATED,
                   E.EVENT_TYPE_WORKFLOW_EXECUTION_TIMED_OUT):
            ev = Ev("wf_failed")
        self._apply(view, ev)

    def on_traffic(self, t: Traffic) -> None:
        self.traffic.append(t.to_json())
        view = self.orders.get(t.workflow_id or "")
        ev = None
        if view and t.phase == "task" and t.lane == "activity":
            ev = Ev("attempt", t.activity, t.attempt or 1)
        elif view and t.lane == "activity" and t.outcome == "failed":
            ev = Ev("attempt_failed", t.activity, t.attempt or 1, t.failure or "", t.stack_trace or "",
                    t.non_retryable)
        elif view and t.outcome == "commands" and not t.commands and view.status == "running":
            ev = Ev("waiting")
        self._apply(view, ev)
        if ev is None:
            self.on_change()

    def _apply(self, view: OrderView | None, ev: Ev | None) -> None:
        if view is None or ev is None or self.builder is None:
            return
        step = self.builder.apply(view, ev)
        if step and not any(x.ranges for x in step.excerpts) and step.key not in self._unmapped:
            self._unmapped.add(step.key)  # spec §10: log each mapping gap once
            log.warning("no source lines found for step %s", step.key)
        if step:
            self.focus = step
        self.on_change()
