"""How the order card's stepper maps onto a Nexus order and its shipment."""

NEXUS_STEPPER: list[tuple[str, str, str | None]] = [
    ("reserve", "Reserve", "reserve_inventory"),
    ("charge", "Charge", "charge_payment"),
    ("ship", "Ship", None),  # a Nexus Operation, not an Activity
    ("notify", "Notify", "send_confirmation"),
]
SHIPMENT_STEPPER: list[tuple[str, str, str | None]] = [
    ("label", "Label", "create_label"),
    ("pickup", "Pickup", "schedule_pickup"),
]
SHIPMENT_STEP: dict[str, str] = {a: k for k, _, a in SHIPMENT_STEPPER if a}
