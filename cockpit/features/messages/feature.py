from cockpit.registry import Feature

FEATURE = Feature(
    id="messages", title="Signal, Query, Update", group="Basics", order=65,
    knobs=["approval_threshold"], actions=["place_large_order", "approve", "query_status", "send_update"],
    hot_steps=["approve", "update"],
    highlight={"workflows": ["fn:get_status", "fn:approve", "fn:@update", "validator:@update"]},
)
