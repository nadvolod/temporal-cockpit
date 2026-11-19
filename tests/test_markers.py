import pytest

from tempo.markers import MarkerError, parse

JAVA = """\
class OrderWorkflowImpl {
  // @tempo begin signal:approve
  public void approve() {
    approved = true;
  }
  // @tempo end
  // @tempo begin run
  public String run(Order order) {   // @tempo run_head
    activities.reserveInventory(order); // @tempo call:reserve_inventory
    if (rate > 0) throw new Boom(); // @tempo fail:charge_payment raise
    // @tempo begin handler
    } catch (ActivityFailure e) {
      saga.compensate();
    // @tempo end
  }
  // @tempo end
}
"""


@pytest.fixture
def fm():
    return parse(JAVA, "OrderWorkflow.java")


def line(fm, snippet):
    return next(n for n, text in enumerate(fm.source.splitlines(), 1) if snippet in text)


def test_markers_are_removed_from_the_source(fm):
    assert "@tempo" not in fm.source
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
    ("// @tempo begin fn:x\n", "begin without end"),
    ("// @tempo end\n", "end without begin"),
    ("x(); // @tempo nope:x\n", "unknown marker kind"),
    ("// @tempo fn:x\n", "must be begin or end"),
    ("// @tempo begin fn:a fn:b\n// @tempo end\n", "exactly one item"),
])
def test_bad_markers_fail_loudly(text, message):
    with pytest.raises(MarkerError, match=message):
        parse(text, "X.java")
