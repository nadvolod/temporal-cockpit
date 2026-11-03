from cockpit.registry import Feature

FEATURE = Feature(
    id="workflows", title="Workflows", group="Basics", order=10,
    knobs=["activity_duration"], actions=["place_order"], hot_steps=["*"],
    highlight={"workflows": ["fn:run"]},
)
