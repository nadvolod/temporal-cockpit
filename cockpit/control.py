"""The control panel's brain: run mode, Next, actions, Worker and settings."""
import asyncio
import itertools
import logging
import random
import time
from datetime import datetime, timedelta, timezone
from typing import Iterable

from temporalio.api.common.v1 import WorkflowExecution
from temporalio.api.enums.v1 import PendingActivityState, PendingWorkflowTaskState, WorkflowExecutionStatus
from temporalio.api.workflowservice.v1 import ResetStickyTaskQueueRequest
from temporalio.client import Client, WorkflowQueryFailedError, WorkflowQueryRejectedError
from temporalio.service import RPCError, RPCStatusCode

from cockpit import knobs
from cockpit.features.orders.models import DemoSettings, Order
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.gate import Gate
from cockpit.hub import Hub
from cockpit.proxy import Traffic
from cockpit.tracker import Tracker

log = logging.getLogger(__name__)
SMALL = [(129, ["keyboard"]), (188, ["lamp", "keyboard"]), (449, ["monitor"]), (247, ["keyboard", "2 lamps"])]


async def _running_on(client, task_queue: str) -> list[str]:
    query = f'TaskQueue="{task_queue}" AND ExecutionStatus="Running"'
    try:
        return [w.id async for w in client.list_workflows(query)]
    except RPCError:
        return []


async def next_lane(client, task_queue: str, pending_queries: int,
                    also: Iterable[str] = ()) -> tuple[str | None, str]:
    """Which lane has a task waiting right now, oldest first.

    Asks Temporal which orders are running on the task queue, so an order the page
    no longer shows still gets its tasks delivered. `also` adds ids that Visibility
    may not list yet, such as an order started a moment ago."""
    if pending_queries:
        return "workflow", "A Query is waiting for the Worker."
    ids = list(dict.fromkeys([*await _running_on(client, task_queue), *also]))
    limit = asyncio.Semaphore(10)

    async def describe(order_id: str):
        async with limit:
            try:
                return (await client.get_workflow_handle(order_id).describe()).raw_description
            except RPCError:
                return None

    described = await asyncio.gather(*(describe(i) for i in ids))
    now = datetime.now(timezone.utc)
    candidates, waiting, backoff, running, wf_running = [], False, False, False, False
    for d in described:
        if d is None:
            continue
        if d.workflow_execution_info.status != WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_RUNNING:
            continue
        if (d.HasField("pending_workflow_task") and d.pending_workflow_task.state
                == PendingWorkflowTaskState.PENDING_WORKFLOW_TASK_STATE_SCHEDULED):
            candidates.append((d.pending_workflow_task.scheduled_time.ToDatetime(tzinfo=timezone.utc), "workflow"))
        elif not d.pending_activities and d.HasField("pending_workflow_task"):
            wf_running = True  # started: the Worker has it
        elif not d.pending_activities:
            waiting = True
        for pa in d.pending_activities:
            if pa.state == PendingActivityState.PENDING_ACTIVITY_STATE_SCHEDULED:
                at = pa.scheduled_time.ToDatetime(tzinfo=timezone.utc)
                if at <= now:
                    candidates.append((at, "activity"))
                else:
                    backoff = True
            else:
                running = True
    if candidates:
        return min(candidates)[1], ""
    if running:
        return None, "An Activity is running."
    if wf_running:
        return None, "The Worker is running a Workflow task."
    if backoff:
        return None, "Waiting for the retry backoff."
    if waiting:
        return None, "Waiting for a Signal."
    return None, "Nothing to run. Place an order."


