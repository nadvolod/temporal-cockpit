from tempo.registry import Feature

FEATURE = Feature(
    id="timers", title="Timers", group="Resilience", order=78,
    knobs=["timer_seconds", "workflow_cache_size"], actions=["place_timer_order", "query_status"],
    hot_steps=["timer"],
    highlight={"timer": ["timer"], "worker": ["knob:workflow_cache_size"]},
    files=["timer", "activities", "worker"], workflow="timer",
)
