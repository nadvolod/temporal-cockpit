"""Turn Workflow events into the steps the code pane shows, and keep each order's card state."""
import copy
import json
import itertools
import re
import time
from dataclasses import asdict, dataclass, field

from tempo.industries import Industry
from tempo.industries.ecommerce.stepper import COMPENSATES, STEPPER
from tempo.linemap import FileMap, Range
from tempo.sdks import PYTHON, Sdk

_seq = itertools.count(1)
def standalone_key(industry_id: str) -> str:
    """How a Standalone Activity's run is keyed, in place of a Workflow type: one per Industry."""
    return f"StandaloneActivity.{industry_id}"


@dataclass
class Ev:
    kind: str
    activity: str | None = None
    attempt: int = 0
    message: str = ""
    stack_trace: str = ""
    non_retryable: bool = False
    cancel: bool = False   # a heartbeat whose reply carried a cancel


@dataclass
class Excerpt:
    file: str
    who: str
    ranges: list[Range]
    highlight: list[Range]
    active: bool


@dataclass
class Step:
    order_id: str
    key: str
    label: str
    active: str
    excerpts: list[Excerpt]
    team: str = ""
    seq: int = field(default_factory=lambda: next(_seq))
    sdks: dict[str, dict] = field(default_factory=dict)  # SDK id -> {label, excerpts} in that SDK's code

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class StepState:
    status: str = "pending"
    attempt: int = 0
    note: str = ""
    started_at: float | None = None
    until: float | None = None         # when a running Timer fires (epoch seconds)


def new_steps(stepper) -> dict[str, StepState]:
    return {k: StepState() for k, _, _ in stepper}


@dataclass
class RemoteView:
    """A Workflow in another Namespace that this order's Nexus Operation started."""
    id: str
    namespace: str
    workflow: str = ""
    status: str = "running"
    step: str = ""                     # which of the order's steps it belongs to
    steps: dict[str, StepState] = field(default_factory=dict)
    history: list[dict] = field(default_factory=list)


@dataclass
class OrderView:
    id: str
    total: int
    items: str
    settings: dict
    status: str = "running"
    steps: dict[str, StepState] = field(default_factory=lambda: new_steps(STEPPER))
    history: list[dict] = field(default_factory=list)
    workflow: str = "OrderWorkflow"
    namespace: str = "default"
    remote: RemoteView | None = None
    awaiting: str = ""                 # what a waiting order waits for: "approval", "correction"
    kind: str = "workflow"             # "activity": a Standalone Activity, with no Workflow
    run_id: str = ""                   # a Standalone Activity's run, for its page in the Temporal UI
    service: str = "dev"               # the Temporal Service it runs on: "dev" or "cloud" (Nexus access)

    def to_json(self) -> dict:
        return asdict(self)


def _first(spans: list[Range]) -> list[Range]:
    return spans[:1]