class Controller:
    def __init__(self, gate: Gate, tracker: Tracker, hub: Hub, task_queue: str = "orders",
                 temporal_ui: str = "http://localhost:8233"):
        self.gate, self.tracker, self.hub = gate, tracker, hub
        self.task_queue = task_queue
        self.temporal_ui = temporal_ui
        self.supervisor = None
        self.proxy = None
        self.client: Client | None = None
        self.temporal_ok = False
        self.worker_running = False
        self.mode = "auto"
        self.settings = knobs.defaults()
        self._prev_duration: float | None = None
        self._seq = itertools.count(1000 + int(time.time()) % 8000)
        self._pending_queries = 0
        self._next = {"ready": False, "reason": "Nothing to run. Place an order."}
        self._query_out: str | None = None
        self._sticky_reset: asyncio.Future | None = None

    # --- connection -------------------------------------------------------
    async def connect_loop(self, target: str, interval: float = 2.0) -> None:
        while self.client is None:
            try:
                client = await Client.connect(target)
            except Exception:
                self.temporal_ok = False
                self.publish()
                await asyncio.sleep(interval)
                continue
            self.client, self.temporal_ok = client, True
            if self.supervisor and not self.supervisor.running:
                try:
                    await self.supervisor.start()
                except Exception:
                    log.exception("could not start the Worker")
        self.publish()
        checked = time.monotonic()
        while True:  # keep Step and Slow motion readiness and the Temporal notice fresh
            if time.monotonic() - checked >= interval:
                checked = time.monotonic()
                await self._check_temporal()
            if self.mode in ("step", "slow") and self.temporal_ok:
                await self._refresh_next()
            await asyncio.sleep(min(0.5, interval))

    async def _check_temporal(self) -> None:
        try:
            ok = await self.client.service_client.check_health(timeout=timedelta(seconds=1))
        except Exception:
            ok = False
        if ok != self.temporal_ok:
            self.temporal_ok = ok
            self.publish()

    # --- snapshot ---------------------------------------------------------
    def publish(self) -> None:
        self.hub.publish(
            mode=self.mode,
            temporal_ok=self.temporal_ok,
            temporal_ui=self.temporal_ui,
            worker_running=self.worker_running,
            settings=self.settings,
            orders=[v.to_json() for v in reversed(self.tracker.orders.values())],
            focus=self.tracker.focus.to_json() if self.tracker.focus else None,
            traffic=list(self.tracker.traffic),
            next=self._next,
            # without a task waiting there is no countdown; the page shows next["reason"]
            slow_next_at=(time.time() + self.gate.next_slot_in())
            if self.mode == "slow" and self._next["ready"] else None,
            query=self._query_out,
        )

    def on_traffic(self, t: Traffic) -> None:
        self.tracker.on_traffic(t)

    def on_worker(self, running: bool) -> None:
        self.worker_running = running
        if not running and self.client:
            self._sticky_reset = asyncio.ensure_future(self._reset_sticky())
        self.publish()

    async def _reset_sticky(self) -> None:
        """A killed Worker can't hand its sticky queues back, so tell Temporal to send each
        running order's next Workflow task to the shared queue instead of waiting there."""
        for view in list(self.tracker.orders.values()):
            if view.status in ("completed", "failed", "compensated"):
                continue
            try:
                await self.client.workflow_service.reset_sticky_task_queue(ResetStickyTaskQueueRequest(
                    namespace=self.client.namespace, execution=WorkflowExecution(workflow_id=view.id)))
            except RPCError:
                pass  # the order already ended, or Temporal is away

    # --- run mode ---------------------------------------------------------
    async def set_mode(self, mode: str) -> None:
        if mode not in ("auto", "slow", "step"):
            raise ValueError(mode)
        if mode == "step" and self.mode != "step":
            self._prev_duration = self.settings["activity_duration"]
            self.settings["activity_duration"] = 1.0
        elif mode != "step" and self.mode == "step" and self._prev_duration is not None:
            if self.settings["activity_duration"] == 1.0:
                self.settings["activity_duration"] = self._prev_duration
            self._prev_duration = None
        previous, self.mode = self.mode, mode
        await self.gate.set_mode(mode)
        if previous == "auto" and mode in ("slow", "step") and self.proxy is not None:
            await self.proxy.recall()  # after gate.set_mode, so the re-sent polls are held
        if mode in ("step", "slow"):
            await self._refresh_next()
        self.publish()

    async def _refresh_next(self) -> None:
        if not self.client:
            return
        lane, reason = await next_lane(self.client, self.task_queue, self._pending_queries,
                                       self.tracker.active_ids())
        if self.mode == "slow":
            await self.gate.set_ready({lane} if lane else set())
        previous, self._next = self._next, {"ready": lane is not None, "reason": reason}
        if self._next != previous:  # re-rendering an unchanged page would swallow clicks
            self.publish()

    async def next(self) -> dict:
        if self.mode != "step" or not self.client:
            return {"released": None, "reason": "Next works in Step mode."}
        lane, reason = await next_lane(self.client, self.task_queue, self._pending_queries,
                                       self.tracker.active_ids())
        if lane:
            await self.gate.release(lane)
        await self._refresh_next()
        return {"released": lane, "reason": reason}

    # --- settings ---------------------------------------------------------
    async def set_settings(self, values: dict) -> dict:
        self.settings.update(knobs.validate(values))
        self.publish()
        return self.settings

    # --- actions ----------------------------------------------------------
    async def action(self, name: str, order_id: str | None = None) -> dict:
        if not self.client:
            return {"error": "Temporal is not running."}
        if name in ("place_order", "place_large_order"):
            demo = DemoSettings(max_attempts=int(self.settings["max_attempts"]),
                                approval_threshold=int(self.settings["approval_threshold"]))
            if name == "place_order":
                small = [p for p in SMALL if p[0] <= demo.approval_threshold] or [(demo.approval_threshold, ["keyboard"])]
                total, items = random.choice(small)
            else:
                total, items = demo.approval_threshold + 189, ["standing desk", "lamp"]
            order = Order(id=f"order-{next(self._seq)}", items=items, total=total)
            await self.tracker.place(self.client, order, demo, self.task_queue)
            return {"order_id": order.id}
        if name == "approve":
            target = order_id or next((v.id for v in self.tracker.orders.values() if v.status == "waiting"), None)
            if not target:
                return {"error": "No order is waiting for approval."}
            await self.client.get_workflow_handle(target).signal(OrderWorkflow.approve)
            return {"order_id": target}
        if name == "query_status":
            target = order_id or next(reversed(self.tracker.orders), None)
            if not target:
                return {"error": "Place an order first."}
            return await self._query(target)
        raise KeyError(name)

    async def _query(self, order_id: str) -> dict:
        self._pending_queries += 1
        timeout = timedelta(seconds=5 if self.mode == "auto" else 60)
        if self.mode == "step":
            self._query_out = f"{order_id}.get_status() is waiting for the Worker. Press Next."
            await self._refresh_next()
            self.publish()
        try:
            status = await self.client.get_workflow_handle(order_id).query(
                OrderWorkflow.get_status, rpc_timeout=timeout)
            self._query_out = f'{order_id}.get_status() → "{status}"'
            return {"order_id": order_id, "status": status}
        except (RPCError, WorkflowQueryRejectedError, WorkflowQueryFailedError) as err:
            # our rpc_timeout expiring surfaces as CANCELLED; the server's own as DEADLINE_EXCEEDED
            if isinstance(err, RPCError) and err.status in (RPCStatusCode.DEADLINE_EXCEEDED,
                                                            RPCStatusCode.CANCELLED):
                error = "No Worker answered the Query"
            elif isinstance(err, WorkflowQueryFailedError):
                error = f"The Query failed: {err.message}"
            else:
                error = getattr(err, "message", None) or str(err)
            self._query_out = f"{order_id}: {error}"
            return {"order_id": order_id, "error": error}
        finally:
            self._pending_queries -= 1
            self.publish()

    # --- Worker -----------------------------------------------------------
    async def worker(self, op: str) -> None:
        if op == "kill":
            await self.supervisor.kill()
        elif op == "restart":
            await self.supervisor.restart()
        else:
            raise KeyError(op)
