"""A feature is one folder under cockpit/features/ with a feature.py that defines FEATURE."""
import importlib
import pkgutil
from dataclasses import dataclass
from typing import Callable

from cockpit.knobs import KNOBS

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
