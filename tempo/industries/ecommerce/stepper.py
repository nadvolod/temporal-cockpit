"""How an order card's rows map onto each order Workflow."""

# (key, label, Activity that does this step or None)
STEPPER = [
    ("reserve", "Reserve", "reserve_inventory"),
    ("approve", "Approval", None),
    ("charge", "Charge", "charge_payment"),
    ("ship", "Ship", "ship_order"),
    ("notify", "Notify", "send_confirmation"),
]
RESUMABLE_STEPPER = [
    ("reserve", "Reserve", "reserve_inventory"),
    ("charge", "Charge", "charge_payment"),
    ("ship", "Ship", "ship_to_address"),
    ("correct", "Correction", None),
    ("notify", "Notify", "send_confirmation"),
]
NEXUS_STEPPER = [
    ("reserve", "Reserve", "reserve_inventory"),
    ("charge", "Charge", "charge_payment"),
    ("ship", "Ship", None),  # a Nexus Operation, not an Activity
    ("notify", "Notify", "send_confirmation"),
]
SEARCH_STEPPER = [  # no approval: every run indexes itself and finishes
    ("reserve", "Reserve", "reserve_inventory"),
    ("charge", "Charge", "charge_payment"),
    ("ship", "Ship", "ship_order"),
    ("notify", "Notify", "send_confirmation"),
]
TIMER_STEPPER = [
    ("api", "Quote", "quote_shipping"),  # a real HTTP call
    ("timer", "Cancel window", None),  # a durable Timer, not an Activity
    ("ship", "Ship", "ship_order"),
    ("notify", "Notify", "send_confirmation"),
]
SHIPMENT_STEPPER = [
    ("label", "Label", "create_label"),
    ("pickup", "Pickup", "schedule_pickup"),
]
OUTSIDE_STEPPER = [  # the Outside team's run: one call through the Partner team's Endpoint
    ("ship", "Ship", None),
]
HEARTBEAT_STEPPER = [  # a long Activity that heartbeats, and a row for the customer's cancel
    ("reserve", "Reserve", "reserve_inventory"),
    ("charge", "Charge", "charge_payment"),
    ("pack", "Pack", "pack_order"),
    ("cancel", "Cancellation", None),
    ("notify", "Notify", "send_confirmation"),
]
# compensation Activity -> the step it undoes
COMPENSATES = {"release_inventory": "reserve", "refund_payment": "charge"}
