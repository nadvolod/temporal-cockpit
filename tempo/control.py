"""The control panel's brain: run mode, Next, actions, Worker and settings."""
import asyncio
import itertools
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

import httpx
import psutil
from temporalio.api.common.v1 import WorkflowExecution
from temporalio.api.enums.v1 import (PendingActivityState, PendingNexusOperationState,
                                     PendingWorkflowTaskState, WorkflowExecutionStatus)
from temporalio.api.workflowservice.v1 import ResetStickyTaskQueueRequest
from temporalio.client import (Client, WorkflowQueryFailedError, WorkflowQueryRejectedError,
                               WorkflowUpdateFailedError, WorkflowUpdateRPCTimeoutOrCancelledError)
from temporalio.service import RPCError, RPCStatusCode

from tempo import knobs
from tempo.access import CLOUD, DEV_ONLY, Access, Refused
from tempo.gate import Gate
from tempo.hub import Hub
from tempo.industries import Industry, partner, search_attributes
from tempo.industries.demo import DemoSettings
from tempo.proxy import Traffic
from tempo.registry import DEFAULT_INDUSTRY, all_teams, load_industries
from tempo.steps import standalone_key
from tempo.tracker import Tracker

log = logging.getLogger(__name__)
BULK = 1000           # runs one "Place 1,000" click starts
BULK_STARTERS = 50    # start requests in flight at once
QUIET = 2.0           # seconds without a task before a bulk run counts as all asleep on its Timers
NOTHING = "Nothing to run. Start a Workflow."
# place action -> (the Workflow role it starts, the kind of sample run)
PLACE = {"place_order": ("main", "small"), "place_large_order": ("main", "large"),
         "place_resumable_order": ("resumable", "resumable"), "place_nexus_order": ("nexus", "small"),
         "place_timer_order": ("timer", "small"), "place_search_order": ("search", "small"),
         "place_heartbeat_order": ("heartbeat", "small")}
FOUND = 5  # how many matching ids a search shows
BULK_ROLES = ("main", "timer", "search")  # the Workflows a bulk run can start
# The Nexus access Lesson's actions: the only ones that run on Temporal Cloud (docs/adr/0003)
ACCESS = ("place_nexus_order", "call_from_outside", "allow_outside", "reset_allowlist", "query_status")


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


async def _scan_standalone(client, task_queue: str, also: Iterable[str], now, scan: "_Scan") -> None:
    """Standalone Activities on the task queue: no Workflow to describe, so each is described itself.
    `also` adds ids Visibility may not list yet, such as one started a moment ago."""
    try:
        ids = [a.activity_id async for a in client.list_activities(
            f'TaskQueue="{task_queue}" AND ExecutionStatus="Running"')]
    except RPCError:
        ids = []
    limit = asyncio.Semaphore(10)

    async def describe(aid: str):
        async with limit:
            try:
                return await client.get_activity_handle(aid).describe()
            except RPCError:
                return None

    for d in await asyncio.gather(*(describe(i) for i in dict.fromkeys([*ids, *also]))):
        if d is None or d.close_time is not None:
            continue
        if d.run_state == PendingActivityState.PENDING_ACTIVITY_STATE_SCHEDULED:
            at = d.next_attempt_schedule_time or d.schedule_time
            if at and at > now:
                scan.flags.add(("", "backoff"))
            else:
                scan.candidates.append((at or now, "activity"))
        else:
            scan.flags.add(("", "act_running"))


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
    also = list(also)
    now = datetime.now(timezone.utc)
    scan = _Scan()
    ids = list(dict.fromkeys([*await _running_on(client, task_queue), *also]))
    by_endpoint = {t.endpoint: t for t in teams}
    not_workflows = []
    for wid, d in zip(ids, await _describe_running_ids(client, ids)):
        if d is None:
            not_workflows.append(wid)
            continue
        _scan_tasks(d, now, "", scan)
        _scan_nexus(d, wid, by_endpoint, held, abandoned, scan)
    await _scan_standalone(client, task_queue, [i for i in not_workflows if i in also], now, scan)
    for t in teams:
        t_ids = list(dict.fromkeys([*await _running_on(t.client, t.task_queue), *t.also]))
        for wid, d in zip(t_ids, await _describe_running_ids(t.client, t_ids)):
            if d is None:
                continue
            _scan_tasks(d, now, t.prefix, scan)
            _scan_nexus(d, wid, by_endpoint, held, abandoned, scan)  # an Outside team calls the Partner's
        if not t.running:
            kept = [c for c in scan.candidates if not c[1].startswith(t.prefix)]
            if len(kept) != len(scan.candidates):
                scan.flags.add((t.prefix, "down"))
            scan.candidates = kept
    if scan.candidates:
        return min(scan.candidates)[1], ""
    return None, _reason(scan.flags, teams)


