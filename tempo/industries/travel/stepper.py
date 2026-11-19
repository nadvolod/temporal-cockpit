"""How a booking card's rows map onto each booking Workflow."""

# (key, label, Activity that does this step or None)
STEPPER = [
    ("reserve", "Flight", "hold_flight"),
    ("approve", "Approval", None),
    ("charge", "Charge", "charge_card"),
    ("ship", "Hotel", "book_hotel"),
    ("notify", "Itinerary", "send_itinerary"),
]
RESUMABLE_STEPPER = [
    ("reserve", "Flight", "hold_flight"),
    ("charge", "Charge", "charge_card"),
    ("ship", "Ticket", "issue_ticket"),
    ("correct", "Correction", None),
    ("notify", "Itinerary", "send_itinerary"),
]
NEXUS_STEPPER = [
    ("reserve", "Flight", "hold_flight"),
    ("charge", "Charge", "charge_card"),
    ("ship", "Ticket", None),  # a Nexus Operation, not an Activity
    ("notify", "Itinerary", "send_itinerary"),
]
TIMER_STEPPER = [
    ("reserve", "Flight", "hold_flight"),
    ("charge", "Charge", "charge_card"),
    ("timer", "Free cancel", None),  # a durable Timer, not an Activity
    ("ship", "Hotel", "book_hotel"),
    ("notify", "Itinerary", "send_itinerary"),
]
TICKET_STEPPER = [
    ("seat", "Seat", "confirm_seat"),
    ("eticket", "E-ticket", "issue_eticket"),
]
# compensation Activity -> the step it undoes
COMPENSATES = {"release_flight": "reserve", "refund_card": "charge"}
