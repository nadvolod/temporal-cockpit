"""A feature is one folder under cockpit/features/ with a feature.py that defines FEATURE."""
import importlib
import pkgutil
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from cockpit.knobs import KNOBS

Stepper = list[tuple[str, str, str | None]]


@dataclass(frozen=True)
class Team:
    """Another team's Namespace, with its own Worker process, reached over a Nexus Endpoint."""
    id: str                      # lane prefix, e.g. "shipping" -> "shipping:workflow"
    label: str                   # how the page names the team
    namespace: str
    task_queue: str
    endpoint: str
    worker_module: str           # run as `python -m <worker_module>`
    workflows: list[type]
    activities: list[Callable]
    steppers: dict[str, Stepper]  # Workflow type name -> its stepper rows
    setup: Callable[[Any], Awaitable[None]] | None = None  # creates the Namespace and Endpoint


FILES = {
    "workflows.py": "cockpit.features.orders.workflows",
    "activities.py": "cockpit.features.orders.activities",
    "worker.py": "cockpit.worker",
}


@dataclass(frozen=True)
class Feature:
    id: str
    title: str
    group: str
    order: int
    workflows: list[type]
    activities: list[Callable]
    knobs: list[str]
    actions: list[str]
    hot_steps: list[str]          # Activity names, "approve", "compensation", or "*" for all
    story: str
    highlight: dict[str, list[str]]  # file -> ["fn:<name>", "wait", "handler"]
    files: dict[str, str] | None = None   # code-pane tab -> module; None shows FILES
    workflow: type | None = None          # what its place action starts; None is OrderWorkflow
    stepper: Stepper | None = None        # order card rows for `workflow`
    step_builder: Callable[[dict], Any] | None = None  # FileMaps by key -> StepBuilder for `workflow`
    team: Team | None = None

    def __post_init__(self):
        unknown = [k for k in self.knobs if k not in KNOBS]
        if unknown:
            raise ValueError(f"feature {self.id}: unknown knobs {unknown}")


def discover(package: str = "cockpit.features") -> list[Feature]:
    pkg = importlib.import_module(package)
    found = []
    for info in pkgutil.iter_modules(pkg.__path__):
        name = f"{package}.{info.name}.feature"
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as err:
            if err.name == name:
                continue
            raise
        found.append(module.FEATURE)
    return sorted(found, key=lambda f: f.order)


def _unique(items):
    seen, out = set(), []
    for item in items:
        if id(item) not in seen:
            seen.add(id(item))
            out.append(item)
    return out


def all_workflows(features: list[Feature]) -> list[type]:
    return _unique(w for f in features for w in f.workflows)


def all_activities(features: list[Feature]) -> list[Callable]:
    return _unique(a for f in features for a in f.activities)


def all_teams(features: list[Feature]) -> list[Team]:
    return _unique(f.team for f in features if f.team)