class StepBuilder:
    """Steps for an Industry's main Workflow. Subclasses cover the other Workflow roles."""
    wait_step = "approve"

    def __init__(self, wf: FileMap, act: FileMap, who: str = "OrderWorkflow", stepper=STEPPER,
                 compensates=COMPENSATES, noun: str = "order", sdk: Sdk = PYTHON,
                 source_act: FileMap | None = None):
        self.wf, self.act = wf, act
        self.sdk = sdk
        self.source_act = source_act  # the Python activities map, when `act` is a translation
        self.who, self.stepper, self.compensates, self.noun = who, stepper, compensates, noun
        self.activity_step = {a: k for k, _, a in stepper if a}  # Activity -> the stepper row it drives
        self.variants: dict[str, "StepBuilder"] = {}

    def t(self, template: str) -> str:
        return self.sdk.render(template)

    def _wf_excerpt(self, ranges, highlight, active=True) -> Excerpt:
        return Excerpt(self.wf.name, self.who, ranges, highlight, active)

    def _act_excerpt(self, fn, highlight, active) -> Excerpt:
        span = self.act.functions.get(fn)
        return Excerpt(self.act.name, fn, [span] if span else [], highlight, active)

    def _failure_line(self, ev: Ev) -> list[Range]:
        """The line that raised, from the Python stack trace; in a translation, its matching fail line."""
        fn = ev.activity or ""
        src = self.source_act or self.act
        span, src_span = self.act.functions.get(fn), src.functions.get(fn)
        for line in re.findall(rf'{re.escape(src.name.removesuffix(".py"))}\.py", line (\d+)', ev.stack_trace or ""):
            n = int(line)
            if not (src_span and src_span[0] <= n <= src_span[1]):
                continue
            if src is self.act:
                return [(n, n)]
            theirs, mine = src.fails.get(fn, []), self.act.fails.get(fn, [])
            if n in theirs and theirs.index(n) < len(mine):
                m = mine[theirs.index(n)]
                return [(m, m)]
            break
        return [span] if span else []

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        other = self.variants.get(v.workflow)
        if other is not None and other is not self:
            return other.apply(v, ev)
        if self.variants and other is None:
            return None  # a Workflow this SDK doesn't translate: the page shows its Python step
        a = ev.activity
        k = ev.kind
        if k == "started":
            return Step(v.id, "start", self.t(f"Workflow started: {self.who}.run receives the {self.noun}"), "workflow",
                        [self._wf_excerpt([self.wf.run_head], [self.wf.run_head])])

        if k == "scheduled" and a in self.compensates:
            v.status = "compensating"
            v.steps[self.compensates[a]].status = "compensating"
            label = dict((s[0], s[1]) for s in self.stepper)[self.compensates[a]]
            return Step(v.id, "compensation", self.t(f"Compensation: {{fn:{a}}} undoes {label}"), "activity",
                        [self._wf_excerpt(self.wf.handlers, self.wf.handlers, active=False),
                         self._act_excerpt(a, [self.act.functions[a]], True)])

        if k == "scheduled":
            key = self.activity_step.get(a)
            rows, wait = list(v.steps), self.wait_step
            if (key in rows and wait in rows and rows.index(key) > rows.index(wait)
                    and v.steps[wait].status == "pending"):
                v.steps[wait].status = "skipped"
            calls = self.wf.calls.get(a, [])
            return Step(v.id, a, self.t(f"The Workflow calls {{call:{a}}}"), "workflow",
                        [self._wf_excerpt(calls, calls), self._act_excerpt(a, [], False)])

        if k == "attempt":
            key = self.activity_step.get(a) or self.compensates.get(a)
            if key and a in self.activity_step:
                st = v.steps[key]
                st.status, st.attempt, st.note, st.started_at = "running", ev.attempt, "", time.time()
            calls = self.wf.calls.get(a, [])
            return Step(v.id, a if a in self.activity_step else "compensation",
                        self.t(f"{{fn:{a}}} runs on the Worker · attempt {ev.attempt}"), "activity",
                        [self._wf_excerpt(calls, [], active=False),
                         self._act_excerpt(a, [self.act.functions[a]] if a in self.act.functions else [], True)])

        if k == "attempt_failed":
            key = self.activity_step.get(a)
            last = ev.non_retryable or ev.attempt >= int(v.settings.get("max_attempts", 0) or 0)
            if key:
                st = v.steps[key]
                st.status = "failed" if last else "retry"
                st.note = f"{ev.message}. " + ("No retries left." if last else "Temporal will retry it.")
            label = self.t(f"Attempt {ev.attempt} {{raised}} {ev.message}. No retries left, so the Workflow gets an "
                           "{error}" if last else f"Attempt {ev.attempt} {{raised}} {ev.message}. The RetryPolicy will "
                           "retry it")
            return Step(v.id, a, label, "activity",
                        [self._wf_excerpt(self.wf.calls.get(a, []), [], active=False),
                         self._act_excerpt(a, self._failure_line(ev), True)])

        if k == "completed" and a in self.compensates:
            st = v.steps[self.compensates[a]]
            st.status, st.note = "compensated", f"Undone by {a}"
            return None

        if k == "completed":
            key = self.activity_step.get(a)
            if key:
                st = v.steps[key]
                st.note = f"Succeeded on attempt {st.attempt}" if st.attempt > 1 else ""
                st.status = "done"
            call_end = max((e for _, e in self.wf.calls.get(a, [])), default=0)
            later_calls = [s for spans in self.wf.calls.values() for s, _ in spans if s > call_end]
            limit = min(later_calls, default=10**9)
            refs = sorted(r for spans in self.wf.refs.values() for r in spans if call_end < r[0] < limit)
            target = refs[:1] or self.wf.calls.get(a, [])
            return Step(v.id, a, self.t(f"{{fn:{a}}} returned to the Workflow"), "workflow",
                        [self._wf_excerpt(target, target), self._act_excerpt(a, [], False)])

        if k == "failed":
            key = self.activity_step.get(a)
            if key:
                v.steps[key].status = "failed"
                v.steps[key].note = ev.message
            v.status = "compensating"
            head = [(h[0], h[0] + 2) for h in self.wf.handlers]
            return Step(v.id, "compensation", self.t("{catch}: run the registered compensations in reverse"),
                        "workflow", [self._wf_excerpt(self.wf.handlers, head)])

        if k == "waiting":
            v.status, v.awaiting = "waiting", "approval"
            v.steps[self.wait_step].status = "waiting"
            v.steps[self.wait_step].note = "Waiting for the approve Signal."
            return Step(v.id, "approve", self.t("Waiting on {wait} until the approve Signal arrives"), "workflow",
                        [self._wf_excerpt(list(self.wf.signals.values()) + self.wf.waits, self.wf.waits)])

        if k == "signaled":
            v.status = "running"
            v.steps[self.wait_step].status, v.steps[self.wait_step].note = "done", ""
            handler = self.wf.signals.get(a or "", None)
            ranges = ([handler] if handler else []) + self.wf.waits
            highlight = ([(handler[1], handler[1])] if handler else []) + self.wf.waits
            return Step(v.id, "approve", self.t(f"Signal received: {{fn:{a}}}() runs and {{wait}} unblocks"), "workflow",
                        [self._wf_excerpt(ranges, highlight)])

        if k == "updated":
            handler = self.wf.updates.get(a or "")
            validator = self.wf.validators.get(a or "")
            ranges = [r for r in (validator, handler) if r]
            return Step(v.id, "update", self.t(f"Update accepted: the validator passed, so {{fn:{a}}}() runs and returns its result"),
                        "workflow", [self._wf_excerpt(ranges, [handler] if handler else [])])

        if k == "wf_completed":
            v.status = "completed"
            return Step(v.id, "done", "Workflow completed and returned its result", "workflow",
                        [self._wf_excerpt(self.wf.returns, self.wf.returns)])

        if k == "wf_canceled":  # e.g. cancelled from the Temporal UI
            v.status = "cancelled"
            return Step(v.id, "done", "The Workflow was cancelled and ended as Canceled", "workflow",
                        [self._wf_excerpt(self.wf.run_head and [self.wf.run_head] or [], [])])

        if k == "wf_failed":
            undone = any(s.status == "compensated" for s in v.steps.values())
            v.status = "compensated" if undone else "failed"
            return Step(v.id, "compensation" if undone else "done",
                        self.t("Everything undone. The Workflow {reraise} and ends as Failed") if undone
                        else "The Workflow ended as Failed", "workflow",
                        [self._wf_excerpt(self.wf.raises or self.wf.handlers, self.wf.raises)])
        return None


