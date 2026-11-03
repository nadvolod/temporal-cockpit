"""The control panel's brain: run mode, Next, actions, Worker and settings."""
import asyncio
import itertools
import json
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

from temporalio.api.common.v1 import WorkflowExecution
from temporalio.api.enums.v1 import (PendingActivityState, PendingNexusOperationState,
                                     PendingWorkflowTaskState, WorkflowExecutionStatus)
from temporalio.api.workflowservice.v1 import ResetStickyTaskQueueRequest
from temporalio.client import (Client, WorkflowQueryFailedError, WorkflowQueryRejectedError,
                               WorkflowUpdateFailedError, WorkflowUpdateRPCTimeoutOrCancelledError)
from temporalio.service import RPCError, RPCStatusCode

from cockpit import knobs
from cockpit.features.orders.models import DemoSettings, Order
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.features.resumable.workflows import ResumableOrderWorkflow
from cockpit.gate import Gate
from cockpit.hub import Hub
from cockpit.proxy import Traffic
from cockpit.tracker import Tracker

log = logging.getLogger(__name__)
SMALL = [(129, ["keyboard"]), (188, ["lamp", "keyboard"]), (449, ["monitor"]), (247, ["keyboard", "2 lamps"])]
BAD_ADDRESS = "742 Evergreen Terrace, Springfield"  # no ZIP code: ship_to_address can't succeed
FIXED_ADDRESS = "742 Evergreen Terrace, Springfield 97403"
BULK = 1000           # orders one "Place 1,000 orders" click starts
BULK_STARTERS = 50    # start requests in flight at once


# kind -> (`temporal workflow` subcommand, where the Temporal UI sends it, its name field)
MANUAL = {
    "query": ("query", "Queries tab", "Query"),
    "signal": ("signal", "More Actions › Send a Signal", "Signal name"),
    "update": ("update execute", "More Actions › Send an Update", "Name"),
}


def manual(kind: str, workflow_id: str, name: str, *args) -> dict:
    """How to send the same Query, Signal or Update yourself, from the CLI or the Temporal UI."""
    command, where, field = MANUAL[kind]
    line = f"temporal workflow {command} --workflow-id {workflow_id} --name {name}"
    data = [json.dumps(a) for a in args]
    return {"workflow_id": workflow_id, "cli": line + "".join(f" --input '{d}'" for d in data),
            "where": where, "fields": [[field, name], *(["Data", d] for d in data)]}


async def _running_on(client, task_queue: str) -> list[str]:
    query = f'TaskQueue="{task_queue}" AND ExecutionStatus="Running"'
    try:
        return [w.id async for w in client.list_workflows(query)]
    except RPCError:
        return []


@dataclass
class TeamCheck:
    """Another team's Namespace, as next_lane needs to see it."""
    prefix: str              # lane prefix, e.g. "shipping:"
    label: str
    client: Any              # a Client on the team's Namespace
    task_queue: str
    endpoint: str
    running: bool = True     # is the team's Worker up?
    also: Sequence[str] = ()


@dataclass
class _Scan:
    candidates: list = field(default_factory=list)   # (scheduled time, lane)
    flags: set = field(default_factory=set)          # (prefix, what)


async def _describe_running_ids(client, ids) -> list:
    """One description per id, in order; None for a Workflow that isn't running."""
    limit = asyncio.Semaphore(10)
    running = WorkflowExecutionStatus.WORKFLOW_EXECUTION_STATUS_RUNNING

    async def describe(wid: str):
        async with limit:
            try:
                d = (await client.get_workflow_handle(wid).describe()).raw_description
            except RPCError:
                return None
            return d if d.workflow_execution_info.status == running else None

    return await asyncio.gather(*(describe(i) for i in ids))


async def _describe_running(client, ids) -> list:
    return [d for d in await _describe_running_ids(client, ids) if d is not None]


