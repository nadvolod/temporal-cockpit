from cockpit.registry import Feature

FEATURE = Feature(
    id="nexus", title="Nexus", group="Teams", order=80,
    knobs=["activity_duration"], actions=["place_nexus_order"], hot_steps=["ship"],
    highlight={"nexus": ["op:@operation"], "partner": ["fn:@operation"]},
    files=["nexus", "service", "partner"], workflow="nexus",
)
