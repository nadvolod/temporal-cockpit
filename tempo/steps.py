"""Turn Workflow events into the steps the code pane shows, and keep each order's card state."""
import copy
import itertools
import re
import time
from dataclasses import asdict, dataclass, field

from tempo.industries import Industry
from tempo.industries.ecommerce.stepper import COMPENSATES, STEPPER
from tempo.linemap import FileMap, Range
from tempo.sdks import PYTHON, Sdk

_seq = itertools.count(1)


@dataclass
class Ev:
    kind: str
    activity: str | None = None
    attempt: int = 0
    message: str = ""
    stack_trace: str = ""
    non_retryable: bool = False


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

        if k == "wf_failed":
            undone = any(s.status == "compensated" for s in v.steps.values())
            v.status = "compensated" if undone else "failed"
            return Step(v.id, "compensation" if undone else "done",
                        self.t("Everything undone. The Workflow {reraise} and ends as Failed") if undone
                        else "The Workflow ended as Failed", "workflow",
                        [self._wf_excerpt(self.wf.raises or self.wf.handlers, self.wf.raises)])
        return None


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
    """A run that calls an API, waits on a durable Timer, then carries on with its Activities.

    The run's timer_mode picks how its Workflow bounds the API call: "window" waits as long as the
    API takes, "timeout" gives each attempt an Activity timeout, "deadline" races it against a Timer.
    Each mode has its own branch in the Workflow, in this order, with its own call and except clause.
    """
    MODES = ("timeout", "deadline", "window")  # the order of the branches in the Workflow

    def __init__(self, wf: FileMap, act: FileMap, api: FileMap | None = None, **kw):
        super().__init__(wf, act, **kw)
        self.api = api  # the file holding the API-calling Activity

    def _act_excerpt(self, fn, highlight, active) -> Excerpt:
        if self.api is not None and fn in self.api.functions:
            span = self.api.functions[fn]
            return Excerpt(self.api.name, fn, [span], highlight, active)
        return super()._act_excerpt(fn, highlight, active)

    @staticmethod
    def _mode(v: OrderView) -> str:
        return str(v.settings.get("timer_mode") or "window")

    def _is_api(self, a: str | None) -> bool:
        return a is not None and self.activity_step.get(a) == "api"

    def _call(self, v: OrderView, a: str) -> list:
        """The one call of `a` the run's mode takes, when the Workflow has a branch per mode."""
        spans = self.wf.calls.get(a, [])
        mode = self._mode(v)
        if len(spans) == len(self.MODES) and mode in self.MODES:
            return [spans[self.MODES.index(mode)]]
        return spans

    def _handler(self, v: OrderView) -> list:
        """The except clause of the run's mode: timeout catches ActivityError, deadline TimeoutError."""
        i = self.MODES.index(self._mode(v)) if self._mode(v) in self.MODES else -1
        return [self.wf.handlers[i]] if 0 <= i < len(self.wf.handlers) else self.wf.handlers

    def _only_this_call(self, v: OrderView, step: Step | None, a: str) -> Step | None:
        """The base builder highlights every call of `a`; keep only this mode's."""
        if step is None:
            return None
        every, mine = self.wf.calls.get(a, []), self._call(v, a)
        for x in step.excerpts:
            if x.file == self.wf.name:
                x.ranges = [r for r in x.ranges if r not in every or r in mine]
                x.highlight = [r for r in x.highlight if r not in every or r in mine]
        return step

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        k, a = ev.kind, ev.activity
        timers = self.wf.timers
        mode = self._mode(v)
        limit = int(v.settings.get("api_timeout") or 0)
        st = v.steps.get("timer")
        api = v.steps.get("api")
        if k == "timer_started" and mode == "deadline" and api and api.status not in ("done", "fallback") \
                and api.until is None:
            seconds = int(ev.message or 0)
            api.note = f"Deadline in {seconds}s"
            api.until = time.time() + seconds
            api.started_at = api.started_at or time.time()
            return Step(v.id, "api", self.t(f"Deadline Timer started · {seconds}s. {{wait}} waits for the answer "
                        "or the Timer, whichever comes first"), "workflow",
                        [self._wf_excerpt(self.wf.waits, self.wf.waits)])
        if k == "timer_fired" and api and api.until is not None:
            api.status, api.until = "fallback", None
            api.note = "Deadline passed: the Workflow stopped waiting and used the fallback"
            handler = self._handler(v)
            return Step(v.id, "api", self.t(f"Deadline Timer fired first. {{wait}} raises TimeoutError, so the "
                        f"Workflow cancels {{fn:{self._api_name}}} and uses the fallback"), "workflow",
                        [self._wf_excerpt(handler, handler)])
        if k == "timer_started" and st:
            seconds = int(ev.message or 0)
            st.status, st.note = "waiting", f"Timer fires in {seconds}s"
            st.started_at, st.until = time.time(), time.time() + seconds
            return Step(v.id, "timer", self.t(f"Timer started · {seconds}s. The Workflow sleeps on {{sleep}}; "
                        "Temporal keeps the Timer, so the Worker holds nothing"), "workflow",
                        [self._wf_excerpt(timers, timers)])
        if self._is_api(a) and api and api.status == "fallback":
            return None  # the Workflow moved on: what this Activity does now changes nothing
        if k == "scheduled" and self._is_api(a):
            step = self._only_this_call(v, super().apply(v, ev), a)
            if mode == "timeout":
                step.label = self.t(f"The Workflow calls {{call:{a}}}. Temporal gives each attempt {limit}s "
                                    "({timeout:start_to_close}), then retries it")
            elif mode == "deadline":
                step.label = self.t(f"The Workflow starts {{fn:{a}}} without waiting on it yet")
            return step
        if k == "attempt" and self._is_api(a):
            until = api.until if api else None
            step = self._only_this_call(v, super().apply(v, ev), a)
            if self.api is not None and a in self.api.functions:
                span = self.api.functions[a]
                step.excerpts[1] = self._act_excerpt(a, [span], True)
            step.label = self.t(f"{{fn:{a}}} calls the API on the Worker and waits for it to answer · "
                                f"attempt {ev.attempt}")
            if api:
                api.until = until  # a deadline Timer keeps counting down
                if until is not None:
                    api.note = f"Deadline in {max(0, round(until - time.time()))}s"
                elif mode == "timeout":
                    api.note = (f"Attempt {ev.attempt - 1} timed out after {limit}s. Temporal retried it"
                                if ev.attempt > 1 else f"Times out after {limit}s")
            return step
        if k == "failed" and self._is_api(a) and mode == "timeout":
            api.status, api.until = "fallback", None
            api.note = f"Every attempt timed out after {limit}s: the Workflow used the fallback"
            handler = self._handler(v)
            return Step(v.id, "api", self.t(f"Every attempt timed out after {limit}s and retries ran out. "
                        "{catch} catches it and the Workflow uses the fallback"), "workflow",
                        [self._wf_excerpt(handler, handler)])
        if k == "completed" and self._is_api(a):
            api.status, api.note, api.until = "done", "", None
            if api.attempt > 1:
                api.note = f"Succeeded on attempt {api.attempt}"
            call = self._call(v, a)
            label = (f"{{fn:{a}}} answered before the deadline. {{wait}} returns and the deadline Timer is canceled"
                     if mode == "deadline" else f"{{fn:{a}}} returned to the Workflow")
            focus = self.wf.waits if mode == "deadline" else call
            return Step(v.id, a, self.t(label), "workflow",
                        [self._wf_excerpt(focus, focus), self._act_excerpt(a, [], False)])
        if k == "waiting":
            return None  # the Workflow is on a Timer, not waiting for a Signal
        if k == "timer_fired" and st:
            st.status, st.note, st.until = "done", "", None
            return Step(v.id, "timer", self.t("Timer fired. Temporal wakes the Workflow and {sleep} returns"),
                        "workflow", [self._wf_excerpt(timers, timers)])
        return super().apply(v, ev)

    @property
    def _api_name(self) -> str:
        return next((a for a, key in self.activity_step.items() if key == "api"), "")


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
    return {
        wf["main"].__name__: StepBuilder(maps["workflows"], maps["activities"], **kw("main")),
        wf["resumable"].__name__: ResumableStepBuilder(maps["resumable"], maps["activities"], fix=n["fix"],
                                                       **kw("resumable")),
        wf["nexus"].__name__: NexusStepBuilder(maps["nexus"], maps["activities"], maps["partner"], team=t.id,
                                               operation=n["operation"], service=n["service"],
                                               handler=n["handler"], partner_steppers=t.steppers, **kw("nexus")),
        **timer,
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
        if step is None:
            return None
        for sid, builder in self.others.items():
            theirs = builder.apply(copies[sid], ev)
            if theirs is not None:
                step.sdks[sid] = {"label": theirs.label, "excerpts": theirs.excerpts}
        return step
