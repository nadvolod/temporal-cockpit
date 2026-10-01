"""How the order card's stepper maps onto the order Workflow."""

# (key, label, Activity that does this step or None)
STEPPER: list[tuple[str, str, str | None]] = [
    ("reserve", "Reserve", "reserve_inventory"),
    ("approve", "Approval", None),
    ("charge", "Charge", "charge_payment"),
    ("ship", "Ship", "ship_order"),
    ("notify", "Notify", "send_confirmation"),
]
# compensation Activity -> the step it undoes
COMPENSATES: dict[str, str] = {"release_inventory": "reserve", "refund_payment": "charge"}
WAIT_STEP = "approve"
ACTIVITY_STEP: dict[str, str] = {a: k for k, _, a in STEPPER if a}
