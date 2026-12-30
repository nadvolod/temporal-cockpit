"""Control-panel settings. Each knob is either Workflow input or read by Activities at runtime."""
from dataclasses import dataclass
from typing import Literal

Scope = Literal["workflow-input", "runtime", "worker"]  # "worker": read once, when the Worker starts


@dataclass(frozen=True)
class Knob:
    id: str
    label: str
    scope: Scope
    default: float | int | bool
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str = ""
    hint: str = ""


KNOBS: dict[str, Knob] = {
    k.id: k
    for k in [
        Knob("payment_failure_rate", "Payment failure rate", "runtime", 0.4, 0, 1, 0.05, "%",
             "Read by {fn:charge_payment} on every attempt"),
        Knob("activity_duration", "Activity duration", "runtime", 1.1, 0.3, 10, 0.1, "s",
             "How long each Activity takes"),
        Knob("ship_fails", "Shipping rejects address", "runtime", False,
             hint="Non-retryable error that triggers the Saga"),
        Knob("max_attempts", "Max attempts", "workflow-input", 5, 1, 8, 1, "",
             "Passed into RetryPolicy for new orders"),
        Knob("approval_threshold", "Approval threshold", "workflow-input", 500, 100, 1000, 50, "$",
             "New orders above this wait for the approve Signal"),
        Knob("api_delay", "API response time", "runtime", 10, 1, 30, 1, "s",
             "How long the stand-in API takes to answer the Timers Lesson's call"),
        Knob("timer_seconds", "Timer length", "workflow-input", 60, 1, 180, 1, "s",
             "How long new runs wait on {sleep}"),
        Knob("heartbeats", "Heartbeats", "workflow-input", True,
             hint="Off: the long Activity never hears a cancel, and a killed Worker is only noticed at its "
                  "start_to_close_timeout. New runs pick it up"),
        Knob("workflow_cache_size", "Workflow cache size", "worker", 1000, 0, 2000, 50, "",
             "Workflows the Worker keeps in memory. Read when the Worker starts: press Restart to apply"),
    ]
}


def defaults(scope: Scope | None = None) -> dict:
    return {k.id: k.default for k in KNOBS.values() if scope is None or k.scope == scope}


def validate(values: dict) -> dict:
    """Clamp each value into its knob's range. Unknown keys raise KeyError."""
    out = {}
    for key, value in values.items():
        knob = KNOBS[key]
        if isinstance(knob.default, bool):
            out[key] = bool(value)
            continue
        number = min(max(float(value), knob.min), knob.max)
        out[key] = int(round(number)) if isinstance(knob.default, int) else number
    return out
