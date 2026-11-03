from cockpit.features.orders.activities import ALL
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="signals", title="Signals", group="Basics", order=50,
    workflows=[OrderWorkflow], activities=ALL,
    knobs=["approval_threshold"], actions=["place_large_order", "approve"], hot_steps=["approve"],
    story="Large orders wait for a manager. The Workflow waits on wait_condition until the approve Signal arrives.",
    highlight={"workflows.py": ["fn:approve", "wait"]},
)
