from cockpit.features.orders.activities import ALL
from cockpit.features.orders.workflows import OrderWorkflow
from cockpit.registry import Feature

FEATURE = Feature(
    id="messages", title="Signal, Query, Update", group="Basics", order=65,
    workflows=[OrderWorkflow], activities=ALL,
    knobs=["approval_threshold"], actions=["place_large_order", "approve", "query_status", "apply_coupon"],
    hot_steps=["approve", "update"],
    story="Three ways to talk to a running Workflow. A Query reads self.status and leaves no trace. A Signal "
          "(approve) is written to the history but returns nothing. An Update (apply_coupon) is written to the "
          "history and returns the new total, and its validator can reject it first. Place a large order, apply "
          "the coupon, then approve.",
    highlight={"workflows.py": ["fn:get_status", "fn:approve", "fn:apply_coupon", "fn:validate_coupon"]},
)
