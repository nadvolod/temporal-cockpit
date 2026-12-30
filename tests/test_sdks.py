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
from tempo.registry import discover, load_industries, load_industry
from tempo.sdks import JAVA, PYTHON, ROOT, SDKS, available

INDUSTRIES = load_industries()
TRANSLATED = [s for s in SDKS.values() if s.translated]
SPAN_TABLES = ("signals", "queries", "updates", "validators", "upserters")
LIST_TABLES = ("calls", "operations", "refs", "knobs", "fails", "upserts")
COUNTED = ("waits", "timers", "heartbeats", "cancels", "handlers", "returns", "raises", "search_keys")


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


def test_an_upsert_is_told_with_the_step_it_shares_a_workflow_task_with():
    from tempo.steps import Ev, OrderView, builders_for, dispatcher, new_steps
    industry = load_industry("ecommerce")
    c = build_catalog(discover(), industry)
    src = c.maps["search"].source.splitlines()
    steps = dispatcher(builders_for(industry, c.maps))
    view = OrderView(id="order-1", total=449, items="monitor", settings={}, workflow="SearchableOrderWorkflow",
                     steps=new_steps(industry.steppers["search"]))
    lines = lambda step: [src[a - 1].strip() for a, _ in step.excerpts[0].highlight]
    assert steps.apply(view, Ev("upserted", message=json.dumps({"OrderTotal": 449}))) is None
    assert steps.apply(view, Ev("upserted", message=json.dumps({"OrderStatus": "reserving"}))) is None
    first = steps.apply(view, Ev("scheduled", "reserve_inventory"))
    assert first.key == "upsert"
    assert first.label.startswith('The Workflow sets OrderTotal = 449 and OrderStatus = "reserving" with '
                                  "upsert_search_attributes, then calls execute_activity(reserve_inventory)")
    (a, b), = [r for r in first.excerpts[0].highlight if "TOTAL.value_set(order.total)," in "".join(src[r[0] - 1:r[1]])]
    assert 'self.set_status("reserving")' in lines(first)
    assert "workflow.upsert_search_attributes([STATUS.value_set(status)])" in lines(first)
    steps.apply(view, Ev("upserted", message=json.dumps({"OrderStatus": "completed"})))
    done = steps.apply(view, Ev("wf_completed"))
    assert done.label.startswith('The Workflow sets OrderStatus = "completed" with upsert_search_attributes, '
                                 "then completes and returns its result")
    plain = steps.apply(view, Ev("scheduled", "ship_order"))  # no upsert before it: an ordinary step
    assert plain.key == "ship_order"


def test_a_standalone_activity_is_told_from_the_client_code_that_starts_it():
    from tempo.steps import Ev, OrderView, builders_for, dispatcher, new_steps, standalone_key
    industry = load_industry("finance")
    c = build_catalog(discover(), industry)
    src = c.maps["standalone"].source.splitlines()
    steps = dispatcher(builders_for(industry, c.maps))
    view = OrderView(id="transfer-1", total=250, items="to Initech", settings={"max_attempts": 2},
                     workflow=standalone_key("finance"), steps=new_steps(industry.standalone_stepper()))
    start = steps.apply(view, Ev("started"))
    assert start.label.startswith("The client starts debit_account as a Standalone Activity")
    (a, _), = start.excerpts[0].highlight
    assert src[a - 1].strip() == "return await client.start_activity("
    run = steps.apply(view, Ev("attempt", "debit_account", attempt=1))
    assert run.label == "debit_account runs on the Worker · attempt 1" and view.steps["charge"].status == "running"
    last = steps.apply(view, Ev("attempt_failed", "debit_account", attempt=2, message="insufficient funds"))
    assert last.label.endswith("No retries left, so the Standalone Activity fails")
    end = steps.apply(view, Ev("failed", "debit_account", message="insufficient funds"))
    assert view.status == "failed" and "result() raises insufficient funds" in end.label


@needs_java
def test_java_tells_an_upsert_from_its_own_set_status_and_keys():
    industry = load_industry("travel")
    c = build_catalog(discover(), industry, [PYTHON, JAVA])
    java = c.sdk_maps["java"]["search"].source.splitlines()
    steps = SdkSteps(dispatcher(builders_for(industry, c.maps)),
                     {"java": dispatcher(builders_for(industry, c.sdk_maps["java"], JAVA, c.maps))})
    view = OrderView(id="booking-1", total=900, items="LIS", settings={}, workflow="SearchableBookingWorkflow",
                     steps=new_steps(industry.steppers["search"]))
    assert steps.apply(view, Ev("upserted", message=json.dumps({"BookingTotal": 900}))) is None
    assert steps.apply(view, Ev("upserted", message=json.dumps({"BookingStatus": "holding flight"}))) is None
    step = steps.apply(view, Ev("scheduled", "hold_flight"))
    theirs = step.sdks["java"]
    assert theirs["label"].startswith('The Workflow sets BookingTotal = 900 and BookingStatus = "holding flight" '
                                      "with Workflow.upsertTypedSearchAttributes, then calls activities.holdFlight()")
    shown = lines_of("\n".join(java), theirs["excerpts"][0].highlight)
    for code in ('setStatus("holding flight");', "STATUS.valueSet(status)", "TOTAL.valueSet(", "holdFlight(booking)"):
        assert code in shown
    keys = c.payload["sdks"]["java"]["features"]["search"]["highlight"]["search"]
    assert "SearchAttributeKey.forKeyword(\"BookingStatus\")" in lines_of("\n".join(java), keys)


@needs_java
def test_java_shows_the_activity_client_that_starts_a_standalone_activity():
    from tempo.steps import standalone_key
    industry = load_industry("finance")
    c = build_catalog(discover(), industry, [PYTHON, JAVA])
    steps = SdkSteps(dispatcher(builders_for(industry, c.maps)),
                     {"java": dispatcher(builders_for(industry, c.sdk_maps["java"], JAVA, c.maps))})
    view = OrderView(id="transfer-1", total=250, items="to Initech", settings={"max_attempts": 2},
                     workflow=standalone_key("finance"), steps=new_steps(industry.standalone_stepper()))
    theirs = steps.apply(view, Ev("started")).sdks["java"]
    assert theirs["label"].startswith("The client starts debitAccount as a Standalone Activity")
    (a, _), = theirs["excerpts"][0].highlight
    assert c.sdk_maps["java"]["standalone"].source.splitlines()[a - 1].strip().startswith(
        "return client.start(TransferActivities.class,")
    assert c.payload["sdks"]["java"]["labels"]["standalone"] == "Standalone.java"
