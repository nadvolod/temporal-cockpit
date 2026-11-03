"""Turn Workflow events into the steps the code pane shows, and keep each order's card state."""
import itertools
import re
import time
from dataclasses import asdict, dataclass, field

from cockpit.features.orders.stepper import ACTIVITY_STEP, COMPENSATES, STEPPER, WAIT_STEP
from cockpit.linemap import FileMap, Range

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

    def to_json(self) -> dict:
        return asdict(self)


@dataclass
class StepState:
    status: str = "pending"
    attempt: int = 0
    note: str = ""
    started_at: float | None = None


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
    who = "OrderWorkflow"
    activity_step = ACTIVITY_STEP  # Activity -> the stepper row it drives
    wait_step = WAIT_STEP

    def __init__(self, wf: FileMap, act: FileMap):
        self.wf, self.act = wf, act
        self.variants: dict[str, "StepBuilder"] = {}

    def _wf_excerpt(self, ranges, highlight, active=True) -> Excerpt:
        return Excerpt(self.wf.name, self.who, ranges, highlight, active)

    def _act_excerpt(self, fn, highlight, active) -> Excerpt:
        span = self.act.functions.get(fn)
        return Excerpt(self.act.name, fn, [span] if span else [], highlight, active)

    def _failure_line(self, ev: Ev) -> list[Range]:
        span = self.act.functions.get(ev.activity or "")
        for line in re.findall(rf'{re.escape(self.act.name)}", line (\d+)', ev.stack_trace or ""):
            n = int(line)
            if span and span[0] <= n <= span[1]:
                return [(n, n)]
        return [span] if span else []

    def apply(self, v: OrderView, ev: Ev) -> Step | None:
        other = self.variants.get(v.workflow)
        if other is not None and other is not self:
            return other.apply(v, ev)
        a = ev.activity
        k = ev.kind
        if k == "started":
            return Step(v.id, "start", f"Workflow started: {self.who}.run receives the order", "workflow",
                        [self._wf_excerpt([self.wf.run_head], [self.wf.run_head])])

        if k == "scheduled" and a in COMPENSATES:
            v.status = "compensating"
            v.steps[COMPENSATES[a]].status = "compensating"
            label = dict((s[0], s[1]) for s in STEPPER)[COMPENSATES[a]]
            return Step(v.id, "compensation", f"Compensation: {a} undoes {label}", "activity",
                        [self._wf_excerpt(self.wf.handlers, self.wf.handlers, active=False),
                         self._act_excerpt(a, [self.act.functions[a]], True)])

        if k == "scheduled":
            key = self.activity_step.get(a)
            rows, wait = list(v.steps), self.wait_step
            if (key in rows and wait in rows and rows.index(key) > rows.index(wait)
                    and v.steps[wait].status == "pending"):
                v.steps[wait].status = "skipped"
            calls = self.wf.calls.get(a, [])
            return Step(v.id, a, f"The Workflow calls execute_activity({a})", "workflow",
                        [self._wf_excerpt(calls, calls), self._act_excerpt(a, [], False)])

        if k == "attempt":
            key = self.activity_step.get(a) or COMPENSATES.get(a)
            if key and a in self.activity_step:
                st = v.steps[key]
                st.status, st.attempt, st.note, st.started_at = "running", ev.attempt, "", time.time()
            calls = self.wf.calls.get(a, [])
            return Step(v.id, a if a in self.activity_step else "compensation",
                        f"{a} runs on the Worker · attempt {ev.attempt}", "activity",
                        [self._wf_excerpt(calls, [], active=False),
                         self._act_excerpt(a, [self.act.functions[a]] if a in self.act.functions else [], True)])

        if k == "attempt_failed":
            key = self.activity_step.get(a)
            last = ev.non_retryable or ev.attempt >= int(v.settings.get("max_attempts", 0) or 0)
            if key:
                st = v.steps[key]
                st.status = "failed" if last else "retry"
                st.note = f"{ev.message}. " + ("No retries left." if last else "Temporal will retry it.")
            label = (f"Attempt {ev.attempt} raised {ev.message}. No retries left, so the Workflow gets an ActivityError"
                     if last else f"Attempt {ev.attempt} raised {ev.message}. The RetryPolicy will retry it")
            return Step(v.id, a, label, "activity",
                        [self._wf_excerpt(self.wf.calls.get(a, []), [], active=False),
                         self._act_excerpt(a, self._failure_line(ev), True)])

        if k == "completed" and a in COMPENSATES:
            st = v.steps[COMPENSATES[a]]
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
            return Step(v.id, a, f"{a} returned to the Workflow", "workflow",
                        [self._wf_excerpt(target, target), self._act_excerpt(a, [], False)])

        if k == "failed":
            key = self.activity_step.get(a)
            if key:
                v.steps[key].status = "failed"
                v.steps[key].note = ev.message
            v.status = "compensating"
            head = [(h[0], h[0] + 2) for h in self.wf.handlers]
            return Step(v.id, "compensation", "except ActivityError: run the registered compensations in reverse",
                        "workflow", [self._wf_excerpt(self.wf.handlers, head)])

        if k == "waiting":
            v.status, v.awaiting = "waiting", "approval"
            v.steps[WAIT_STEP].status = "waiting"
            v.steps[WAIT_STEP].note = "Waiting for the approve Signal."
            return Step(v.id, "approve", "Waiting on wait_condition until the approve Signal arrives", "workflow",
                        [self._wf_excerpt(list(self.wf.signals.values()) + self.wf.waits, self.wf.waits)])

        if k == "signaled":
            v.status = "running"
            v.steps[WAIT_STEP].status, v.steps[WAIT_STEP].note = "done", ""
            handler = self.wf.signals.get(a or "", None)
            ranges = ([handler] if handler else []) + self.wf.waits
            highlight = ([(handler[1], handler[1])] if handler else []) + self.wf.waits
            return Step(v.id, "approve", f"Signal received: {a}() runs and wait_condition unblocks", "workflow",
                        [self._wf_excerpt(ranges, highlight)])

        if k == "updated":
            handler = self.wf.updates.get(a or "")
            validator = self.wf.validators.get(a or "")
            ranges = [r for r in (validator, handler) if r]
            return Step(v.id, "update", f"Update accepted: the validator passed, so {a}() runs and returns its result",
                        "workflow", [self._wf_excerpt(ranges, [handler] if handler else [])])

        if k == "wf_completed":
            v.status = "completed"
            return Step(v.id, "done", "Workflow completed and returned its result", "workflow",
                        [self._wf_excerpt(self.wf.returns, self.wf.returns)])

        if k == "wf_failed":
            undone = any(s.status == "compensated" for s in v.steps.values())
            v.status = "compensated" if undone else "failed"
            return Step(v.id, "compensation" if undone else "done",
                        "Everything undone. The Workflow re-raises and ends as Failed" if undone
                        else "The Workflow ended as Failed", "workflow",
                        [self._wf_excerpt(self.wf.raises or self.wf.handlers, self.wf.raises)])
        return None