class HeartbeatStepBuilder(StepBuilder):
    """A run whose long Activity heartbeats its progress, and which the customer may cancel.

    The Workflow hears a cancel at once. The Activity hears it only in the reply to a heartbeat, so
    with Heartbeats off it never does. A retry resumes from the last heartbeat's details.
    """
    wait_step = "cancel"   # skipped once the run gets past it without a cancel
    UNITS = 8

    def _row(self, v: OrderView) -> StepState | None:
        return v.steps.get("pack")

    def _long(self) -> str:
        return next(a for k, _, a in self.stepper if k == "pack")

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        k, a, row = ev.kind, self._long(), self._row(v)
        calls = self.wf.calls.get(a, [])
        if k == "waiting":
            return None  # the Workflow waits on an Activity, not a Signal
        if k == "attempt" and ev.activity == a and ev.attempt > 1 and ev.message:
            step = super().apply(v, ev)
            row.note = f"resumed at {ev.message} of {self.UNITS}"
            step.label = self.t(f"{{fn:{a}}} runs again · attempt {ev.attempt}. It reads the last heartbeat's "
                                f"details and resumes at {ev.message} of {self.UNITS}")
            return step
        if k == "attempt" and ev.activity == a and not v.settings.get("heartbeats", True):
            step = super().apply(v, ev)
            row.note = "no heartbeats: Temporal can't see how far it got"
            return step
        if k == "heartbeat" and ev.activity == a and row is not None:
            if ev.cancel:
                row.status, row.note = "compensating", f"heard the cancel at {ev.message} of {self.UNITS}: undoing"
                return Step(v.id, a, self.t(f"{{heartbeat}}({ev.message}): Temporal replies that the run was "
                            "cancelled, so the Activity stops and undoes its work"), "activity",
                            [self._wf_excerpt(calls, [], active=False),
                             self._act_excerpt(a, self.act.cancels, True)])
            if row.status in ("running", "retry"):
                row.note = f"{ev.message} of {self.UNITS}"
            return Step(v.id, a, self.t(f"{{heartbeat}}({ev.message}): still alive, {ev.message} of {self.UNITS} done. "
                        "Temporal keeps the details for a retry"), "activity",
                        [self._wf_excerpt(calls, [], active=False), self._act_excerpt(a, self.act.heartbeats, True)])
        if k == "cancel_requested":
            st = v.steps.get("cancel")
            if st:
                st.status, st.note = "running", f"The customer cancelled the {self.noun}."
            return Step(v.id, "cancel", f"Cancel requested: Temporal tells the Workflow at once", "workflow",
                        [self._wf_excerpt(self.wf.handlers, self.wf.handlers[:1])])
        if k == "activity_error" and ev.activity == a:
            hears = v.settings.get("heartbeats", True)
            if row is not None and row.status == "running":
                row.note = ("cancel sent: it hears at its next heartbeat" if hears
                            else "never hears the cancel: no heartbeats")
            head = [(h[0], h[0] + 2) for h in self.wf.handlers]
            return Step(v.id, "cancel", self.t(f"{{call:{a}}} {{raised}} {{error}} (cancelled). The Workflow "
                        "undoes what it did, in reverse, while the Activity is still running"), "workflow",
                        [self._wf_excerpt(self.wf.handlers, head)])
        if k == "reported" and ev.activity == a and row is not None:
            if ev.message == "canceled":
                row.status = "compensated"
                row.note = row.note.replace("undoing", "stopped and undone") if "heard" in row.note else "stopped and undone"
            elif ev.message == "completed" and v.status in ("compensating", "cancelled"):
                row.status, row.note = "done", (f"finished {self.UNITS} of {self.UNITS} after the cancel: "
                                                "nothing told it to stop")
            return None
        if k == "wf_canceled":
            v.status = "cancelled"
            st = v.steps.get("cancel")
            if st:
                st.status, st.note = "done", "Everything undone."
            for key, s in v.steps.items():
                if s.status == "pending":
                    s.status = "skipped"
            return Step(v.id, "cancel", self.t("Everything undone. The Workflow {reraise} the cancel and ends as "
                        "Canceled"), "workflow", [self._wf_excerpt(self.wf.handlers, self.wf.raises[-1:])])
        return super().apply(v, ev)


