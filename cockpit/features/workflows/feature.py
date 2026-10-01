from cockpit.features.orders.activities import ALL
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="workflows", title="Workflows", group="Basics", order=10,
    workflows=[OrderWorkflow], activities=ALL,
    knobs=["activity_duration"], actions=["place_order"], hot_steps=["*"],
    story="One Python class describes the whole order. Place an order and watch the Workflow step through it.",
    highlight={"workflows.py": ["fn:run"]},
)
