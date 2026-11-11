from cockpit.registry import Feature

FEATURE = Feature(
    id="activities", title="Activities", group="Basics", order=20,
    knobs=["activity_duration"], actions=["place_order"], hot_steps=["*"],
    highlight={"activities": ["fn:@reserve", "fn:@charge", "fn:@ship", "fn:@notify"]},
)
