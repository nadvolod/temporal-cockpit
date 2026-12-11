"""Guards for the SDK translations the code pane shows (docs/adr/0002).

- Parity: every translation marks every highlight its Python file has, so no step goes dark on stage.
- Lock: a Python source changed since its translations were written fails until they are updated and relocked.
- Compile: every translation compiles against its real SDK.
"""
import hashlib
import json
import os
import shutil
import subprocess

import pytest

from tempo.catalog import build_catalog
from tempo.registry import discover, load_industries
from tempo.sdks import JAVA, PYTHON, ROOT, SDKS, available

INDUSTRIES = load_industries()
TRANSLATED = [s for s in SDKS.values() if s.translated]
SPAN_TABLES = ("signals", "queries", "updates", "validators")
LIST_TABLES = ("calls", "operations", "refs", "knobs", "fails")
COUNTED = ("waits", "timers", "handlers", "returns", "raises")


def cases():
    for sdk in TRANSLATED:
        for industry in INDUSTRIES:
            if sdk.paths(industry):
                yield pytest.param(sdk, industry, id=f"{sdk.id}-{industry.id}")


@pytest.fixture(scope="module")
def catalogs():
    return {}


def maps_for(catalogs, sdk, industry):
    key = (sdk.id, industry.id)
    if key not in catalogs:
        catalogs[key] = build_catalog(discover(), industry, [PYTHON, sdk])
    c = catalogs[key]
    return c.sdk_maps[PYTHON.id], c.sdk_maps[sdk.id]


