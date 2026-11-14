import pytest

from cockpit.markers import MarkerError, parse

JAVA = """\
class OrderWorkflowImpl {
  // @cockpit begin signal:approve
  public void approve() {
    approved = true;
  }
  // @cockpit end
  // @cockpit begin run
  public String run(Order order) {   // @cockpit run_head
    activities.reserveInventory(order); // @cockpit call:reserve_inventory
    if (rate > 0) throw new Boom(); // @cockpit fail:charge_payment raise
    // @cockpit begin handler
    } catch (ActivityFailure e) {
      saga.compensate();
    // @cockpit end
  }
  // @cockpit end
}
"""


@pytest.fixture
def fm():
    return parse(JAVA, "OrderWorkflow.java")


def line(fm, snippet):
    return next(n for n, text in enumerate(fm.source.splitlines(), 1) if snippet in text)


def test_markers_are_removed_from_the_source(fm):
    assert "@cockpit" not in fm.source
    assert "  public String run(Order order) {\n" in fm.source
    assert fm.source.endswith("}\n")


def test_begin_end_spans_count_stripped_lines(fm):
    assert fm.signals["approve"] == (line(fm, "public void approve"), line(fm, "approved = true") + 1)
    assert fm.functions["approve"] == fm.signals["approve"]
    assert fm.run == (line(fm, "public String run"), line(fm, "saga.compensate") + 1)
    assert fm.functions["run"] == fm.run


def test_trailing_markers_cover_their_line(fm):
    n = line(fm, "reserveInventory")
    assert fm.calls["reserve_inventory"] == [(n, n)]
    assert fm.run_head == (line(fm, "public String run"),) * 2


def test_one_line_can_carry_several_items(fm):
    n = line(fm, "throw new Boom")
    assert fm.fails["charge_payment"] == [n]
    assert fm.raises == [(n, n)]


def test_nested_spans(fm):
    assert fm.handlers == [(line(fm, "catch (ActivityFailure"), line(fm, "saga.compensate"))]


@pytest.mark.parametrize("text,message", [
    ("// @cockpit begin fn:x\n", "begin without end"),
    ("// @cockpit end\n", "end without begin"),
    ("x(); // @cockpit nope:x\n", "unknown marker kind"),
    ("// @cockpit fn:x\n", "must be begin or end"),
    ("// @cockpit begin fn:a fn:b\n// @cockpit end\n", "exactly one item"),
])
def test_bad_markers_fail_loudly(text, message):
    with pytest.raises(MarkerError, match=message):
        parse(text, "X.java")
