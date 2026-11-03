from cockpit.registry import Feature

FEATURE = Feature(
    id="queries", title="Queries", group="Basics", order=60,
    knobs=[], actions=["place_order", "query_status"], hot_steps=[],
    highlight={"workflows": ["fn:get_status"]},
)