class ResumableStepBuilder(StepBuilder):
    """A run whose `fix` Activity parks it, once retries run out, until retry_with_correction arrives."""
    wait_step = "correct"

    def __init__(self, wf: FileMap, act: FileMap, fix: str = "ship_to_address", **kw):
        super().__init__(wf, act, **kw)
        self.fix = fix

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        k = ev.kind
        signal = self.wf.signals.get("retry_with_correction")
        row = self.activity_step.get(self.fix, "")
        if k == "failed" and ev.activity == self.fix:
            v.steps[row].status = "failed"
            head = [(h[0], h[0] + 1) for h in self.wf.handlers]
            return Step(v.id, "correct", self.t(f"Retries are used up. {{catch}} parks the {self.noun} "
                        "instead of failing it"), "workflow", [self._wf_excerpt(self.wf.handlers, head)])
        if k == "waiting":
            v.status, v.awaiting = "waiting", "correction"
            v.steps["correct"].status = "waiting"
            v.steps["correct"].note = "Waiting for the retry_with_correction Signal."
            return Step(v.id, "correct", self.t("Parked on {wait} until an operator sends "
                        "{fn:retry_with_correction}"), "workflow",
                        [self._wf_excerpt(([signal] if signal else []) + self.wf.waits, self.wf.waits)])
        if k == "signaled":
            v.status = "running"
            v.steps["correct"].status, v.steps["correct"].note = "done", ""
            v.steps[row].status, v.steps[row].note = "pending", ""
            ranges = ([signal] if signal else []) + self.wf.waits
            return Step(v.id, "correct", self.t("Correction received: the handler stores the corrected value, "
                        f"{{wait}} unblocks and the loop runs {{fn:{self.fix}}} again"), "workflow",
                        [self._wf_excerpt(ranges, ([signal] if signal else []))])
        return super().apply(v, ev)


