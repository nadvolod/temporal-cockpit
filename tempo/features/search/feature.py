from tempo.registry import Feature

FEATURE = Feature(
    id="search", title="Search Attributes", group="Basics", order=67,
    knobs=["activity_duration"], actions=["place_search_order", "find_runs"], hot_steps=["upsert"],
    highlight={"search": ["searchkey", "upsert"]},
    files=["search", "activities"], workflow="search",
)
