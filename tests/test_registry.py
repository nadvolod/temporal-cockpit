from cockpit.catalog import build_catalog
from cockpit.registry import all_activities, all_workflows, discover

V1 = ["workflows", "activities", "workers", "retries", "signals", "queries", "saga"]


def test_discovers_v1_features_in_order():
    assert [f.id for f in discover()] == V1


def test_union_of_workflows_and_activities():
    features = discover()
    assert [w.__name__ for w in all_workflows(features)] == ["OrderWorkflow"]
    assert len(all_activities(features)) == 6


def test_catalog_payload_shape():
    cat = build_catalog(discover())
    p = cat.payload
    assert [f["id"] for f in p["features"]] == V1
    assert "workflows.py" in p["files"] and "activities.py" in p["files"]
    retries = next(f for f in p["features"] if f["id"] == "retries")
    assert retries["highlight"]["activities.py"] == [list(cat.maps["activities.py"].functions["charge_payment"])]
    line = str(cat.maps["activities.py"].knobs["payment_failure_rate"][0])
    assert p["ghosts"]["activities.py"][line] == "payment_failure_rate"
    assert p["stepper"][0] == {"key": "reserve", "label": "Reserve"}


def test_unknown_knob_in_feature_is_rejected():
    import pytest
    from cockpit.registry import Feature
    with pytest.raises(ValueError):
        Feature("x", "X", "Basics", 99, [], [], ["nope"], [], [], "", {})


def test_workers_feature_highlights_worker_main():
    cat = build_catalog(discover())
    workers = next(f for f in cat.payload["features"] if f["id"] == "workers")
    assert workers["highlight"]["worker.py"]
    assert workers["highlight"]["worker.py"] == [list(cat.maps["worker.py"].functions["main"])]
