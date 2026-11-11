from cockpit.registry import Feature

FEATURE = Feature(
    id="workers", title="Workers", group="Basics", order=30,
    knobs=["activity_duration"], actions=["place_order"], hot_steps=["*"],
    highlight={"worker": ["fn:main"]},
)
