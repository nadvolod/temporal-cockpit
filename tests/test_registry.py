from cockpit.catalog import build_catalog
from cockpit.registry import all_activities, all_workflows, discover

V1 = ["workflows", "activities", "workers", "retries", "signals", "queries", "messages", "saga", "resumable", "nexus"]


def test_discovers_v1_features_in_order():
    assert [f.id for f in discover()] == V1


def test_union_of_workflows_and_activities():
    features = discover()
    assert [w.__name__ for w in all_workflows(features)] == ["OrderWorkflow", "ResumableOrderWorkflow",
                                                                  "NexusOrderWorkflow"]
    assert len(all_activities(features)) == 7  # the order Activities plus ship_to_address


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


def test_existing_features_keep_the_shared_files_and_stepper():
    p = build_catalog(discover()).payload
    saga = next(f for f in p["features"] if f["id"] == "saga")
    assert saga["files"] == ["workflows.py", "activities.py", "worker.py"]
    assert saga["team"] is None and saga["workflow"] == "OrderWorkflow"
    assert p["steppers"]["OrderWorkflow"] == p["stepper"]


def test_nexus_feature_has_its_own_tabs_team_and_steppers():
    cat = build_catalog(discover())
    p = cat.payload
    nexus = next(f for f in p["features"] if f["id"] == "nexus")
    assert nexus["files"] == ["nexus/workflows.py", "nexus/service.py", "nexus/shipping.py"]
    assert [p["labels"][k] for k in nexus["files"]] == ["workflows.py", "service.py", "shipping.py"]
    assert nexus["team"] == {"id": "shipping", "label": "shipping", "namespace": "shipping", "endpoint": "shipping"}
    assert nexus["workflow"] == "NexusOrderWorkflow"
    assert nexus["highlight"]["nexus/workflows.py"] == [list(s) for s in cat.maps["nexus/workflows.py"].operations["ship"]]
    assert nexus["highlight"]["nexus/shipping.py"] == [list(cat.maps["nexus/shipping.py"].functions["ship"])]
    assert [r["key"] for r in p["steppers"]["NexusOrderWorkflow"]] == ["reserve", "charge", "ship", "notify"]
    assert [r["key"] for r in p["steppers"]["ShipmentWorkflow"]] == ["label", "pickup"]
    assert cat.steppers["ShipmentWorkflow"][0] == ("label", "Label", "create_label")
    # the shipping Activities are known, so their calls map to lines
    assert cat.maps["nexus/shipping.py"].calls["create_label"]
    assert p["file_order"] == ["workflows.py", "activities.py", "worker.py"]


def test_all_teams():
    from cockpit.registry import all_teams
    assert [t.id for t in all_teams(discover())] == ["shipping"]
