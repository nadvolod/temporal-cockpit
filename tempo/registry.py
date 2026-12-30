"""A Lesson is one folder under tempo/features/ with a feature.py that defines FEATURE.

A Lesson names what it shows by role ("@charge", the "resumable" Workflow); each Industry
fills the roles in with its own code (tempo/industries/).
"""
import importlib
import pkgutil
from dataclasses import dataclass
from typing import Callable

from tempo.industries import Industry, Team
from tempo.knobs import KNOBS

INDUSTRIES = ["ecommerce", "finance", "travel"]
DEFAULT_INDUSTRY = "ecommerce"
FILES = ["workflows", "activities", "worker"]  # the code-pane tabs a Lesson shows unless it names its own
SHARED = {"worker": "tempo.worker", "endpoint": "tempo.industries.endpoints"}  # code-pane files every Industry shares


@dataclass(frozen=True)
class Feature:
    id: str
    title: str
    group: str
    order: int
    knobs: list[str]
    actions: list[str]
    hot_steps: list[str]          # step keys, "@<name>" for an Activity, or "*" for all
    highlight: dict[str, list[str]]  # file role -> ["fn:<name>", "fn:@<name>", "op:@operation", "wait", "handler",
                                     #   "timer", "knob:<id>", "arg:<keyword>"]
    files: list[str] | None = None   # file roles for the code-pane tabs; None shows FILES
    workflow: str = "main"           # the Workflow role its place action starts

    def __post_init__(self):
        unknown = [k for k in self.knobs if k not in KNOBS]
        if unknown:
            raise ValueError(f"feature {self.id}: unknown knobs {unknown}")


def discover(package: str = "tempo.features") -> list[Feature]:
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


def load_industry(industry_id: str) -> Industry:
    if industry_id not in INDUSTRIES:
        raise KeyError(industry_id)
    return importlib.import_module(f"tempo.industries.{industry_id}.industry").INDUSTRY


def load_industries() -> list[Industry]:
    return [load_industry(i) for i in INDUSTRIES]


def resolve(industry: Industry, name: str) -> str:
    """"@charge" -> "charge_payment": a role to the name this Industry's code gives it."""
    return industry.names[name[1:]] if name.startswith("@") else name


def all_workflows(industries: list[Industry]) -> list[type]:
    return [w for i in industries for w in i.workflows.values()]


def all_activities(industries: list[Industry]) -> list[Callable]:
    return [a for i in industries for a in i.activities]


def all_teams(industries: list[Industry]) -> list[Team]:
    """Every team in its own Namespace: each Industry's Partner team, then its Outside team."""
    return [t for i in industries for t in (i.team, i.outside) if t is not None]