class NexusStepBuilder(StepBuilder):
    """A run that hands its `ship` row to a partner team through a Nexus Operation."""

    def __init__(self, wf: FileMap, act: FileMap, partner: FileMap, team: str = "shipping",
                 operation: str = "ship", service: str = "ShippingService",
                 handler: str = "ShippingServiceHandler", partner_steppers: dict | None = None, **kw):
        super().__init__(wf, act, **kw)
        self.partner, self.team, self.operation, self.service, self.handler = \
            partner, team, operation, service, handler
        self.partner_step = {a: k for rows in (partner_steppers or {}).values() for k, _, a in rows if a}
        self.partner_workflow = next(iter(partner_steppers or {}), "its Workflow")

    def _part(self, who: str, ranges, highlight, active=True) -> Excerpt:
        return Excerpt(self.partner.name, f"{who} · {self.team} Namespace", ranges, highlight, active)

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        k = ev.kind
        op, team = self.operation, self.team
        call = self.wf.operations.get(op, [])
        handler = [self.partner.functions[op]] if op in self.partner.functions else []
        ship = v.steps["ship"]
        if k == "nexus_scheduled":
            ship.status, ship.note = "running", f"Calling the {team} team through its Endpoint."
            return Step(v.id, "ship", self.t(f"The Workflow calls {{op:{self.service}.{op}}} "
                        f"through the {team} Endpoint"), "workflow",
                        [self._wf_excerpt(call, call), self._part(self.handler, handler, [], False)])
        if k == "nexus_task":
            return Step(v.id, "ship", self.t(f"The {team} Worker's handler runs {{fn:{op}}} and starts {self.partner_workflow}"),
                        "handler", [self._wf_excerpt(call, [], active=False),
                                    self._part(self.handler, handler, handler)], team=team)
        if k == "nexus_started":
            ship.note = f"{self.partner_workflow} is running in the {team} Namespace."
            return Step(v.id, "ship", self.t(f"Operation started. The {self.noun} waits on {{opname:{self.service}.{op}}} "
                        f"while {self.partner_workflow} runs"), "workflow", [self._wf_excerpt(call, call)])
        if k == "waiting":
            return None  # parked on the Operation, not on a Signal
        if k == "nexus_completed":
            ship.status, ship.note = "done", ""
            return Step(v.id, "ship", self.t(f"The Operation completed. {{opname:{self.service}.{op}}} returns the {team} "
                        "team's result"), "workflow", [self._wf_excerpt(call, call)])
        if k == "nexus_failed":
            ship.status, ship.note = "failed", ev.message
            return Step(v.id, "ship", f"The Operation failed: {ev.message}", "workflow",
                        [self._wf_excerpt(call, call)])
        if k.startswith("remote_"):
            return self._remote(v, ev)
        return super().apply(v, ev)

    def _remote(self, v: OrderView, ev: Ev) -> Step | None:
        r = v.remote
        if r is None:
            return None
        a = ev.activity or ""
        st = r.steps.get(self.partner_step.get(a, ""))
        calls = self.partner.calls.get(a, [])
        body = [self.partner.functions[a]] if a in self.partner.functions else []
        who = r.workflow or "Workflow"
        if ev.kind == "remote_started":
            r.step = "ship"
            return None
        if ev.kind == "remote_scheduled":
            return Step(v.id, "ship", self.t(f"{who} calls {{call:{a}}}"), "workflow",
                        [self._part(who, calls, calls)], team=self.team)
        if ev.kind == "remote_attempt":
            if st:
                st.status, st.attempt, st.note, st.started_at = "running", ev.attempt, "", time.time()
            return Step(v.id, "ship", self.t(f"{{fn:{a}}} runs on the {self.team} Worker · attempt {ev.attempt}"), "activity",
                        [self._part(who, calls, [], False), self._part(a, body, body)], team=self.team)
        if ev.kind == "remote_completed" and st:
            st.status, st.note = "done", ""
        elif ev.kind == "remote_failed" and st:
            st.status, st.note = "retry", f"{ev.message}. Temporal will retry it."
        return None


