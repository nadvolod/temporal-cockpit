import pytest

from tempo import knobs


def test_defaults_split_by_scope():
    assert knobs.defaults("workflow-input") == {"max_attempts": 5, "approval_threshold": 500, "timer_seconds": 60,
                                               "timer_mode": "window", "api_timeout": 5}
    assert set(knobs.defaults("runtime")) == {"payment_failure_rate", "activity_duration", "ship_fails", "api_delay"}
    assert knobs.defaults("worker") == {"workflow_cache_size": 1000}


def test_validate_clamps():
    out = knobs.validate({"activity_duration": 42, "max_attempts": 0.4, "payment_failure_rate": -1, "ship_fails": 1})
    assert out == {"activity_duration": 10.0, "max_attempts": 1, "payment_failure_rate": 0.0, "ship_fails": True}


def test_validate_rejects_unknown():
    with pytest.raises(KeyError):
        knobs.validate({"nope": 1})


def test_a_choice_knob_takes_only_its_options():
    assert knobs.validate({"timer_mode": "deadline"}) == {"timer_mode": "deadline"}
    with pytest.raises(ValueError):
        knobs.validate({"timer_mode": "forever"})
