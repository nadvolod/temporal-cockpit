from cockpit.features.orders.activities import ALL
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="queries", title="Queries", group="Basics", order=60,
    workflows=[OrderWorkflow], activities=ALL,
    knobs=[], actions=["place_order", "query_status"], hot_steps=[],
    story="Ask a running Workflow what it is doing. The Worker answers from self.status; nothing is added to the history.",
    highlight={"workflows.py": ["fn:get_status"]},
)