class TimerStepBuilder(StepBuilder):
    """A run that calls an API, waits on a durable Timer, then carries on with its Activities."""

    def __init__(self, wf: FileMap, act: FileMap, api: FileMap | None = None, **kw):
        super().__init__(wf, act, **kw)
        self.api = api  # the file holding the API-calling Activity

    def _act_excerpt(self, fn, highlight, active) -> Excerpt:
        if self.api is not None and fn in self.api.functions:
            span = self.api.functions[fn]
            return Excerpt(self.api.name, fn, [span], highlight, active)
        return super()._act_excerpt(fn, highlight, active)

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        k = ev.kind
        timers = self.wf.timers
        st = v.steps.get("timer")
        if k == "timer_started" and st:
            seconds = int(ev.message or 0)
            st.status, st.note = "waiting", f"Timer fires in {seconds}s"
            st.started_at, st.until = time.time(), time.time() + seconds
            return Step(v.id, "timer", self.t(f"Timer started · {seconds}s. The Workflow sleeps on {{sleep}}; "
                        "Temporal keeps the Timer, so the Worker holds nothing"), "workflow",
                        [self._wf_excerpt(timers, timers)])
        if k == "attempt" and self.api is not None and ev.activity in self.api.functions:
            step = super().apply(v, ev)
            span = self.api.functions[ev.activity]
            step.excerpts[1] = self._act_excerpt(ev.activity, [span], True)
            step.label = self.t(f"{{fn:{ev.activity}}} calls the API on the Worker and waits for it to answer · "
                                f"attempt {ev.attempt}")
            return step
        if k == "waiting":
            return None  # the Workflow is on its Timer, not waiting for a Signal
        if k == "timer_fired" and st:
            st.status, st.note, st.until = "done", "", None
            return Step(v.id, "timer", self.t("Timer fired. Temporal wakes the Workflow and {sleep} returns"),
                        "workflow", [self._wf_excerpt(timers, timers)])
        return super().apply(v, ev)


class SearchStepBuilder(StepBuilder):
    """A run that indexes itself in custom Search Attributes: its total once, its status at every step.

    An upsert shares its Workflow Task with the command after it, so it is told as part of that step:
    'sets OrderStatus = "charging", then calls charge_payment'.
    """

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._pending: dict[str, dict] = {}  # run id -> Search Attributes set since its last step

    def _upsert_spans(self, values: dict) -> list[Range]:
        helpers = list(self.wf.upserters.values())
        inside = lambda r: any(h[0] <= r[0] <= h[1] for h in helpers)
        direct = self.wf.upserts.get("", [])
        spans = []
        for x in values.values():
            if isinstance(x, str):  # a status: the call that passes it, and the upsert inside the helper
                spans += self.wf.upserts.get(x, []) + [r for r in direct if inside(r)]
            else:                   # set in run itself, like the total
                spans += [r for r in direct if not inside(r)]
        return sorted(set(spans))

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        if ev.kind == "upserted":
            self._pending.setdefault(v.id, {}).update(json.loads(ev.message or "{}"))
            return None
        step = super().apply(v, ev)
        values = self._pending.pop(v.id, None) if ev.kind in ("scheduled", "wf_completed") else None
        if not values or step is None or not step.excerpts:
            return step
        shown = " and ".join(f"{k} = {json.dumps(x)}" for k, x in values.items())
        then = ("completes and returns its result" if ev.kind == "wf_completed"
                else step.label.removeprefix("The Workflow ").removeprefix("the Workflow "))
        step.label = self.t(f"The Workflow sets {shown} with {{upsert}}, then {then}")
        spans = self._upsert_spans(values)
        wf = step.excerpts[0]
        wf.ranges = sorted(set(map(tuple, wf.ranges)) | set(spans))
        wf.highlight = sorted(set(map(tuple, wf.highlight)) | set(spans))
        step.key = "upsert"
        return step


