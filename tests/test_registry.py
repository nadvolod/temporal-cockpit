import pytest

from tempo.catalog import build_catalog
from tempo.industries import NAMES, ROLES
from tempo.registry import Feature, all_activities, all_teams, all_workflows, discover, load_industries, load_industry

LESSONS = ["workflows", "activities", "workers", "retries", "signals", "queries", "messages", "saga", "resumable",
           "timers", "nexus"]
ECOMMERCE = load_industry("ecommerce")


def test_discovers_the_lessons_in_order():
    assert [f.id for f in discover()] == LESSONS


def test_unknown_knob_in_feature_is_rejected():
    with pytest.raises(ValueError):
        Feature("x", "X", "Basics", 99, ["nope"], [], [], {})


def test_unknown_industry_is_refused():
    with pytest.raises(KeyError):
        load_industry("mining")


def test_one_worker_runs_every_industry():
    industries = load_industries()
    names = [w.__name__ for w in all_workflows(industries)]
    assert len(names) == len(set(names)) == len(ROLES) * len(industries)  # Workflow type names never collide
    acts = [a.__name__ for a in all_activities(industries)]
    assert len(acts) == len(set(acts))
    assert len({t.namespace for t in all_teams(industries)}) == len(industries)


def test_industry_supplies_every_role_each_lesson_needs(industry):
    """Every highlight resolves to lines, and every name a Lesson points at is in the code."""
    assert set(industry.workflows) == set(ROLES) and set(industry.steppers) == set(ROLES)
    assert set(industry.names) == set(NAMES)
    assert set(industry.stories) == set(LESSONS)
    cat = build_catalog(discover(), industry)
    for f in cat.payload["features"]:
        for role, items in next(x for x in discover() if x.id == f["id"]).highlight.items():
            assert f["highlight"][role], (industry.id, f["id"], role, items)
            assert len(f["highlight"][role]) >= len(items) - ("wait" in items) - ("handler" in items), \
                (industry.id, f["id"], role)
        assert f["files"] and all(k in cat.payload["files"] for k in f["files"])
    acts = {a.__name__ for a in industry.activities}
    for role in ("reserve", "charge", "ship", "notify", "fix"):
        assert industry.names[role] in acts, role
    for rows in industry.steppers.values():
        assert all(a in acts for _, _, a in rows if a)
    assert set(industry.compensates) <= acts and set(industry.compensates.values()) == {"reserve", "charge"}
    for rows in industry.team.steppers.values():
        assert all(a in {x.__name__ for x in industry.team.activities} for _, _, a in rows if a)
    assert {"place_large", "large_extra", "place_resumable", "place_nexus", "place_timer", "approval", "correction"} \
        <= set(industry.text)


def test_catalog_payload_shape():
    cat = build_catalog(discover(), ECOMMERCE)
    p = cat.payload
    assert [f["id"] for f in p["features"]] == LESSONS
    assert "workflows" in p["files"] and "activities" in p["files"]
    retries = next(f for f in p["features"] if f["id"] == "retries")
    assert retries["highlight"]["activities"] == [list(cat.maps["activities"].functions["charge_payment"])]
    assert retries["hot_steps"] == ["charge_payment"]
    line = str(cat.maps["activities"].knobs["payment_failure_rate"][0])
    assert p["ghosts"]["activities"][line] == "payment_failure_rate"
    assert p["stepper"][0] == {"key": "reserve", "label": "Reserve"}
    assert p["industry"]["update"] == "apply_coupon" and p["industry"]["noun"] == "order"


def test_workers_feature_highlights_worker_main():
    cat = build_catalog(discover(), ECOMMERCE)
    workers = next(f for f in cat.payload["features"] if f["id"] == "workers")
    assert workers["highlight"]["worker"] == [list(cat.maps["worker"].functions["main"])]


