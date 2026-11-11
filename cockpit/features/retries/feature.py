from cockpit.registry import Feature

FEATURE = Feature(
    id="retries", title="Retries & timeouts", group="Basics", order=40,
    knobs=["payment_failure_rate", "max_attempts", "activity_duration"], actions=["place_order"],
    hot_steps=["@charge"],
    highlight={"activities": ["fn:@charge"]},
)