@pytest.mark.parametrize("sdk,industry", list(cases()))
def test_every_python_highlight_has_a_marker(catalogs, sdk, industry):
    python, theirs = maps_for(catalogs, sdk, industry)
    problems = []
    for role, tr in theirs.items():
        py = python[role]
        where = f"{sdk.id}/{industry.id}/{tr.name} ({role})"
        for table in SPAN_TABLES:
            if set(getattr(py, table)) != set(getattr(tr, table)):
                problems.append(f"{where}: {table} {sorted(getattr(py, table))} != {sorted(getattr(tr, table))}")
        for table in LIST_TABLES:
            if table == "refs" and role == "activities":
                continue  # Python's activities.py lists its Activities in ALL; nothing highlights those
            want = {k: len(v) for k, v in getattr(py, table).items()}
            got = {k: len(v) for k, v in getattr(tr, table).items()}
            if want != got:
                problems.append(f"{where}: {table} {want} != {got}")
        for table in COUNTED:
            if len(getattr(py, table)) != len(getattr(tr, table)):
                problems.append(f"{where}: {len(getattr(py, table))} {table} in Python, "
                                f"{len(getattr(tr, table))} marked")
        validators = set(py.validators.values())
        needed = {n for n, span in py.functions.items() if not n.startswith("_") and span not in validators}
        if needed - set(tr.functions):
            problems.append(f"{where}: no fn marker for {sorted(needed - set(tr.functions))}")
        if (py.run_head is None) != (tr.run_head is None):
            problems.append(f"{where}: run_head is {'missing' if tr.run_head is None else 'extra'}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("sdk", TRANSLATED, ids=lambda s: s.id)
def test_translations_are_locked_to_the_python_they_were_written_from(sdk):
    lock = ROOT / sdk.id / "translated-from.json"
    if not lock.exists():
        pytest.skip(f"no {sdk.id} translations yet")
    recorded = json.loads(lock.read_text())
    root = ROOT.parent
    stale = []
    for industry in INDUSTRIES:
        for path in sdk.sources(industry):
            rel = str(path.relative_to(root))
            if recorded.get(rel) != hashlib.sha256(path.read_bytes()).hexdigest():
                stale.append(rel)
    assert not stale, (f"These Python files changed since the {sdk.label} translations were written: "
                       f"{sorted(set(stale))}. Update sdks/{sdk.id}/ to match, then run "
                       f"`uv run python -m tempo.sdks lock {sdk.id}`.")


def test_java_is_offered_only_when_complete():
    ids = [s.id for s in available(INDUSTRIES)]
    assert ids[0] == "python"
    assert ("java" in ids) == all(JAVA.complete(i) for i in INDUSTRIES)


@pytest.mark.skipif(shutil.which("java") is None and not os.environ.get("JAVA_HOME"), reason="no Java installed")
def test_java_translations_compile():
    result = subprocess.run(["./gradlew", "compileJava", "-q", "--console=plain"], cwd=ROOT / "java",
                            capture_output=True, text=True, timeout=900)
    assert result.returncode == 0, result.stdout + result.stderr


# ---- the Java view of a catalog and of a step --------------------------------------------------------

from tempo.registry import load_industry  # noqa: E402
from tempo.steps import Ev, OrderView, SdkSteps, builders_for, dispatcher, new_steps  # noqa: E402

needs_java = pytest.mark.skipif(not JAVA.complete(load_industry("ecommerce")), reason="no Java for Ecommerce yet")


def lines_of(source: str, spans) -> str:
    rows = source.splitlines()
    return "\n".join(rows[n - 1] for a, b in spans for n in range(a, b + 1))


@needs_java
def test_java_catalog_highlights_the_java_handlers():
    c = build_catalog(discover(), load_industry("ecommerce"), [PYTHON, JAVA])
    java = c.payload["sdks"]["java"]
    shown = lines_of(java["files"]["workflows"], java["features"]["messages"]["highlight"]["workflows"])
    for name in ("getStatus", "approve()", "applyCoupon", "validateCoupon"):
        assert name in shown
    assert java["labels"]["workflows"] == "OrderWorkflow.java"
    assert java["words"] == {"query": "getStatus", "approve": "approve", "correct": "retryWithCorrection",
                             "update": "applyCoupon", "wait": "Workflow.await"}
    assert "{" not in java["features"]["queries"]["story"] and "status" in java["features"]["queries"]["story"]
    assert "@tempo" not in "".join(java["files"].values())
    python = c.payload["sdks"]["python"]
    assert python["files"] == c.payload["files"] and python["words"]["query"] == "get_status"


@needs_java
def test_a_step_is_worded_and_placed_in_every_sdk_but_counted_once():
    industry = load_industry("ecommerce")
    c = build_catalog(discover(), industry, [PYTHON, JAVA])
    steps = SdkSteps(dispatcher(builders_for(industry, c.maps)),
                     {"java": dispatcher(builders_for(industry, c.sdk_maps["java"], JAVA, c.maps))})
    view = OrderView(id="order-1", total=59, items="lamp", settings={"max_attempts": 3})
    py_line = c.maps["activities"].fails["charge_payment"][0]
    trace = f'  File "/x/tempo/industries/ecommerce/activities.py", line {py_line}, in charge_payment\n'

    steps.apply(view, Ev("attempt", "charge_payment", attempt=1))
    step = steps.apply(view, Ev("attempt_failed", "charge_payment", attempt=1, message="gateway timeout",
                                stack_trace=trace))

    assert view.steps["charge"].status == "retry" and view.steps["charge"].attempt == 1
    assert step.excerpts[1].highlight == [(py_line, py_line)]
    java = step.sdks["java"]
    (line, _), = java["excerpts"][1].highlight
    assert "throw new PaymentGatewayError" in c.sdk_maps["java"]["activities"].source.splitlines()[line - 1]
    assert java["label"] == "Attempt 1 threw gateway timeout. The RetryPolicy will retry it"
    assert step.label == "Attempt 1 raised gateway timeout. The RetryPolicy will retry it"

    scheduled = steps.apply(view, Ev("scheduled", "ship_order"))
    assert scheduled.sdks["java"]["label"] == "The Workflow calls activities.shipOrder()"
    assert scheduled.label == "The Workflow calls execute_activity(ship_order)"


@needs_java
def test_a_timer_run_counts_down_and_stays_in_python_where_java_has_no_translation():
    industry = load_industry("ecommerce")
    c = build_catalog(discover(), industry, [PYTHON, JAVA])
    assert "timer" in c.maps and "timer" not in c.sdk_maps["java"]
    assert "timer" not in c.payload["sdks"]["java"]["features"]["timers"]["highlight"]
    steps = SdkSteps(dispatcher(builders_for(industry, c.maps)),
                     {"java": dispatcher(builders_for(industry, c.sdk_maps["java"], JAVA, c.maps))})
    view = OrderView(id="order-1", total=59, items="lamp", settings={}, workflow="TimerOrderWorkflow",
                     steps=new_steps(industry.steppers["timer"]))

    step = steps.apply(view, Ev("timer_started", message="20"))
    assert view.steps["timer"].status == "waiting" and view.steps["timer"].until > view.steps["timer"].started_at
    assert step.label.startswith("Timer started · 20s. The Workflow sleeps on workflow.sleep")
    (a, _), = step.excerpts[0].highlight
    assert "workflow.sleep(" in c.maps["timer"].source.splitlines()[a - 1]
    assert step.sdks == {}  # no Java translation: the page shows this Python step

    assert steps.apply(view, Ev("waiting")) is None
    steps.apply(view, Ev("timer_fired"))
    assert view.steps["timer"].status == "done" and view.steps["timer"].until is None


def test_a_lock_covers_only_the_python_an_sdk_translates():
    industry = load_industry("ecommerce")
    sources = {p.name for p in JAVA.sources(industry)}
    assert "timer.py" not in sources and {"workflows.py", "worker.py"} <= sources
    assert JAVA in available(INDUSTRIES) or not all(JAVA.complete(i) for i in INDUSTRIES)


def test_the_api_call_step_shows_the_api_activity():
    industry = load_industry("ecommerce")
    c = build_catalog(discover(), industry)
    steps = dispatcher(builders_for(industry, c.maps))
    view = OrderView(id="order-1", total=59, items="lamp", settings={}, workflow="TimerOrderWorkflow",
                     steps=new_steps(industry.steppers["timer"]))
    step = steps.apply(view, Ev("attempt", "quote_shipping", attempt=1))
    assert view.steps["api"].status == "running"
    assert step.label.startswith("quote_shipping calls the API on the Worker")
    x = step.excerpts[1]
    assert x.file == "api" and x.highlight == [c.maps["api"].functions["quote_shipping"]]


def _timer_run(mode: str, api_timeout: int = 5):
    industry = load_industry("ecommerce")
    c = build_catalog(discover(), industry)
    steps = dispatcher(builders_for(industry, c.maps))
    view = OrderView(id="order-1", total=59, items="lamp", workflow="TimerOrderWorkflow",
                     settings={"timer_mode": mode, "api_timeout": api_timeout, "max_attempts": 3},
                     steps=new_steps(industry.steppers["timer"]))
    line = lambda n: c.maps["timer"].source.splitlines()[n - 1]
    return steps, view, line


@pytest.mark.parametrize("mode, call", [("timeout", "start_to_close_timeout=limit"),
                                        ("deadline", "workflow.start_activity("),
                                        ("window", "timedelta(seconds=60)")])
def test_a_timer_run_highlights_only_its_modes_call(mode, call):
    steps, view, line = _timer_run(mode)
    step = steps.apply(view, Ev("scheduled", "quote_shipping"))
    (a, b), = step.excerpts[0].highlight
    assert call in "\n".join(line(n) for n in range(a, b + 1))


def test_an_activity_timeout_retries_then_falls_back_without_compensating():
    steps, view, line = _timer_run("timeout", api_timeout=4)
    steps.apply(view, Ev("attempt", "quote_shipping", attempt=1))
    assert view.steps["api"].note == "Times out after 4s"
    steps.apply(view, Ev("attempt", "quote_shipping", attempt=2))
    assert view.steps["api"].note == "Attempt 1 timed out after 4s. Temporal retried it"
    step = steps.apply(view, Ev("failed", "quote_shipping", message="timed out"))
    assert view.status == "running" and view.steps["api"].status == "fallback"
    assert step.label.startswith("Every attempt timed out after 4s") and "except ActivityError" in step.label
    (a, _), = step.excerpts[0].highlight
    assert "except ActivityError" in line(a)


def test_a_deadline_timer_counts_down_on_the_api_step_and_falls_back_when_it_fires():
    steps, view, line = _timer_run("deadline", api_timeout=3)
    steps.apply(view, Ev("scheduled", "quote_shipping"))
    step = steps.apply(view, Ev("timer_started", message="3"))
    api = view.steps["api"]
    assert api.until is not None and view.steps["timer"].status == "pending"  # not the cancellation window
    assert "wait_condition" in line(step.excerpts[0].highlight[0][0])
    steps.apply(view, Ev("attempt", "quote_shipping", attempt=1))
    assert api.status == "running" and api.until is not None  # the deadline keeps counting
    step = steps.apply(view, Ev("timer_fired"))
    assert api.status == "fallback" and api.until is None and view.steps["timer"].status == "pending"
    assert "except asyncio.TimeoutError" in line(step.excerpts[0].highlight[0][0])
    assert steps.apply(view, Ev("completed", "quote_shipping")) is None  # too late: the Workflow moved on
    steps.apply(view, Ev("timer_started", message="60"))
    assert view.steps["timer"].status == "waiting"


def test_an_answer_before_the_deadline_cancels_the_deadline():
    steps, view, line = _timer_run("deadline")
    steps.apply(view, Ev("timer_started", message="5"))
    steps.apply(view, Ev("attempt", "quote_shipping", attempt=1))
    step = steps.apply(view, Ev("completed", "quote_shipping"))
    assert view.steps["api"].status == "done" and view.steps["api"].until is None
    assert "deadline Timer is canceled" in step.label
    steps.apply(view, Ev("timer_started", message="60"))
    assert view.steps["timer"].status == "waiting"
