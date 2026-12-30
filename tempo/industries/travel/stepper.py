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
SEARCH_STEPPER = [  # no approval: every run indexes itself and finishes
    ("reserve", "Flight", "hold_flight"),
    ("charge", "Charge", "charge_card"),
    ("ship", "Hotel", "book_hotel"),
    ("notify", "Itinerary", "send_itinerary"),
]
TIMER_STEPPER = [
    ("api", "Rates", "check_hotel_rates"),  # a real HTTP call
    ("timer", "Free cancel", None),  # a durable Timer, not an Activity
    ("ship", "Hotel", "book_hotel"),
    ("notify", "Itinerary", "send_itinerary"),
]
TICKET_STEPPER = [
    ("seat", "Seat", "confirm_seat"),
    ("eticket", "E-ticket", "issue_eticket"),
]
OUTSIDE_STEPPER = [  # the Outside team's run: one call through the Partner team's Endpoint
    ("ship", "Ticket", None),
]
HEARTBEAT_STEPPER = [  # a long Activity that heartbeats, and a row for the customer's cancel
    ("reserve", "Flight", "hold_flight"),
    ("charge", "Charge", "charge_card"),
    ("pack", "Seat group", "assign_group_seats"),
    ("cancel", "Cancellation", None),
    ("notify", "Itinerary", "send_itinerary"),
]
# compensation Activity -> the step it undoes
COMPENSATES = {"release_flight": "reserve", "refund_card": "charge"}