def _scan_tasks(d, now, prefix: str, scan: _Scan) -> None:
    """One running Workflow's pending Workflow task and Activities."""
    if (d.HasField("pending_workflow_task") and d.pending_workflow_task.state
            == PendingWorkflowTaskState.PENDING_WORKFLOW_TASK_STATE_SCHEDULED):
        scan.candidates.append((d.pending_workflow_task.scheduled_time.ToDatetime(tzinfo=timezone.utc),
                                prefix + "workflow"))
    elif not d.pending_activities and d.HasField("pending_workflow_task"):
        scan.flags.add((prefix, "wf_running"))  # started: the Worker has it
    elif not d.pending_activities and not d.pending_nexus_operations:
        scan.flags.add((prefix, "waiting"))
    for pa in d.pending_activities:
        if pa.state == PendingActivityState.PENDING_ACTIVITY_STATE_SCHEDULED:
            at = pa.scheduled_time.ToDatetime(tzinfo=timezone.utc)
            if at <= now:
                scan.candidates.append((at, prefix + "activity"))
            else:
                scan.flags.add((prefix, "backoff"))
        else:
            scan.flags.add((prefix, "act_running"))


def _scan_nexus(d, order_id: str, teams: dict, held, abandoned, scan: _Scan) -> None:
    """One order's pending Nexus Operations. A SCHEDULED one may already be with the handler."""
    for po in d.pending_nexus_operations:
        team = teams.get(po.endpoint)
        if team is None:
            continue
        if po.state == PendingNexusOperationState.PENDING_NEXUS_OPERATION_STATE_SCHEDULED:
            if order_id in held:
                scan.flags.add((team.prefix, "handler"))
            elif order_id in abandoned:
                scan.flags.add((team.prefix, "abandoned"))
            else:
                scan.candidates.append((po.scheduled_time.ToDatetime(tzinfo=timezone.utc), team.prefix + "nexus"))
        elif po.state == PendingNexusOperationState.PENDING_NEXUS_OPERATION_STATE_BACKING_OFF:
            scan.flags.add(("", "nexus_backoff"))
        elif po.state == PendingNexusOperationState.PENDING_NEXUS_OPERATION_STATE_STARTED:
            scan.flags.add((team.prefix, "started"))


async def next_lane(client, task_queue: str, pending_messages: int, also: Iterable[str] = (),
                    teams: Sequence[TeamCheck] = (), held=frozenset(),
                    abandoned=frozenset()) -> tuple[str | None, str]:
    """Which lane has a task waiting right now, oldest first.

    Asks Temporal which orders are running on the task queue, so an order the page
    no longer shows still gets its tasks delivered. `also` adds ids that Visibility
    may not list yet, such as an order started a moment ago. `teams` are other
    Namespaces the orders reach over Nexus; `held` and `abandoned` are orders whose
    Nexus task a Worker holds, or held when it died (from the proxy)."""
    if pending_messages:
        return "workflow", "A Query or Update is waiting for the Worker."
    now = datetime.now(timezone.utc)
    scan = _Scan()
    ids = list(dict.fromkeys([*await _running_on(client, task_queue), *also]))
    by_endpoint = {t.endpoint: t for t in teams}
    for wid, d in zip(ids, await _describe_running_ids(client, ids)):
        if d is None:
            continue
        _scan_tasks(d, now, "", scan)
        _scan_nexus(d, wid, by_endpoint, held, abandoned, scan)
    for t in teams:
        t_ids = list(dict.fromkeys([*await _running_on(t.client, t.task_queue), *t.also]))
        for d in await _describe_running(t.client, t_ids):
            _scan_tasks(d, now, t.prefix, scan)
        if not t.running:
            kept = [c for c in scan.candidates if not c[1].startswith(t.prefix)]
            if len(kept) != len(scan.candidates):
                scan.flags.add((t.prefix, "down"))
            scan.candidates = kept
    if scan.candidates:
        return min(scan.candidates)[1], ""
    return None, _reason(scan.flags, teams)


def _reason(flags: set, teams: Sequence[TeamCheck]) -> str:
    def team_has(what: str):
        return next((t for t in teams if (t.prefix, what) in flags), None)

    if ("", "act_running") in flags:
        return "An Activity is running."
    if ("", "wf_running") in flags:
        return "The Worker is running a Workflow task."
    if t := team_has("abandoned"):
        return (f"The {t.label} Worker stopped while holding the Nexus task. "
                "Temporal hands it out again after its request timeout (about 10s).")
    if t := next((t for t in teams if not t.running), None):
        return f"Waiting for the {t.label} team's Worker."
    if t := team_has("handler"):
        return f"The {t.label} team's handler is running."
    if t := (team_has("act_running") or team_has("wf_running")):
        return f"The {t.label} team's Worker is running a task."
    if t := team_has("down"):
        return f"Waiting for the {t.label} team's Worker."
    if ("", "backoff") in flags or team_has("backoff"):
        return "Waiting for the retry backoff."
    if ("", "nexus_backoff") in flags:
        return "Nexus is retrying the call."
    if t := team_has("started"):
        return f"Waiting for the {t.label} team."
    if ("", "waiting") in flags:
        return "Waiting for a Signal."
    return "Nothing to run. Place an order."


