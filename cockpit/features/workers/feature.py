from cockpit.features.orders.activities import ALL
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="workers", title="Workers", group="Basics", order=30,
    workflows=[OrderWorkflow], activities=ALL,
    knobs=["activity_duration"], actions=["place_order"], hot_steps=["*"],
    story="Kill the Worker in the middle of an order. Nothing is lost. Restart it and the order carries on. The Worker traffic tab shows the Worker pulling every task.",
    highlight={"worker.py": ["fn:main"]},
)
