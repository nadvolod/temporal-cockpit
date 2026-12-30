"""gRPC pass-through between the Worker and Temporal.

Every WorkflowService call is forwarded as raw bytes. Poll requests for our task
queue go through the Gate first, so the control panel can pace execution without
any task timeout starting. Calls are reported as Traffic events.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from typing import Callable

import grpc
from temporalio.api.enums.v1 import CommandType, TaskQueueKind
from temporalio.api.workflowservice.v1 import request_response_pb2 as rr

from tempo.gate import LANE_OF, Gate

log = logging.getLogger(__name__)

SERVICE = "/temporal.api.workflowservice.v1.WorkflowService/"
POLL_WF = SERVICE + "PollWorkflowTaskQueue"
POLL_ACT = SERVICE + "PollActivityTaskQueue"
ACT_DONE = SERVICE + "RespondActivityTaskCompleted"
ACT_FAILED = SERVICE + "RespondActivityTaskFailed"
WF_DONE = SERVICE + "RespondWorkflowTaskCompleted"
WF_FAILED = SERVICE + "RespondWorkflowTaskFailed"
ACT_CANCELED = SERVICE + "RespondActivityTaskCanceled"
POLL_NEXUS = SERVICE + "PollNexusTaskQueue"
NEXUS_DONE = SERVICE + "RespondNexusTaskCompleted"
NEXUS_FAILED = SERVICE + "RespondNexusTaskFailed"
HEARTBEAT = SERVICE + "RecordActivityTaskHeartbeat"
_GONE_AWARE = {HEARTBEAT, SERVICE + "RespondActivityTaskCompleted", SERVICE + "RespondActivityTaskFailed",
               SERVICE + "RespondActivityTaskCanceled"}
GONE = "the run had already ended"
_CALLER = re.compile(r"/workflows/([^/?]+)/")
_MAX = 128 * 1024 * 1024
_MAX_TASKS = 2000  # handed-out tasks remembered until the Worker reports on them
_OPTIONS = [("grpc.max_receive_message_length", _MAX), ("grpc.max_send_message_length", _MAX)]


@dataclass
class Traffic:
    phase: str
    lane: str | None = None
    sticky: bool = False
    workflow_id: str | None = None
    activity: str | None = None
    attempt: int | None = None
    outcome: str | None = None
    commands: list[str] = field(default_factory=list)
    messages: int = 0          # protocol messages, e.g. an Update's acceptance and result
    failure: str | None = None
    stack_trace: str | None = None
    non_retryable: bool = False
    details: str | None = None   # an Activity's heartbeat details: on a heartbeat, or on the task a retry gets
    team: str = "main"
    at: float = field(default_factory=time.time)

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class _Task:
    workflow_id: str
    activity: str | None
    attempt: int
    lane: str = ""
    at: float = 0.0          # when a Nexus task was handed out (Proxy clock)


def _details(payloads) -> str | None:
    """The first heartbeat detail, as text: 3, not its JSON payload. None when there are none."""
    if not payloads.payloads:
        return None
    data = payloads.payloads[0].data
    try:
        return str(json.loads(data))
    except ValueError:
        return data.decode("utf-8", "replace")


def _caller_id(msg: rr.PollNexusTaskQueueResponse) -> str:
    """The calling Workflow's id, from the link Temporal attaches to the Operation."""
    for link in msg.request.start_operation.links:
        found = _CALLER.search(link.url)
        if found:
            return urllib.parse.unquote(found.group(1))
    return ""


def _team(lane: str | None) -> str:
    return lane.split(":", 1)[0] if lane and ":" in lane else "main"


# Temporal re-sends a Nexus task its Worker never answered after the request timeout
# (about 10s on the dev server); this adds a margin.
NEXUS_REDELIVERY = 12.0

