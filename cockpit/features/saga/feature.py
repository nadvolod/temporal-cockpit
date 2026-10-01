from cockpit.features.orders.activities import ALL
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="saga", title="Saga compensation", group="Resilience", order=70,
    workflows=[OrderWorkflow], activities=ALL,
    knobs=["ship_fails"], actions=["place_order"], hot_steps=["compensation"],
    story="When shipping fails for good, the Workflow undoes what it already did, in reverse: refund the payment, then release the inventory.",
    highlight={"workflows.py": ["handler"]},
)
