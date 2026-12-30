from tempo.registry import Feature

# A long Activity hears a cancel only when it heartbeats, and a retry resumes from its last heartbeat's details
FEATURE = Feature(
    id="heartbeats", title="Heartbeats", group="Resilience", order=76,
    knobs=["heartbeats", "activity_duration"],
    actions=["place_heartbeat_order", "cancel_order", "query_status"], hot_steps=["@pack", "cancel"],
    highlight={"heartbeat": ["arg:heartbeat_timeout", "handler"], "activities": ["heartbeat", "cancelled"]},
    files=["heartbeat", "activities", "worker"], workflow="heartbeat",
)