class StandaloneStepBuilder(StepBuilder):
    """One Activity a client started, with no Workflow: its file is the client code that starts it."""

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        a = next((x for _, _, x in self.stepper if x), "")
        calls = self.wf.calls.get(a, [])
        row = v.steps.get(self.activity_step.get(a, ""))
        if ev.kind == "started":
            return Step(v.id, "start", self.t(f"The client starts {{fn:{a}}} as a Standalone Activity. No Workflow, "
                        "no Event History: Temporal puts it straight on the task queue"), "workflow",
                        [self._wf_excerpt(calls, calls)])
        if ev.kind == "completed" and row:
            row.status, row.note = "done", ""
            v.status = "completed"
            return Step(v.id, a, self.t(f"{{fn:{a}}} returned. Temporal records the result, and the client's "
                        "result() gets it"), "workflow", [self._wf_excerpt(calls, calls)])
        if ev.kind == "failed" and row:
            row.status, row.note = "failed", ev.message
            v.status = "failed"
            return Step(v.id, a, self.t(f"No retries left: the Standalone Activity failed, and the client's result() "
                        f"raises {ev.message}"), "workflow", [self._wf_excerpt(calls, calls)])
        step = super().apply(v, ev)
        if step and ev.kind == "attempt_failed" and row and row.status == "failed":
            step.label = self.t(f"Attempt {ev.attempt} {{raised}} {ev.message}. No retries left, so the Standalone "
                                "Activity fails")
        return step


def builders_for(industry: Industry, maps: dict[str, FileMap], sdk: Sdk = PYTHON,
                 source: dict[str, FileMap] | None = None) -> dict[str, StepBuilder]:
    """Workflow type name -> the StepBuilder for it, for one Industry. `maps` are keyed by file role.

    For a translation, `sdk` words its labels and `source` (the Python maps) finds its failure lines.
    """
    common = dict(compensates=industry.compensates, noun=industry.noun, sdk=sdk,
                  source_act=(source or {}).get("activities"))
    wf = industry.workflows
    n = industry.names

    def kw(role: str) -> dict:
        return dict(common, who=wf[role].__name__, stepper=industry.steppers[role])

    t = industry.team
    timer = ({wf["timer"].__name__: TimerStepBuilder(maps["timer"], maps["activities"], maps.get("api"),
                                                         **kw("timer"))}
             if "timer" in maps and "timer" in wf else {})
    heartbeat = ({wf["heartbeat"].__name__: HeartbeatStepBuilder(maps["heartbeat"], maps["activities"],
                                                                 **kw("heartbeat"))}
                 if "heartbeat" in maps and "heartbeat" in wf else {})
    search = ({wf["search"].__name__: SearchStepBuilder(maps["search"], maps["activities"], **kw("search"))}
              if "search" in maps and "search" in wf else {})
    o = industry.outside
    outside = ({o.workflows[0].__name__: NexusStepBuilder(
        maps["outside"], maps["activities"], maps["partner"], team=t.id, operation=n["operation"],
        service=n["service"], handler=n["handler"], partner_steppers=t.steppers,
        **dict(common, who=o.workflows[0].__name__, stepper=o.steppers[o.workflows[0].__name__]))}
        if o and "outside" in maps else {})
    standalone = ({standalone_key(industry.id): StandaloneStepBuilder(
        maps["standalone"], maps["activities"], **dict(common, who="client", stepper=industry.standalone_stepper()))}
        if "standalone" in maps else {})
    return {
        wf["main"].__name__: StepBuilder(maps["workflows"], maps["activities"], **kw("main")),
        wf["resumable"].__name__: ResumableStepBuilder(maps["resumable"], maps["activities"], fix=n["fix"],
                                                       **kw("resumable")),
        wf["nexus"].__name__: NexusStepBuilder(maps["nexus"], maps["activities"], maps["partner"], team=t.id,
                                               operation=n["operation"], service=n["service"],
                                               handler=n["handler"], partner_steppers=t.steppers, **kw("nexus")),
        **timer,
        **heartbeat,
        **search,
        **standalone,
        **outside,
    }


def dispatcher(builders: dict[str, StepBuilder]) -> StepBuilder:
    """One builder that hands each run to the builder for its own Workflow type."""
    first = next(iter(builders.values()))
    first.variants = builders
    return first


class SdkSteps:
    """Builds each step once per SDK. Only the Python builder changes the run's card state;
    every other SDK works on a copy, so it can word the same step in its own code."""

    def __init__(self, python: StepBuilder, others: dict[str, StepBuilder] | None = None):
        self.python, self.others = python, others or {}

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        copies = {sid: copy.deepcopy(v) for sid in self.others}
        step = self.python.apply(v, ev)
        for sid, builder in self.others.items():
            theirs = builder.apply(copies[sid], ev)  # every SDK sees every event, as some steps fold in earlier ones
            if step is not None and theirs is not None:
                step.sdks[sid] = {"label": theirs.label, "excerpts": theirs.excerpts}
        return step
