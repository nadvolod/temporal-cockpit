from cockpit.registry import Feature

FEATURE = Feature(
    id="saga", title="Saga compensation", group="Resilience", order=70,
    knobs=["ship_fails"], actions=["place_order"], hot_steps=["compensation"],
    highlight={"workflows": ["handler"]},
)
