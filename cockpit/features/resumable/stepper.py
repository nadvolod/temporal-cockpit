"""How the order card's stepper maps onto a resumable order."""

RESUMABLE_STEPPER: list[tuple[str, str, str | None]] = [
    ("reserve", "Reserve", "reserve_inventory"),
    ("charge", "Charge", "charge_payment"),
    ("ship", "Ship", "ship_to_address"),
    ("correct", "Correction", None),
    ("notify", "Notify", "send_confirmation"),
]
RESUMABLE_STEP: dict[str, str] = {a: k for k, _, a in RESUMABLE_STEPPER if a}
