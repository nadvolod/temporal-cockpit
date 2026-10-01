"""gRPC pass-through between the Worker and Temporal.

Every WorkflowService call is forwarded as raw bytes. Poll requests for our task
queue go through the Gate first, so the control panel can pace execution without
any task timeout starting. Calls are reported as Traffic events.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, dataclass, field
from typing import Callable

import grpc
from temporalio.api.enums.v1 import CommandType, TaskQueueKind
from temporalio.api.workflowservice.v1 import request_response_pb2 as rr

from cockpit.gate import Gate

log = logging.getLogger(__name__)

SERVICE = "/temporal.api.workflowservice.v1.WorkflowService/"
POLL_WF = SERVICE + "PollWorkflowTaskQueue"
POLL_ACT = SERVICE + "PollActivityTaskQueue"
ACT_DONE = SERVICE + "RespondActivityTaskCompleted"
ACT_FAILED = SERVICE + "RespondActivityTaskFailed"
WF_DONE = SERVICE + "RespondWorkflowTaskCompleted"
_MAX = 128 * 1024 * 1024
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
    failure: str | None = None
    stack_trace: str | None = None
    non_retryable: bool = False
    at: float = field(default_factory=time.time)

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class _Task:
    workflow_id: str
    activity: str | None
    attempt: int


class Proxy:
    def __init__(self, upstream: str, task_queue: str, gate: Gate,
                 on_traffic: Callable[[Traffic], None] = lambda t: None):
        self.upstream = upstream
        self.task_queue = task_queue
        self.gate = gate
        self.on_traffic = on_traffic
        self.port: int | None = None
        self._tasks: dict[bytes, _Task] = {}

    async def start(self, port: int = 0) -> int:
        self._channel = grpc.aio.insecure_channel(self.upstream, options=_OPTIONS)
        self._server = grpc.aio.server(options=_OPTIONS)
        self._server.add_generic_rpc_handlers((_Handler(self),))
        self.port = self._server.add_insecure_port(f"127.0.0.1:{port}")
        await self._server.start()
        return self.port

    async def stop(self) -> None:
        await self._server.stop(grace=None)
        await self._channel.close()

    async def forward(self, method: str, request: bytes, context: grpc.aio.ServicerContext) -> bytes:
        metadata = tuple((m.key, m.value) for m in context.invocation_metadata()
                         if not m.key.startswith((":", "grpc-")))
        remaining = context.time_remaining()
        kind = self._kind(method, request)
        if kind is None:
            response = await self._call(method, request, remaining, metadata, context, gated=False)
            self._on_respond(method, request)
            return response

        lane = "activity" if kind == "act" else "workflow"
        sticky = kind == "wf-sticky"
        self._emit(Traffic("poll", lane, sticky))
        started = time.monotonic()
        try:
            limit = None if remaining is None else max(remaining - 1.0, 0.1)
            override = await asyncio.wait_for(self.gate.admit(kind), limit)
        except TimeoutError:
            return b""  # an empty poll response; the SDK simply polls again
        gated = override is not None
        if time.monotonic() - started > 0.05:
            self._emit(Traffic("released", lane, sticky))
        timeout = remaining if not gated else (override if remaining is None else min(override, remaining))
        try:
            response = await self._call(method, request, timeout, metadata, context, gated)
        finally:
            await self.gate.finished(kind, gated)
        await self._on_poll_response(method, lane, sticky, response)
        return response

    def _kind(self, method: str, request: bytes) -> str | None:
        if method == POLL_ACT:
            queue = rr.PollActivityTaskQueueRequest.FromString(request).task_queue
            return "act" if queue.name == self.task_queue else None
        if method == POLL_WF:
            queue = rr.PollWorkflowTaskQueueRequest.FromString(request).task_queue
            if queue.kind == TaskQueueKind.TASK_QUEUE_KIND_STICKY:
                return "wf-sticky" if queue.normal_name == self.task_queue else None
            return "wf" if queue.name == self.task_queue else None
        return None

    async def _call(self, method, request, timeout, metadata, context, gated) -> bytes:
        call = self._channel.unary_unary(method)  # no serializers: bytes in, bytes out
        try:
            return await call(request, timeout=timeout, metadata=metadata)
        except grpc.aio.AioRpcError as err:
            if gated and err.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
                return b""
            await context.abort(err.code(), err.details() or "")

    async def _on_poll_response(self, method, lane, sticky, response: bytes) -> None:
        if method == POLL_ACT:
            msg = rr.PollActivityTaskQueueResponse.FromString(response)
            info = _Task(msg.workflow_execution.workflow_id, msg.activity_type.name, msg.attempt)
        else:
            msg = rr.PollWorkflowTaskQueueResponse.FromString(response)
            info = _Task(msg.workflow_execution.workflow_id, "query" if msg.HasField("query") else None, msg.attempt)
        if not msg.task_token:
            self._emit(Traffic("empty", lane, sticky))
            return
        if len(self._tasks) > 2000:
            self._tasks.clear()
        self._tasks[msg.task_token] = info
        await self.gate.delivered()
        self._emit(Traffic("task", lane, sticky, info.workflow_id, info.activity, info.attempt))

    def _on_respond(self, method: str, request: bytes) -> None:
        parsers = {ACT_DONE: rr.RespondActivityTaskCompletedRequest,
                   ACT_FAILED: rr.RespondActivityTaskFailedRequest,
                   WF_DONE: rr.RespondWorkflowTaskCompletedRequest}
        if method not in parsers:
            return
        msg = parsers[method].FromString(request)
        info = self._tasks.pop(msg.task_token, None)
        if info is None:
            return
        lane = "workflow" if method == WF_DONE else "activity"
        event = Traffic("reported", lane, False, info.workflow_id, info.activity, info.attempt)
        if method == ACT_DONE:
            event.outcome = "completed"
        elif method == ACT_FAILED:
            event.outcome = "failed"
            event.failure = msg.failure.message
            event.stack_trace = msg.failure.stack_trace
            event.non_retryable = msg.failure.application_failure_info.non_retryable
        else:
            event.outcome = "commands"
            event.commands = [CommandType.Name(c.command_type) for c in msg.commands]
        self._emit(event)

    def _emit(self, event: Traffic) -> None:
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
