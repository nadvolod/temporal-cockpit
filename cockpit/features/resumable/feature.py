from cockpit.registry import Feature

FEATURE = Feature(
    id="resumable", title="Resumable Activity", group="Resilience", order=75,
    knobs=["max_attempts"], actions=["place_resumable_order", "retry_with_correction", "query_status"],
    hot_steps=["@fix", "correct"],
    highlight={"resumable": ["fn:retry_with_correction", "wait", "handler"], "activities": ["fn:@fix"]},
    files=["resumable", "activities"], workflow="resumable",
)