class Controller:
    def __init__(self, gate: Gate, tracker: Tracker, hub: Hub, task_queue: str = "orders",
                 temporal_ui: str = "http://localhost:8233", teams: Sequence = ()):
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
        self._pending_messages = 0
        self._next = {"ready": False, "reason": "Nothing to run. Place an order."}
        self._query_out: str | None = None
        self._manual: dict | None = None  # how to send the last Query, Signal or Update yourself
        self._sticky_reset: asyncio.Future | None = None
        self.teams = list(teams)
        self.team_supervisors: dict = {}
        self.team_clients: dict[str, Client] = {}
        self.team_running: dict[str, bool] = {t.id: False for t in self.teams}
        self.place_workflows: dict[str, tuple[type, list]] = {}
        self.bulk: dict | None = None  # the latest bulk run, counted from Visibility
        self._bulk_task: asyncio.Task | None = None
        self._publish_handle: asyncio.TimerHandle | None = None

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
            for team in self.teams:
                await self._setup_team(team)
        self.publish()
        checked = time.monotonic()
        while True:  # keep Step and Slow motion readiness and the Temporal notice fresh
            if time.monotonic() - checked >= interval:
                checked = time.monotonic()
                await self._check_temporal()
                await self._count_bulk()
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
    def publish_soon(self, delay: float = 0.05) -> None:
        """Publish at most once per `delay`, so a bulk run's traffic doesn't flood the page."""
        if self._publish_handle is None:
            def fire() -> None:
                self._publish_handle = None
                self.publish()
            self._publish_handle = asyncio.get_running_loop().call_later(delay, fire)

    def publish(self) -> None:
        self.hub.publish(
            mode=self.mode,
            temporal_ok=self.temporal_ok,
            temporal_ui=self.temporal_ui,
            worker_running=self.worker_running,
            workers={"orders": self.worker_running, **self.team_running},
            settings=self.settings,
            orders=[v.to_json() for v in reversed(self.tracker.orders.values())],
            focus=self.tracker.focus.to_json() if self.tracker.focus else None,
            traffic=list(self.tracker.traffic),
            next=self._next,
            # without a task waiting there is no countdown; the page shows next["reason"]
            slow_next_at=(time.time() + self.gate.next_slot_in())
            if self.mode == "slow" and self._next["ready"] else None,
            query=self._query_out,
            manual=self._manual,
            bulk=self.bulk,
        )

    def on_traffic(self, t: Traffic) -> None:
        self.tracker.on_traffic(t)

    def on_worker(self, running: bool) -> None:
        self.worker_running = running
        if not running and self.client:
            self._sticky_reset = asyncio.ensure_future(self._reset_sticky())
        self.publish()

    async def _setup_team(self, team) -> None:
        """Create the team's Namespace and Endpoint, then start its Worker."""
        try:
            if team.setup:
                await team.setup(self.client)
            self.team_clients[team.id] = Client(self.client.service_client, namespace=team.namespace)
            self.tracker.clients[team.namespace] = self.team_clients[team.id]
            sup = self.team_supervisors.get(team.id)
            if sup and not sup.running:
                await sup.start()
        except Exception:
            log.exception("could not set up the %s team", team.id)

    def on_team_worker(self, team_id: str, running: bool) -> None:
        self.team_running[team_id] = running
        if not running:
            if self.proxy is not None:
                self.proxy.abandon_nexus(team_id)
            team = next(t for t in self.teams if t.id == team_id)
            if team_id in self.team_clients:
                self._sticky_reset = asyncio.ensure_future(self._reset_team_sticky(team))
        self.publish()

    async def _reset_team_sticky(self, team) -> None:
        client = self.team_clients[team.id]
        try:
            async for w in client.list_workflows(f'TaskQueue="{team.task_queue}" AND ExecutionStatus="Running"'):
                try:
                    await client.workflow_service.reset_sticky_task_queue(ResetStickyTaskQueueRequest(
                        namespace=team.namespace, execution=WorkflowExecution(workflow_id=w.id)))
                except RPCError:
                    pass
        except RPCError:
            pass

    def _team_checks(self) -> list:
        def known(t) -> list[str]:
            return [v.remote.id for v in self.tracker.orders.values()
                    if v.remote and v.remote.namespace == t.namespace
                    and v.status not in ("completed", "failed", "compensated")]
        return [TeamCheck(f"{t.id}:", t.label, self.team_clients[t.id], t.task_queue, t.endpoint,
                          self.team_running.get(t.id, False), known(t))
                for t in self.teams if t.id in self.team_clients]

    async def _lane(self) -> tuple[str | None, str]:
        held = self.proxy.outstanding_nexus() if self.proxy else set()
        abandoned = set(self.proxy.abandoned_nexus()) if self.proxy else set()
        return await next_lane(self.client, self.task_queue, self._pending_messages, self.tracker.active_ids(),
                               self._team_checks(), held, abandoned)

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
        lane, reason = await self._lane()
        if self.mode == "slow":
            await self.gate.set_ready({lane} if lane else set())
        previous, self._next = self._next, {"ready": lane is not None, "reason": reason}
        if self._next != previous:  # re-rendering an unchanged page would swallow clicks
            self.publish()

    async def next(self) -> dict:
        if self.mode != "step" or not self.client:
            return {"released": None, "reason": "Next works in Step mode."}
        lane, reason = await self._lane()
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
        if name in self.place_workflows:
            workflow, stepper = self.place_workflows[name]
            demo = DemoSettings(max_attempts=int(self.settings["max_attempts"]),
                                approval_threshold=int(self.settings["approval_threshold"]))
            total, items = random.choice(SMALL)
            order = Order(id=f"order-{next(self._seq)}", items=items, total=total)
            if workflow is ResumableOrderWorkflow:
                order.address = BAD_ADDRESS
            await self.tracker.place(self.client, order, demo, self.task_queue, workflow, stepper)
            return {"order_id": order.id}
        if name == "place_bulk_orders":
            return self._place_bulk()
        if name == "approve":
            target = order_id or self._waiting_for("approval")
            if not target:
                return {"error": "No order is waiting for approval."}
            await self.client.get_workflow_handle(target).signal(OrderWorkflow.approve)
            self._sent(f"{target}: Signal approve sent", manual("signal", target, "approve"))
            return {"order_id": target}
        if name == "retry_with_correction":
            target = order_id or self._waiting_for("correction")
            if not target:
                return {"error": "No order is waiting for a correction."}
            await self.client.get_workflow_handle(target).signal(
                ResumableOrderWorkflow.retry_with_correction, FIXED_ADDRESS)
            self._sent(f"{target}: Signal retry_with_correction sent",
                       manual("signal", target, "retry_with_correction", FIXED_ADDRESS))
            return {"order_id": target, "address": FIXED_ADDRESS}
        if name == "apply_coupon":
            target = order_id or next(reversed(self.tracker.orders), None)
            if not target:
                return {"error": "Place an order first."}
            return await self._update(target, "SAVE20")
        if name == "query_status":
            target = order_id or next(reversed(self.tracker.orders), None)
            if not target:
                return {"error": "Place an order first."}
            return await self._query(target)
        raise KeyError(name)

    def _sent(self, out: str, how: dict) -> None:
        self._query_out, self._manual = out, how
        self.publish()

    def _waiting_for(self, what: str) -> str | None:
        return next((v.id for v in self.tracker.orders.values()
                     if v.status == "waiting" and v.awaiting == what), None)

    # --- bulk run ---------------------------------------------------------
    def _place_bulk(self) -> dict:
        """Start BULK orders in the background. The page shows them as one progress bar:
        following each one's Event History, as a placed order does, would swamp it."""
        if self.mode != "auto":
            return {"error": "Switch to Auto to place 1,000 orders."}
        if self._bulk_task and not self._bulk_task.done():
            return {"error": "Still starting the last 1,000 orders."}
        prefix = f"bulk-{next(self._seq)}-"
        self.bulk = {"prefix": prefix, "total": BULK, "started": 0, "running": 0, "completed": 0, "failed": 0}
        self._bulk_task = asyncio.create_task(self._start_bulk(prefix))
        self.publish()
        return {"bulk": prefix, "total": BULK}

    async def _start_bulk(self, prefix: str) -> None:
        demo = DemoSettings(max_attempts=int(self.settings["max_attempts"]),
                            approval_threshold=int(self.settings["approval_threshold"]))
        small = [p for p in SMALL if p[0] <= demo.approval_threshold] or [(demo.approval_threshold, ["keyboard"])]
        limit = asyncio.Semaphore(BULK_STARTERS)
        bulk = self.bulk

        async def start(i: int) -> None:
            total, items = random.choice(small)
            async with limit:
                try:
                    await self.client.start_workflow(OrderWorkflow.run, args=[Order(f"{prefix}{i:04d}", items, total), demo],
                                                     id=f"{prefix}{i:04d}", task_queue=self.task_queue)
                except RPCError:
                    log.exception("could not start bulk order %s%04d", prefix, i)
                    return
            bulk["started"] += 1
            if bulk["started"] % 50 == 0:
                self.publish_soon()

        await asyncio.gather(*(start(i) for i in range(1, BULK + 1)))
        await self._count_bulk()

    async def _count_bulk(self) -> None:
        """Refresh the bulk run's counts from Visibility, until every order has finished."""
        b = self.bulk
        starting = self._bulk_task is not None and not self._bulk_task.done()
        if not b or not self.client or (not starting and b["completed"] + b["failed"] >= b["started"]):
            return
        base = f'WorkflowId STARTS_WITH "{b["prefix"]}"'
        try:
            completed, closed = await asyncio.gather(
                self.client.count_workflows(f'{base} AND ExecutionStatus="Completed"'),
                self.client.count_workflows(f'{base} AND ExecutionStatus!="Running"'))
        except RPCError:
            return
        b["completed"], b["failed"] = completed.count, closed.count - completed.count
        b["running"] = max(0, b["started"] - closed.count)
        self.publish()

    async def _query(self, order_id: str) -> dict:
        self._pending_messages += 1
        self._manual = manual("query", order_id, "get_status")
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
            self._pending_messages -= 1
            self.publish()

    async def _update(self, order_id: str, code: str) -> dict:
        """Unlike a Query, an accepted Update is written to the history; a rejected one is not."""
        self._pending_messages += 1
        self._manual = manual("update", order_id, "apply_coupon", code)
        call = f'{order_id}.apply_coupon("{code}")'
        timeout = timedelta(seconds=5 if self.mode == "auto" else 60)
        if self.mode == "step":
            self._query_out = f"{call} is waiting for the Worker. Press Next."
            await self._refresh_next()
            self.publish()
        try:
            total = await self.client.get_workflow_handle(order_id).execute_update(
                OrderWorkflow.apply_coupon, code, rpc_timeout=timeout)
            if order_id in self.tracker.orders:
                self.tracker.orders[order_id].total = total
            self._query_out = f"{call} → {total}"
            return {"order_id": order_id, "total": total}
        except (RPCError, WorkflowUpdateFailedError, WorkflowUpdateRPCTimeoutOrCancelledError) as err:
            if isinstance(err, WorkflowUpdateFailedError):
                error = f"Rejected: {getattr(err.cause, 'message', err.cause)}. Nothing was written to the history"
            elif isinstance(err, WorkflowUpdateRPCTimeoutOrCancelledError):
                error = "No Worker answered the Update"
            else:
                error = getattr(err, "message", None) or str(err)
            self._query_out = f"{call}: {error}"
            return {"order_id": order_id, "error": error}
        finally:
            self._pending_messages -= 1
            self.publish()

    # --- Worker -----------------------------------------------------------
    async def worker(self, op: str, team: str | None = None) -> None:
        sup = self.supervisor if team is None else self.team_supervisors[team]  # KeyError: unknown team
        if op == "kill":
            await sup.kill()
        elif op == "restart":
            await sup.restart()
        else:
            raise KeyError(op)
