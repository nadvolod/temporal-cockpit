from cockpit.features.orders.activities import (charge_payment, reserve_inventory, send_confirmation,
                                                ship_to_address)
from cockpit.features.resumable.stepper import RESUMABLE_STEPPER
from cockpit.features.resumable.steps import build
from cockpit.features.resumable.workflows import ResumableOrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="resumable", title="Resumable Activity", group="Resilience", order=75,
    workflows=[ResumableOrderWorkflow],
    activities=[reserve_inventory, charge_payment, ship_to_address, send_confirmation],
    knobs=["max_attempts"], actions=["place_resumable_order", "retry_with_correction", "query_status"],
    hot_steps=["ship_to_address", "correct"],
    story="The address has no ZIP code, so retrying can't fix it. When retries run out the Workflow "
          "doesn't fail: it parks on wait_condition until an operator sends retry_with_correction "
          "with a fixed address, then ships again. Lower Max attempts to park sooner.",
    highlight={"workflows.py": ["fn:retry_with_correction", "wait", "handler"],
               "activities.py": ["fn:ship_to_address"]},
    files={"workflows.py": "cockpit.features.resumable.workflows",
           "activities.py": "cockpit.features.orders.activities"},
    workflow=ResumableOrderWorkflow, stepper=RESUMABLE_STEPPER, step_builder=build,
)
