from pathlib import Path

import pytest

from cockpit import knobs
from cockpit.industries.ecommerce import activities, workflows
from cockpit.linemap import build

NAMES = {f.__name__ for f in activities.ALL}


def line_of(source: str, snippet: str) -> int:
    for n, line in enumerate(source.splitlines(), 1):
        if snippet in line:
            return n
    raise AssertionError(snippet)


@pytest.fixture(scope="module")
def wf():
    return build(Path(workflows.__file__), NAMES, set(knobs.KNOBS))


@pytest.fixture(scope="module")
def act():
    return build(Path(activities.__file__), NAMES, set(knobs.KNOBS))


def test_execute_activity_call_sites(wf):
    start = line_of(wf.source, "reserve_inventory, order, retry_policy")
    assert wf.calls["reserve_inventory"] == [(start - 1, start)]


def test_reference_lines_after_calls(wf):
    assert (line_of(wf.source, "compensations.append(release_inventory)"),) * 2 in wf.refs["release_inventory"]


def test_signal_query_wait_handler_run(wf):
    assert wf.signals["approve"][0] == line_of(wf.source, "@workflow.signal")
    assert wf.queries["get_status"][0] == line_of(wf.source, "@workflow.query")
    assert wf.waits == [(line_of(wf.source, "wait_condition"),) * 2]
    assert wf.handlers[0][0] == line_of(wf.source, "except ActivityError")
    assert wf.run_head == (line_of(wf.source, "@workflow.run"), line_of(wf.source, "async def run"))
    assert (line_of(wf.source, "            return self.status"),) * 2 in wf.returns
    raise_line = wf.source.splitlines().index("            raise") + 1
    assert (raise_line,) * 2 in wf.raises


def test_knob_reads(wf, act):
    assert wf.knobs["max_attempts"] == [line_of(wf.source, "settings.max_attempts")]
    assert act.knobs["payment_failure_rate"] == [line_of(act.source, "settings.payment_failure_rate")]


def test_activity_function_ranges(act):
    start, end = act.functions["charge_payment"]
    assert start == line_of(act.source, "async def charge_payment") - 1  # includes the decorator
    assert end == line_of(act.source, "return await payments.charge")


def test_execute_operation_calls_are_mapped(tmp_path):
    src = tmp_path / "wf.py"
    src.write_text(
        "async def run():\n"
        "    client = make()\n"
        "    await client.execute_operation(\n"
        "        Service.ship, order)\n")
    fm = build(src, set(), set())
    assert fm.operations == {"ship": [(3, 4)]}


def test_update_and_its_validator(wf):
    assert wf.updates["apply_coupon"][0] == line_of(wf.source, "@workflow.update")
    assert wf.validators["apply_coupon"][0] == line_of(wf.source, "@apply_coupon.validator")


def test_fails_are_the_raise_lines_of_each_activity(act):
    assert act.fails["charge_payment"] == [line_of(act.source, 'raise PaymentGatewayError')]
    assert act.fails["ship_order"] == [line_of(act.source, 'raise ApplicationError')]
    assert "reserve_inventory" not in act.fails
