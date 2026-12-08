from tempo.registry import Feature

FEATURE = Feature(
    id="timers", title="Timers", group="Resilience", order=78,
    knobs=["timer_mode", "api_delay", "api_timeout", "timer_seconds", "workflow_cache_size"], actions=["place_timer_order", "query_status"],
    hot_steps=["timer", "@api"],
    highlight={"timer": ["knob:timer_mode", "timer"], "api": ["fn:@api"], "worker": ["knob:workflow_cache_size", "arg:max_concurrent_activities"]},
    files=["timer", "api", "worker"], workflow="timer",
)
