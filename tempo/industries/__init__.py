"""An Industry is the business story every Lesson is told in (docs/adr/0001).

Each Industry is a package under tempo/industries/ whose industry.py defines INDUSTRY.
It supplies one Workflow per role the Lessons use, and the names its code gives each role.
"""
from dataclasses import dataclass, field
from typing import Any, Callable

Stepper = list[tuple[str, str, str | None]]  # (row key, label, Activity that drives it or None)

# The Workflows every Industry supplies, by role
ROLES = ("main", "resumable", "nexus", "timer", "search", "heartbeat")
# The names every Industry's code gives each part a Lesson points at
NAMES = ("api", "reserve", "charge", "ship", "notify", "fix", "pack", "update", "operation", "service", "handler")


@dataclass(frozen=True)
class Team:
    """Another team, in its own Namespace, with its own Worker. A Partner team is reached over its
    Nexus Endpoint; an Outside team has none (endpoint ""): it only calls the Partner team's."""
    id: str                      # lane prefix, e.g. "shipping" -> "shipping:workflow"
    label: str                   # how the page names the team
    namespace: str
    task_queue: str
    endpoint: str
    workflows: list[type]
    activities: list[Callable]
    handlers: list[Callable[[], Any]]   # Nexus service handler classes
    steppers: dict[str, Stepper]        # Workflow type name -> its stepper rows
    worker_module: str = "tempo.industries.partner_worker"  # run as `python -m <worker_module>`


@dataclass(frozen=True)
class Industry:
    id: str
    label: str                     # "Ecommerce"
    noun: str                      # what one run creates: "order"
    plural: str                    # "orders"
    pane: str                      # heading over the list of runs
    workflows: dict[str, type]     # role -> Workflow class
    activities: list[Callable]     # every Activity those Workflows call
    modules: dict[str, str]        # code-pane file role -> module
    steppers: dict[str, Stepper]   # Workflow role -> card rows
    compensates: dict[str, str]    # compensation Activity -> the row it undoes
    names: dict[str, str]          # NAMES -> the name in this Industry's code
    team: Team
    stories: dict[str, str]        # Lesson id -> how the Lesson tells it here
    sample: Callable[[str, str, Any], Any]   # (kind, run id, DemoSettings) -> Workflow input
    update_arg: Callable[[int], Any]         # the Update's argument, given the run's total
    fixed: str                     # the value retry_with_correction sends
    text: dict[str, str] = field(default_factory=dict)              # button and state wording
    knobs: dict[str, tuple[str, str]] = field(default_factory=dict)  # knob id -> (label, hint)
    search_attributes: list[Any] = field(default_factory=list)  # the custom Search Attribute keys its Workflows set
    finds: list[str] = field(default_factory=list)              # example Visibility queries over them
    # (client, run, DemoSettings, task queue) -> the handle of a Standalone Activity it started
    standalone: Callable[..., Any] | None = None
    # A third team, in its own Namespace, that calls the Partner team's Endpoint (the Nexus access Lesson)
    outside: Team | None = None

    def standalone_stepper(self) -> Stepper:
        """A Standalone Activity's card: the one row it charges, worded as the main Workflow words it."""
        return [row for row in self.steppers["main"] if row[0] == "charge"]

    def workflow(self, role: str) -> type:
        return self.workflows[role]