def test_existing_features_keep_the_shared_files_and_stepper():
    p = build_catalog(discover(), ECOMMERCE).payload
    saga = next(f for f in p["features"] if f["id"] == "saga")
    assert saga["files"] == ["workflows", "activities", "worker"]
    assert [p["labels"][k] for k in saga["files"]] == ["workflows.py", "activities.py", "worker.py"]
    assert saga["team"] is None and saga["workflow"] == "OrderWorkflow"
    assert p["steppers"]["OrderWorkflow"] == p["stepper"]


def test_messages_highlights_the_update_and_its_validator():
    cat = build_catalog(discover(), ECOMMERCE)
    messages = next(f for f in cat.payload["features"] if f["id"] == "messages")
    wf = cat.maps["workflows"]
    assert [list(wf.updates["apply_coupon"]), list(wf.validators["apply_coupon"])] == \
        messages["highlight"]["workflows"][2:]


def test_nexus_feature_has_its_own_tabs_team_and_steppers():
    cat = build_catalog(discover(), ECOMMERCE)
    p = cat.payload
    nexus = next(f for f in p["features"] if f["id"] == "nexus")
    assert nexus["files"] == ["nexus", "service", "partner"]
    assert [p["labels"][k] for k in nexus["files"]] == ["nexus.py", "service.py", "shipping.py"]
    assert nexus["team"] == {"id": "shipping", "label": "shipping", "namespace": "shipping", "endpoint": "shipping"}
    assert nexus["workflow"] == "NexusOrderWorkflow"
    assert nexus["highlight"]["nexus"] == [list(s) for s in cat.maps["nexus"].operations["ship"]]
    assert nexus["highlight"]["partner"] == [list(cat.maps["partner"].functions["ship"])]
    assert [r["key"] for r in p["steppers"]["NexusOrderWorkflow"]] == ["reserve", "charge", "ship", "notify"]
    assert [r["key"] for r in p["steppers"]["ShipmentWorkflow"]] == ["label", "pickup"]
    assert cat.steppers["ShipmentWorkflow"][0] == ("label", "Label", "create_label")
    # the shipping Activities are known, so their calls map to lines
    assert cat.maps["partner"].calls["create_label"]
    assert p["file_order"] == ["workflows", "activities", "worker"]


def test_knob_labels_come_from_the_industry():
    p = build_catalog(discover(), ECOMMERCE).payload
    assert next(k for k in p["knobs"] if k["id"] == "payment_failure_rate")["label"] == "Payment failure rate"


def test_timers_feature_highlights_the_mode_branches_the_sleep_and_the_cache_size():
    cat = build_catalog(discover(), ECOMMERCE)
    timers = next(f for f in cat.payload["features"] if f["id"] == "timers")
    assert timers["files"] == ["timer", "api", "worker"] and timers["workflow"] == "TimerOrderWorkflow"
    assert timers["highlight"]["api"] == [list(cat.maps["api"].functions["quote_shipping"])]
    source = cat.payload["files"]["timer"].splitlines()
    lines = [source[a - 1] for a, _ in timers["highlight"]["timer"]]
    assert sum("settings.timer_mode ==" in x for x in lines) == 2  # the timeout and deadline branches
    assert sum("workflow.sleep(" in x for x in lines) == 1
    lines = [cat.payload["files"]["worker"].splitlines()[n - 1] for n, _ in timers["highlight"]["worker"]]
    assert any("max_cached_workflows=settings.workflow_cache_size" in x for x in lines)
    assert any("max_concurrent_activities=1000" in x for x in lines)
    assert [r["key"] for r in cat.payload["steppers"]["TimerOrderWorkflow"]] == ["api", "timer", "ship", "notify"]


def test_the_catalog_says_which_workflows_take_the_update():
    for industry in load_industries():
        updates = build_catalog(discover(), industry).payload["updates"]
        assert updates[industry.workflows["main"].__name__] == [industry.names["update"]]
        assert all(updates[industry.workflows[r].__name__] == [] for r in ("resumable", "nexus", "timer"))