# The frontend refuses a long poll whose deadline is 2s or less with FAILED_PRECONDITION
# "Context timeout is too short.", and the SDK treats that as fatal: the Worker shuts
# down (docs/spike-findings.md). A poll is never forwarded with less than this plus
# DEADLINE_MARGIN left; it is answered empty instead and the Worker simply polls again.
SERVER_POLL_FLOOR = 2.0
DEADLINE_MARGIN = 0.5
_TOO_SHORT = "context timeout is too short"


class Proxy:
    def __init__(self, upstream: str, queues: str | dict[tuple[str, str], str], gate: Gate,
                 on_traffic: Callable[[Traffic], None] = lambda t: None,
                 clock: Callable[[], float] = time.time):
        self._clock = clock
        self.upstream = upstream
        # (namespace, task queue) -> kind prefix. A plain queue name matches in any namespace.
        self.queues = {(None, queues): ""} if isinstance(queues, str) else dict(queues)
        self.gate = gate
        self._lane_of = getattr(gate, "lane_of", LANE_OF)
        self._abandoned_nexus: dict[str, float] = {}
        self.on_traffic = on_traffic
        self.port: int | None = None
        self._tasks: dict[bytes, _Task] = {}
        self._server: grpc.aio.Server | None = None
        self._channel: grpc.aio.Channel | None = None
        self._abandoned: set[asyncio.Task] = set()
        # Ungated polls waiting upstream, by call: (lane, sticky). recall() cancels them.
        self._polls: dict[grpc.aio.UnaryUnaryCall, tuple[str, bool]] = {}
        # Gated Workflow polls in flight. One Next admits a normal and a sticky poll;
        # once one takes a task, the other is cancelled so it can't take the next.
        self._gated_wf: dict[grpc.aio.UnaryUnaryCall, tuple[str, bool]] = {}
        self._recalled: set[grpc.aio.UnaryUnaryCall] = set()

    async def start(self, port: int = 0) -> int:
        self._channel = grpc.aio.insecure_channel(self.upstream, options=_OPTIONS)
        self._server = grpc.aio.server(options=_OPTIONS)
        self._server.add_generic_rpc_handlers((_Handler(self),))
        self.port = self._server.add_insecure_port(f"127.0.0.1:{port}")
        await self._server.start()
        return self.port

    async def stop(self) -> None:
        if self._server is not None:
            await self._server.stop(grace=None)
            self._server = None
        if self._channel is not None:
            await self._channel.close()
            self._channel = None

    async def recall(self) -> int:
        """Cancel the ungated polls waiting upstream, so the Worker polls again and
        the Gate holds those polls under the current mode. Returns how many.
        Call gate.set_mode() first, then recall(), or the new polls go out ungated."""
        return self._cancel(self._polls)

    def _cancel(self, polls: dict) -> int:
        count = 0
        for call, (lane, sticky) in list(polls.items()):
            # cancel() is False when the response has arrived, which may be a task:
            # that call is left alone so the task still reaches the Worker.
            if not call.cancel():
                continue
            self._recalled.add(call)
            count += 1
            self._emit(Traffic("recalled", lane, sticky))
        return count

    async def forward(self, method: str, request: bytes, context: grpc.aio.ServicerContext) -> bytes:
        metadata = tuple((m.key, m.value) for m in context.invocation_metadata()
                         if not m.key.startswith((":", "grpc-")))
        remaining = context.time_remaining()
        kind = self._kind(method, request)
        if kind is None:
            response = await self._call(method, request, remaining, metadata, context, gated=False)
            if method == HEARTBEAT:
                self._on_heartbeat(request, response)
            else:
                self._on_respond(method, request)
            return response

        lane = self._lane_of[kind]
        sticky = kind.endswith("wf-sticky")
        self._emit(Traffic("poll", lane, sticky))
        started = time.monotonic()
        limit = self._hold_limit(remaining)
        while True:
            admitted, override = await self._admit(kind, limit)
            if not admitted:
                return b""  # an empty poll response; the SDK simply polls again
            # An Auto admit can resume after a switch to Step or Slow motion, so the
            # poll must be held again. No await from here until _call registers it.
            if override is None and kind in self.gate.hold_kinds and self.gate.mode != "auto":
                remaining = context.time_remaining()
                limit = self._hold_limit(remaining)
                continue
            break
        gated = override is not None
        if time.monotonic() - started > 0.05:
            self._emit(Traffic("released", lane, sticky))
        # The hold may have taken most of the Worker's deadline, so read it again.
        remaining = context.time_remaining()
        timeout = remaining if not gated else (override if remaining is None else min(override, remaining))
        try:
            if remaining is not None and remaining < SERVER_POLL_FLOOR + DEADLINE_MARGIN:
                return b""  # the server would refuse it as too short, and the Worker would die
            response = await self._call(method, request, timeout, metadata, context, gated, (lane, sticky))
        finally:
            await self.gate.finished(kind, gated)
        if response is None:
            return b""  # recalled: an empty poll response, so the Worker polls again
        await self._on_poll_response(method, lane, sticky, response, gated)
        return response

    def _hold_limit(self, remaining: float | None) -> float | None:
        """How long a poll may wait for the Gate: it gives up while enough of the
        Worker's deadline is left to forward it with a full release deadline."""
        if remaining is None:
            return None
        keep = getattr(self.gate, "release_deadline", SERVER_POLL_FLOOR) + DEADLINE_MARGIN
        return max(remaining - keep, 0.1)

    async def _admit(self, kind: str, limit: float | None) -> tuple[bool, float | None]:
        """Wait up to `limit` for the Gate. Returns (admitted, deadline override)."""
        admit = asyncio.ensure_future(self.gate.admit(kind))
        try:
            done, _ = await asyncio.wait({admit}, timeout=limit)
        except asyncio.CancelledError:
            self._abandon(kind, admit)
            raise
        if not done:
            self._abandon(kind, admit)
            return False, None
        return True, admit.result()

    def _abandon(self, kind: str, admit: asyncio.Task) -> None:
        # The admit may still win the race with its cancellation; a slot it took
        # must be given back or the lane stays blocked.
        admit.cancel()
        self._abandoned.add(admit)

        def give_back(task: asyncio.Task) -> None:
            self._abandoned.discard(task)
            if task.cancelled() or task.exception() is not None or task.result() is None:
                return
            finisher = asyncio.ensure_future(self.gate.finished(kind, True))
            self._abandoned.add(finisher)
            finisher.add_done_callback(self._abandoned.discard)

        admit.add_done_callback(give_back)

    def _kind(self, method: str, request: bytes) -> str | None:
        if method == POLL_ACT:
            msg = rr.PollActivityTaskQueueRequest.FromString(request)
            kind = self._prefixed(msg.namespace, msg.task_queue.name, "act")
        elif method == POLL_WF:
            msg = rr.PollWorkflowTaskQueueRequest.FromString(request)
            if msg.task_queue.kind == TaskQueueKind.TASK_QUEUE_KIND_STICKY:
                kind = self._prefixed(msg.namespace, msg.task_queue.normal_name, "wf-sticky")
            else:
                kind = self._prefixed(msg.namespace, msg.task_queue.name, "wf")
        elif method == POLL_NEXUS:
            msg = rr.PollNexusTaskQueueRequest.FromString(request)
            kind = self._prefixed(msg.namespace, msg.task_queue.name, "nexus")
        else:
            return None
        return kind if kind in self._lane_of else None  # a kind with no lane goes straight through

    def _prefixed(self, namespace: str, queue: str, kind: str) -> str | None:
        prefix = self.queues.get((namespace, queue))
        if prefix is None:
            prefix = self.queues.get((None, queue))  # a plain queue name: any namespace
        return None if prefix is None else prefix + kind

    async def _call(self, method, request, timeout, metadata, context, gated,
                    poll: tuple[str, bool] | None = None) -> bytes | None:
        """Forward one call. Returns None if it was cancelled by recall() or by its
        gated sibling taking a task."""
        # No serializers: bytes in, bytes out.
        call = self._channel.unary_unary(method)(request, timeout=timeout, metadata=metadata)
        if poll is not None and not gated:
            self._polls[call] = poll
        elif poll is not None and poll[0].endswith("workflow"):
            self._gated_wf[call] = poll
        try:
            return await call
        except asyncio.CancelledError:
            # Only a recall is answered with an empty response. If this handler
            # itself is being cancelled (the Worker went away), let that through.
            if call in self._recalled and not asyncio.current_task().cancelling():
                return None
            raise
        except grpc.aio.AioRpcError as err:
            if err.code() == grpc.StatusCode.NOT_FOUND and method in _GONE_AWARE:
                self._on_gone(method, request)  # the run had already ended
            if gated and err.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
                return b""
            if (poll is not None and err.code() == grpc.StatusCode.FAILED_PRECONDITION
                    and _TOO_SHORT in (err.details() or "").lower()):
                log.warning("poll refused as too short (%s); answered empty", err.details())
                return b""  # fatal to the Worker if passed on; an empty poll is harmless
            await context.abort(err.code(), err.details() or "", tuple(err.trailing_metadata() or ()))
        finally:
            self._polls.pop(call, None)
            self._gated_wf.pop(call, None)
            self._recalled.discard(call)

    async def _on_poll_response(self, method, lane, sticky, response: bytes, gated: bool = False) -> None:
        if method == POLL_ACT:
            msg = rr.PollActivityTaskQueueResponse.FromString(response)
            # a Standalone Activity has no Workflow: it goes by its own Activity ID
            info = _Task(msg.workflow_execution.workflow_id or msg.activity_id, msg.activity_type.name, msg.attempt, lane)
        elif method == POLL_NEXUS:
            msg = rr.PollNexusTaskQueueResponse.FromString(response)
            op = msg.request.start_operation
            info = _Task(_caller_id(msg), f"{op.service}.{op.operation}", 0, lane)
        else:
            msg = rr.PollWorkflowTaskQueueResponse.FromString(response)
            info = _Task(msg.workflow_execution.workflow_id, "query" if msg.HasField("query") else None,
                         msg.attempt, lane)
        if not msg.task_token:
            self._emit(Traffic("empty", lane, sticky))
            return
        if gated and lane.endswith("workflow"):
            # this Next is used up: cancel the same team's sibling poll only
            self._cancel({c: p for c, p in self._gated_wf.items() if p[0] == lane})
        self._remember(msg.task_token, info)
        await self.gate.delivered()
        event = Traffic("task", lane, sticky, info.workflow_id, info.activity, info.attempt)
        if method == POLL_ACT:
            event.details = _details(msg.heartbeat_details)  # where a retry resumes
        self._emit(event)

    def _remember(self, token: bytes, info: _Task) -> None:
        while len(self._tasks) >= _MAX_TASKS:
            del self._tasks[next(iter(self._tasks))]  # oldest first
        self._tasks[token] = info
        if info.lane.endswith("nexus"):
            info.at = self._clock()
            self._abandoned_nexus.pop(info.workflow_id, None)  # handed out again

    def _on_respond(self, method: str, request: bytes, gone: bool = False) -> None:
        parsers = {ACT_DONE: rr.RespondActivityTaskCompletedRequest,
                   ACT_FAILED: rr.RespondActivityTaskFailedRequest,
                   ACT_CANCELED: rr.RespondActivityTaskCanceledRequest,
                   WF_DONE: rr.RespondWorkflowTaskCompletedRequest,
                   WF_FAILED: rr.RespondWorkflowTaskFailedRequest,
                   NEXUS_DONE: rr.RespondNexusTaskCompletedRequest,
                   NEXUS_FAILED: rr.RespondNexusTaskFailedRequest}
        if method not in parsers:
            return
        msg = parsers[method].FromString(request)
        info = self._tasks.pop(msg.task_token, None)
        if info is None:
            return
        lane = info.lane or ("workflow" if method in (WF_DONE, WF_FAILED) else "activity")
        event = Traffic("reported", lane, False, info.workflow_id, info.activity, info.attempt)
        if gone:
            event.outcome, event.failure = {ACT_DONE: "completed", ACT_CANCELED: "canceled"}.get(method, "failed"), GONE
        elif method in (ACT_DONE, NEXUS_DONE):
            event.outcome = "completed"
        elif method == NEXUS_FAILED:
            event.outcome = "failed"
            event.failure = msg.failure.message if msg.HasField("failure") else msg.error.failure.message
        elif method in (ACT_FAILED, WF_FAILED):
            event.outcome = "failed"
            event.failure = msg.failure.message
            event.stack_trace = msg.failure.stack_trace
            event.non_retryable = msg.failure.application_failure_info.non_retryable
        elif method == ACT_CANCELED:
            event.outcome = "canceled"
        else:
            event.outcome = "commands"
            event.commands = [CommandType.Name(c.command_type) for c in msg.commands]
            event.messages = len(msg.messages)
        self._emit(event)

    def _on_gone(self, method: str, request: bytes) -> None:
        """Temporal answered NotFound: the run ended while the Activity still ran. A heartbeat refused this
        way cancels the Activity, as a cancel would; a late result is thrown away."""
        if method == HEARTBEAT:
            msg = rr.RecordActivityTaskHeartbeatRequest.FromString(request)
            info = self._tasks.get(msg.task_token)
            if info is not None:
                self._emit(Traffic("heartbeat", info.lane or "activity", False, info.workflow_id, info.activity,
                                   info.attempt, outcome="cancel_requested", failure=GONE,
                                   details=_details(msg.details)))
            return
        self._on_respond(method, request, gone=True)

    def _on_heartbeat(self, request: bytes, response: bytes | None) -> None:
        """An Activity says it is alive, and how far it got. Temporal's reply says whether it was cancelled."""
        if response is None:
            return  # an empty reply is a real one: no cancel
        msg = rr.RecordActivityTaskHeartbeatRequest.FromString(request)
        info = self._tasks.get(msg.task_token)  # still running: the task stays remembered
        if info is None:
            return
        reply = rr.RecordActivityTaskHeartbeatResponse.FromString(response)
        self._emit(Traffic("heartbeat", info.lane or "activity", False, info.workflow_id, info.activity, info.attempt,
                           outcome="cancel_requested" if reply.cancel_requested else "ok",
                           details=_details(msg.details)))

    def outstanding_nexus(self) -> set[str]:
        """Orders whose Nexus task a Worker holds right now."""
        now = self._clock()
        return {t.workflow_id for t in self._tasks.values()
                if t.lane.endswith("nexus") and now - t.at <= NEXUS_REDELIVERY}

    def abandoned_nexus(self) -> dict[str, float]:
        """Orders whose Nexus task a dead Worker held, until Temporal will have re-sent it."""
        now = self._clock()
        for order_id in [o for o, at in self._abandoned_nexus.items() if now - at > NEXUS_REDELIVERY]:
            del self._abandoned_nexus[order_id]
        return dict(self._abandoned_nexus)

    def abandon_nexus(self, team: str) -> None:
        """The team's Worker died: Temporal re-sends its Nexus tasks only after their request timeout."""
        for token, t in list(self._tasks.items()):
            if t.lane == f"{team}:nexus":
                del self._tasks[token]
                self._abandoned_nexus[t.workflow_id] = self._clock()

    def _emit(self, event: Traffic) -> None:
        event.team = _team(event.lane)
        try:
            self.on_traffic(event)
        except Exception:
            log.exception("traffic listener failed")


class _Handler(grpc.GenericRpcHandler):
    def __init__(self, proxy: Proxy):
        self._proxy = proxy

    def service(self, details):
        method = details.method

        async def handle(request: bytes, context):
            return await self._proxy.forward(method, request, context)

        return grpc.unary_unary_rpc_method_handler(handle)
