from cockpit.features.orders.activities import ALL
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="activities", title="Activities", group="Basics", order=20,
    workflows=[OrderWorkflow], activities=ALL,
    knobs=["activity_duration"], actions=["place_order"], hot_steps=["*"],
    story="Everything that touches the outside world is an Activity. The Workflow calls them; Temporal records every result.",
    highlight={"activities.py": ["fn:reserve_inventory", "fn:charge_payment", "fn:ship_order", "fn:send_confirmation"]},
)
