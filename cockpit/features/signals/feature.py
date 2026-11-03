from cockpit.registry import Feature

FEATURE = Feature(
    id="signals", title="Signals", group="Basics", order=50,
    knobs=["approval_threshold"], actions=["place_large_order", "approve"], hot_steps=["approve"],
    highlight={"workflows": ["fn:approve", "wait"]},
)
