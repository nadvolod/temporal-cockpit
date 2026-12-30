from tempo.registry import Feature

# Who may call a Partner team's Endpoint, and how that differs between the Dev server and Temporal Cloud
FEATURE = Feature(
    id="access", title="Nexus access", group="Teams", order=82,
    knobs=["activity_duration"],
    actions=["place_nexus_order", "call_from_outside", "allow_outside", "reset_allowlist"], hot_steps=["ship"],
    highlight={"nexus": ["op:@operation"], "outside": ["op:@operation"], "endpoint": ["fn:allow"]},
    files=["nexus", "outside", "endpoint"], workflow="nexus",
)