def new_phase() -> dict:
    """One phase of a bulk run (API calls, or Timers): what the Worker samples add up to."""
    return {"cpu_sum": 0.0, "n": 0, "rss_peak": 0.0, "activities": 0, "slots_free": 10**9, "slots": 0, "cached": 0}


_METRIC = re.compile(r'^(temporal_sticky_cache_size|temporal_worker_task_slots_(?:used|available))\{([^}]*)\} (\S+)$')


def worker_metrics(text: str) -> dict:
    """The Worker's Prometheus page -> Activities running, Activity slots free and in all, Workflows cached."""
    out = {"activities": 0, "slots_free": 0, "cached": 0}
    for line in text.splitlines():
        m = _METRIC.match(line)
        if not m:
            continue
        name, labels, value = m.group(1), m.group(2), int(float(m.group(3)))
        if name == "temporal_sticky_cache_size":
            out["cached"] += value
        elif 'worker_type="ActivityWorker"' in labels:
            out["activities" if name.endswith("used") else "slots_free"] += value
    out["slots"] = out["activities"] + out["slots_free"]
    return out


def _a(noun: str) -> str:
    return f"an {noun}" if noun[0] in "aeiou" else f"a {noun}"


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
    return NOTHING


class Controller:
    def __init__(self, gate: Gate, tracker: Tracker, hub: Hub, task_queue: str = "tempo",
                 temporal_ui: str = "http://localhost:8233", industries: Sequence[Industry] | None = None):
        self.gate, self.tracker, self.hub = gate, tracker, hub
        self.task_queue = task_queue
        self.temporal_ui = temporal_ui
        self.ui_embed_port: int | None = None  # where tempo/ui_proxy.py serves the Temporal UI to frame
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
        self._next = {"ready": False, "reason": NOTHING}
        self._query_out: str | None = None
        self._manual: dict | None = None  # how to send the last Query, Signal or Update yourself
        self._sticky_reset: asyncio.Future | None = None
        industries = load_industries() if industries is None else industries
        self.industries = {i.id: i for i in industries}
        self.industry = DEFAULT_INDUSTRY if DEFAULT_INDUSTRY in self.industries else next(iter(self.industries), "")
        self.teams = all_teams(industries)
        self.team_supervisors: dict = {}
        self.team_clients: dict[str, Client] = {}
        self.team_running: dict[str, bool] = {t.id: False for t in self.teams}
        self.bulk: dict | None = None  # the latest bulk run, counted from Visibility
        self._bulk_task: asyncio.Task | None = None
        self._publish_handle: asyncio.TimerHandle | None = None
        self.usage: dict | None = None    # the Worker process's CPU and RAM, sampled once a second
        self.metrics_url: str | None = None  # where the Worker publishes its metrics (Prometheus)
        self._proc: psutil.Process | None = None
        self.worker_cache: int | None = None  # the Workflow cache size the running Worker started with
        # The latest bulk run's Worker usage, split by what its runs were doing (the Timers Lesson)
        self.phases: dict | None = None
        self._api_names = {i.names["api"] for i in industries if "api" in i.names}
        self._open_calls = 0        # API calls the Worker is holding open right now
        self._calls_done = 0        # API calls finished since the bulk run started
        self._after_timer = False   # has any run moved past its Timer?
        self._last_task = 0.0       # when the Worker was last handed a task (monotonic)
        self.access = Access(self)  # the Nexus access Lesson's Temporal Service and Endpoint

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
            try:
                await search_attributes.ensure(client, list(self.industries.values()))
            except Exception:
                log.exception("could not register the custom Search Attributes")
            await self._start_partner()
            await self.access.refresh()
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
            industry=self.industry,
            mode=self.mode,
            temporal_ok=self.temporal_ok,
            temporal_ui=self.temporal_ui,
            temporal_ui_embed_port=self.ui_embed_port,
            worker_running=self.worker_running,
            worker_usage=self.usage,
            worker_cache=self.worker_cache,
            phases=self._phases_json(),
            workers={"main": self.worker_running, **self.team_running, "cloud": self.access.running},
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
            access=self.access.state(),
        )

    def on_traffic(self, t: Traffic) -> None:
        self.tracker.on_traffic(t)
        if t.phase == "task":
            self._last_task = time.monotonic()
        if t.lane != "activity" or t.activity is None:
            return
        if t.activity in self._api_names:
            if t.phase == "task":
                self._open_calls += 1
            elif t.outcome:
                self._open_calls = max(0, self._open_calls - 1)
                self._calls_done += t.outcome == "completed"
        elif t.phase == "task" and self._calls_done:
            self._after_timer = True  # an Activity after the Timer: the Timers have started firing

    def on_worker(self, running: bool) -> None:
        self.worker_running = running
        # a new Worker reads the settings as it starts (tempo/worker.py), so this is the cache it gets
        self.worker_cache = int(self.settings["workflow_cache_size"]) if running else None
        self._proc, self.usage = None, None
        self._open_calls = 0  # a killed Worker drops the calls it held
        if not running and self.client:
            self._sticky_reset = asyncio.ensure_future(self._reset_sticky())
        self.publish()

    async def _setup_team(self, team) -> None:
        """Create the team's Namespace and Endpoint. Its Worker runs only while its Industry is shown."""
        try:
            await partner.ensure(self.client, team)
            self.team_clients[team.id] = Client(self.client.service_client, namespace=team.namespace)
            self.tracker.clients[team.namespace] = self.team_clients[team.id]
        except Exception:
            log.exception("could not set up the %s team", team.id)

    async def _start_partner(self) -> None:
        """Run the shown Industry's Partner and Outside teams' Workers, and stop the others."""
        shown = {t.id for t in (self.ind.team, self.ind.outside) if t} if self.industries else set()
        for team_id, sup in self.team_supervisors.items():
            try:
                if team_id in shown and team_id in self.team_clients and not sup.running:
                    await sup.start()
                elif team_id not in shown and sup.running:
                    await sup.kill()
            except Exception:
                log.exception("could not start or stop the %s Worker", team_id)

    @property
    def ind(self) -> Industry:
        return self.industries[self.industry]

    async def set_industry(self, industry_id: str) -> None:
        """Tell every Lesson in another Industry. Runs on the page are dropped; their Workflows finish."""
        if industry_id not in self.industries:
            raise ValueError(industry_id)
        if industry_id == self.industry:
            return
        self.industry = industry_id
        self._query_out = self._manual = None
        self.tracker.clear()
        self.publish()  # show the new Industry now; its partner Worker takes a moment to start
        if self.client:
            await self._start_partner()
            await self.access.refresh()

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
        lane, reason = await next_lane(self.client, self.task_queue, self._pending_messages,
                                       self.tracker.active_ids(), self._team_checks(), held, abandoned)
        if reason == "Waiting for a Signal." and self._on_timer():
            reason = "Waiting for a Timer to fire."
        return lane, reason

    def _on_timer(self) -> bool:
        """Is a shown run sleeping on a Timer? Temporal's description doesn't list pending Timers."""
        return any(v.status == "running" and v.steps.get("timer") and v.steps["timer"].status == "waiting"
                   for v in self.tracker.orders.values())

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

    # --- Worker usage -------------------------------------------------------
    async def usage_loop(self, interval: float = 1.0) -> None:
        """Sample the Worker once a second: its process's CPU and RAM, and its own metrics."""
        async with httpx.AsyncClient(timeout=interval) as http:
            while True:
                metrics = None
                if self.metrics_url and self.worker_running:
                    try:
                        metrics = worker_metrics((await http.get(self.metrics_url)).text)
                    except httpx.HTTPError:
                        pass  # still starting, or just killed
                self.sample_usage(metrics)
                await asyncio.sleep(interval)

    def sample_usage(self, metrics: dict | None = None) -> None:
        pid = self.supervisor.pid if self.supervisor else None
        try:
            if pid is None:
                self._proc, usage = None, None
            else:
                if self._proc is None or self._proc.pid != pid:
                    self._proc = psutil.Process(pid)
                    self._proc.cpu_percent(None)  # the first reading only starts the clock
                with self._proc.oneshot():
                    usage = {"cpu": round(self._proc.cpu_percent(None), 1),
                             "rss_mb": round(self._proc.memory_info().rss / 2**20, 1), **(metrics or {})}
        except psutil.Error:
            self._proc, usage = None, None  # it exited between the check and the reading
        if usage and self.phases is not None:
            phase = self._phase()
            if phase:
                p = self.phases[phase]
                p["cpu_sum"], p["n"] = p["cpu_sum"] + usage["cpu"], p["n"] + 1
                p["rss_peak"] = max(p["rss_peak"], usage["rss_mb"])
                if "activities" in usage:
                    p["activities"] = max(p["activities"], usage["activities"])
                    p["slots_free"] = min(p["slots_free"], usage["slots_free"])
                    p["slots"], p["cached"] = usage["slots"], max(p["cached"], usage["cached"])
        if usage != self.usage:
            self.usage = usage
            self.publish_soon()

    def _phase(self) -> str | None:
        """What the bulk run's Workflows are doing: holding API calls open, or all on their Timers.
        "timers" counts once the Worker has had no task for QUIET seconds after the last API call
        (every run is asleep), until the first Timer fires."""
        b = self.bulk
        if not b or b["started"] < b["total"]:
            return None
        if self._open_calls:
            return "activities"
        if (self._calls_done and not self._after_timer and b["running"]
                and time.monotonic() - self._last_task >= QUIET):
            return "timers"
        return None

    def _phases_json(self) -> dict | None:
        if self.phases is None:
            return None
        def one(p: dict) -> dict:
            out = {"cpu": round(p["cpu_sum"] / p["n"], 1), "rss_mb": p["rss_peak"], "seconds": p["n"]}
            if p["slots"]:  # the Worker's metrics answered
                out.update(activities=p["activities"], slots_free=p["slots_free"], slots=p["slots"],
                           cached=p["cached"])
            return out
        return {k: one(p) if p["n"] else None for k, p in self.phases.items()}

    # --- run mode ---------------------------------------------------------
    async def set_mode(self, mode: str) -> None:
        if mode not in ("auto", "slow", "step"):
            raise ValueError(mode)
        if mode != "auto" and self.access.service == CLOUD:
            raise Refused(DEV_ONLY)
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
    async def action(self, name: str, order_id: str | None = None, role: str | None = None,
                     query: str | None = None) -> dict:
        if not self.client:
            return {"error": "Temporal is not running."}
        ind = self.ind
        if self.access.service == CLOUD and name not in ACCESS:
            return {"error": "That runs on the Dev server: switch the Temporal Service back first."}
        try:
            if name == "call_from_outside":
                return await self._call_from_outside()
            if name in ("allow_outside", "reset_allowlist"):
                await self.access.set_callers(name == "allow_outside")
                if self.access.error:
                    return {"error": self.access.error}
                return {"endpoint": self.access.endpoint}
        except Refused as err:
            return {"error": str(err)}
        if name in PLACE:
            role, kind = PLACE[name]
            demo = self._demo()
            run = ind.sample(kind, f"{ind.noun}-{next(self._seq)}", demo)
            client, namespace = self.access.target("orders") if name == "place_nexus_order" else (self.client, "default")
            await self.tracker.place(client, run, demo, self.task_queue, ind.workflow(role), ind.steppers[role],
                                     namespace=namespace, service=self.access.service)
            return {"order_id": run.id}
        if name == "place_bulk_orders":
            return self._place_bulk(role or "main")
        if name == "place_standalone":
            demo = self._demo()
            run = ind.sample("small", f"{ind.noun}-{next(self._seq)}", demo)
            await self.tracker.place_activity(self.client, run, demo, self.task_queue, ind.standalone,
                                              ind.standalone_stepper(), standalone_key(ind.id))
            return {"order_id": run.id}
        if name == "find_runs":
            return await self._find((query or "").strip() or ind.finds[0])
        if name == "approve":
            target = order_id or self._waiting_for("approval")
            if not target:
                return {"error": f"No {ind.noun} is waiting for approval."}
            await self.client.get_workflow_handle(target).signal("approve")
            self._sent(f"{target}: Signal approve sent", manual("signal", target, "approve"))
            return {"order_id": target}
        if name == "retry_with_correction":
            target = order_id or self._waiting_for("correction")
            if not target:
                return {"error": f"No {ind.noun} is waiting for a correction."}
            await self.client.get_workflow_handle(target).signal("retry_with_correction", ind.fixed)
            self._sent(f"{target}: Signal retry_with_correction sent",
                       manual("signal", target, "retry_with_correction", ind.fixed))
            return {"order_id": target, "fixed": ind.fixed}
        if name == "cancel_order":
            target = order_id or next((k for k in reversed(self.tracker.active_ids())), None)
            if not target:
                return {"error": f"No {ind.noun} is running."}
            await self.client.get_workflow_handle(target).cancel()
            self._sent(f"{target}: cancel requested", {
                "workflow_id": target, "cli": f"temporal workflow cancel --workflow-id {target}",
                "where": "More Actions › Cancel", "fields": []})
            return {"order_id": target}
        if name in ("send_update", "query_status"):
            target = order_id or next(reversed(self.tracker.orders), None)
            if not target:
                return {"error": f"Place {_a(ind.noun)} first."}
            if name == "query_status":
                return await self._query(target)
            view = self.tracker.orders.get(target)
            return await self._update(target, ind.names["update"], ind.update_arg(view.total if view else 0))
        raise KeyError(name)

    async def _call_from_outside(self) -> dict:
        """The Outside team calls the Partner team's Endpoint, from its own Namespace."""
        outside = self.ind.outside
        if outside is None:
            return {"error": f"{self.ind.label} has no Outside team."}
        client, namespace = self.access.target("outside")
        demo = self._demo()
        run = self.ind.sample("small", f"{outside.id}-{next(self._seq)}", demo)
        workflow = outside.workflows[0]
        await self.tracker.place(client, run, demo, outside.task_queue, workflow, outside.steppers[workflow.__name__],
                                 namespace=namespace, service=self.access.service)
        return {"order_id": run.id}

    async def _find(self, query: str) -> dict:
        """Ask Visibility for the runs a query matches: the count, and the first few ids."""
        ind = self.ind
        try:
            count = (await self.client.count_workflows(query)).count
            ids = [w.id async for w in self.client.list_workflows(query, limit=FOUND)]
        except RPCError as err:
            return {"error": f"Visibility can't run that query: {err.message}"}
        noun = ind.noun if count == 1 else ind.plural
        shown = ", ".join(ids) + (", …" if count > len(ids) else "")
        self._sent(f"{count:,} {noun} match {query}" + (f": {shown}" if ids else ""), {
            "query": query, "cli": f"temporal workflow list --query '{query}'",
            "where": "Workflows › the search box", "fields": [["Query", query]]})
        return {"query": query, "count": count, "ids": ids}

    def _demo(self) -> DemoSettings:
        return DemoSettings(max_attempts=int(self.settings["max_attempts"]),
                            approval_threshold=int(self.settings["approval_threshold"]),
                            timer_seconds=int(self.settings["timer_seconds"]),
                            heartbeats=bool(self.settings["heartbeats"]))

    def _sent(self, out: str, how: dict) -> None:
        self._query_out, self._manual = out, how
        self.publish()

    def _waiting_for(self, what: str) -> str | None:
        return next((v.id for v in self.tracker.orders.values()
                     if v.status == "waiting" and v.awaiting == what), None)

    # --- bulk run ---------------------------------------------------------
    def _place_bulk(self, role: str = "main") -> dict:
        """Start BULK runs in the background. The page shows them as one progress bar:
        following each one's Event History, as a placed run does, would swamp it."""
        if role not in BULK_ROLES:
            return {"error": f"A bulk run can't start the {role} Workflow."}
        if self.access.service == CLOUD:
            return {"error": "A bulk run would cost Actions on your Cloud account: it runs on the Dev server only."}
        if self.mode != "auto":
            return {"error": f"Switch to Auto to place 1,000 {self.ind.plural}."}
        if self._bulk_task and not self._bulk_task.done():
            return {"error": f"Still starting the last 1,000 {self.ind.plural}."}
        prefix = f"bulk-{next(self._seq)}-"
        self.bulk = {"prefix": prefix, "total": BULK, "started": 0, "running": 0, "completed": 0, "failed": 0}
        self.phases = {k: new_phase() for k in ("activities", "timers")}
        self._calls_done, self._after_timer = 0, False
        self._bulk_task = asyncio.create_task(self._start_bulk(prefix, role))
        self.publish()
        return {"bulk": prefix, "total": BULK}

    async def _start_bulk(self, prefix: str, role: str = "main") -> None:
        demo = self._demo()
        ind = self.ind
        limit = asyncio.Semaphore(BULK_STARTERS)
        bulk = self.bulk

        async def start(i: int) -> None:
            run = ind.sample("small", f"{prefix}{i:04d}", demo)
            async with limit:
                try:
                    await self.client.start_workflow(ind.workflow(role).run, args=[run, demo],
                                                     id=run.id, task_queue=self.task_queue)
                except RPCError:
                    log.exception("could not start bulk run %s", run.id)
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
            status = await self._client_of(order_id).get_workflow_handle(order_id).query(
                "get_status", result_type=str, rpc_timeout=timeout)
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

    def _client_of(self, order_id: str):
        """The client on the Namespace, and Temporal Service, a shown run lives in."""
        view = self.tracker.orders.get(order_id)
        if view is None or (view.namespace == "default" and view.service != CLOUD):
            return self.client
        if view.service == CLOUD:
            return next((c for c in self.access.clients.values() if c.namespace == view.namespace), self.client)
        return self.tracker.clients.get(view.namespace, self.client)

    async def _update(self, order_id: str, update: str, arg) -> dict:
        """Unlike a Query, an accepted Update is written to the history; a rejected one is not."""
        self._pending_messages += 1
        self._manual = manual("update", order_id, update, arg)
        call = f"{order_id}.{update}({json.dumps(arg)})"
        timeout = timedelta(seconds=5 if self.mode == "auto" else 60)
        if self.mode == "step":
            self._query_out = f"{call} is waiting for the Worker. Press Next."
            await self._refresh_next()
            self.publish()
        try:
            total = await self.client.get_workflow_handle(order_id).execute_update(
                update, arg, result_type=int, rpc_timeout=timeout)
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
        if team == "cloud":  # the Nexus access Lesson's Temporal Cloud Workers
            sup = self.access.supervisor
            if sup is None:
                raise KeyError(team)
        else:
            sup = self.supervisor if team is None else self.team_supervisors[team]  # KeyError: unknown team
        if op == "kill":
            await sup.kill()
        elif op == "restart":
            await sup.restart()
        else:
            raise KeyError(op)
