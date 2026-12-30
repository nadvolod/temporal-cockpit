"""The SDKs the code pane can show (docs/adr/0002). A Python Worker runs every one of them.

Text that names code is a template, rendered per SDK:
    {lang}                 Python | Java
    {fn:charge_payment}    charge_payment | chargePayment       a function, method or handler
    {call:charge_payment}  execute_activity(charge_payment) | activities.chargePayment()
    {op:ShippingService.ship}  execute_operation(ShippingService.ship) | shippingService.ship()
    {opname:ShippingService.ship}  execute_operation | shippingService.ship()
    {field:status}         self.status | status
    {wait}                 wait_condition | Workflow.await
    {sleep}                workflow.sleep | Workflow.sleep
    {upsert}               upsert_search_attributes | Workflow.upsertTypedSearchAttributes
    {heartbeat}            activity.heartbeat | context.heartbeat
    {catch}                except ActivityError | catch (ActivityFailure e)
    {error}                ActivityError | ActivityFailure
    {raised}               raised | threw
    {reraise}              re-raises | rethrows
    {timeout:start_to_close}  start_to_close_timeout | setStartToCloseTimeout
"""
import importlib.util
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from tempo.industries import Industry
from tempo.registry import SHARED

ROOT = Path(__file__).resolve().parent.parent / "sdks"
WORKER_ROLE = "worker"  # the shared tab, as in registry.SHARED
_TOKEN = re.compile(r"\{(lang|fn|call|opname|op|field|wait|sleep|upsert|heartbeat|catch|error|raised|reraise|timeout)(?::([\w.]+))?\}")


def camel(snake: str) -> str:
    head, *rest = snake.split("_")
    return head + "".join(w[:1].upper() + w[1:] for w in rest)


def _lower_first(s: str) -> str:
    return s[:1].lower() + s[1:]


@dataclass(frozen=True)
class Sdk:
    id: str
    label: str
    words: dict[str, Callable[[str], str]]
    files: Callable[[Industry], dict[str, str]] | None = None  # role -> file name under sdks/<id>/<industry>/
    shared: dict[str, str] = field(default_factory=dict)      # role -> file name under sdks/<id>/shared/

    @property
    def translated(self) -> bool:
        return self.files is not None

    def name(self, py: str) -> str:
        return self.words["fn"](py)

    def render(self, template: str) -> str:
        return _TOKEN.sub(lambda m: self.words[m.group(1)](m.group(2) or ""), template)

    def paths(self, industry: Industry) -> dict[str, Path]:
        """Code-pane file role -> the file to show, for one Industry. Missing files are left out."""
        if self.files is None:
            return {role: Path(spec.origin) for role, module in {**industry.modules, **SHARED}.items()
                    if (spec := importlib.util.find_spec(module)) is not None and spec.origin}
        found = {role: ROOT / self.id / industry.id / f for role, f in self.files(industry).items()}
        found.update({role: ROOT / self.id / "shared" / f for role, f in self.shared.items()})
        return {role: p for role, p in found.items() if p.is_file()}

    def roles(self, industry: Industry) -> set[str]:
        """The code-pane roles this SDK translates. A role it leaves out shows Python with a note."""
        if self.files is None:
            return set(self.paths(industry))
        return set(self.files(industry)) | set(self.shared)

    def sources(self, industry: Industry) -> list[Path]:
        """The Python files this SDK's translation of one Industry was written from."""
        mine = self.roles(industry)
        return [p for role, p in PYTHON.paths(industry).items() if role in mine]

    def complete(self, industry: Industry) -> bool:
        if self.files is None:
            return True
        return len(self.paths(industry)) == len(self.files(industry)) + len(self.shared)


PYTHON = Sdk("python", "Python", {
    "lang": lambda _: "Python",
    "fn": lambda n: n,
    "call": lambda n: f"execute_activity({n})",
    "op": lambda n: f"execute_operation({n})",
    "opname": lambda _: "execute_operation",
    "field": lambda n: f"self.{n}",
    "wait": lambda _: "wait_condition",
    "sleep": lambda _: "workflow.sleep",
    "upsert": lambda _: "upsert_search_attributes",
    "heartbeat": lambda _: "activity.heartbeat",
    "catch": lambda _: "except ActivityError",
    "error": lambda _: "ActivityError",
    "raised": lambda _: "raised",
    "reraise": lambda _: "re-raises",
    "timeout": lambda n: f"{n}_timeout",
})


def _java_op(n: str) -> str:
    service, _, op = n.partition(".")
    return f"{_lower_first(service)}.{op}()"


def _java_files(i: Industry) -> dict[str, str]:
    wf = {role: f"{cls.__name__}.java" for role, cls in i.workflows.items()}
    return {"workflows": wf["main"], "activities": f"{i.noun.capitalize()}Activities.java",
            "resumable": wf["resumable"], "nexus": wf["nexus"], "search": wf["search"],
            "heartbeat": wf["heartbeat"],
            "standalone": "Standalone.java",
            **({"outside": f"{i.outside.workflows[0].__name__}.java"} if i.outside else {}),
            "service": f"{i.names['service']}.java", "partner": f"{i.team.label.capitalize()}.java"}


JAVA = Sdk("java", "Java", {
    "lang": lambda _: "Java",
    "fn": camel,
    "call": lambda n: f"activities.{camel(n)}()",
    "op": _java_op,
    "opname": _java_op,
    "field": lambda n: n,
    "wait": lambda _: "Workflow.await",
    "sleep": lambda _: "Workflow.sleep",
    "upsert": lambda _: "Workflow.upsertTypedSearchAttributes",
    "heartbeat": lambda _: "context.heartbeat",
    "catch": lambda _: "catch (ActivityFailure e)",
    "error": lambda _: "ActivityFailure",
    "raised": lambda _: "threw",
    "reraise": lambda _: "rethrows",
    "timeout": lambda n: "set" + camel(n)[:1].upper() + camel(n)[1:] + "Timeout",
}, files=_java_files, shared={WORKER_ROLE: "TempoWorker.java"})

SDKS = {s.id: s for s in (PYTHON, JAVA)}
DEFAULT_SDK = PYTHON.id


def available(industries: list[Industry]) -> list[Sdk]:
    """Python, plus every SDK that has every file it translates, in every Industry (docs/adr/0002).
    A Lesson whose files an SDK doesn't translate yet shows Python in that SDK."""
    return [s for s in SDKS.values() if all(s.complete(i) for i in industries)]


def lock(sdk_id: str) -> Path:
    """Record the Python sources a translation was written from (see tests/test_sdks.py)."""
    import hashlib
    import json

    from tempo.registry import load_industries

    out = {}
    root = ROOT.parent
    for industry in load_industries():
        for path in SDKS[sdk_id].sources(industry):
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    target = ROOT / sdk_id / "translated-from.json"
    target.write_text(json.dumps(dict(sorted(out.items())), indent=2) + "\n")
    return target


if __name__ == "__main__":  # uv run python -m tempo.sdks lock java
    if len(sys.argv) == 3 and sys.argv[1] == "lock" and sys.argv[2] in SDKS:
        print(f"wrote {lock(sys.argv[2])}")
    else:
        sys.exit("usage: python -m tempo.sdks lock <sdk>")
