from tempo.registry import Feature

FEATURE = Feature(
    id="standalone", title="Standalone Activity", group="Basics", order=25,
    knobs=["payment_failure_rate", "max_attempts"], actions=["place_standalone"], hot_steps=["*"],
    highlight={"standalone": ["fn:run_standalone"], "activities": ["fn:@charge"]},
    files=["standalone", "activities", "worker"],
)
