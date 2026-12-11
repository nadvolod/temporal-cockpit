"""Travel: a trip booking holds the flight, charges the card, books the hotel and sends the itinerary."""
import random

from tempo.industries import Industry, Team
from tempo.industries.demo import DemoSettings
from tempo.industries.travel import activities as a
from tempo.industries.travel.airline import TicketWorkflow, TicketingServiceHandler, confirm_seat, issue_eticket
from tempo.industries.travel.models import Booking
from tempo.industries.travel.nexus import NexusBookingWorkflow
from tempo.industries.travel.resumable import ResumableBookingWorkflow
from tempo.industries.travel.api import check_hotel_rates
from tempo.industries.travel.timer import TimerBookingWorkflow
from tempo.industries.travel.stepper import (COMPENSATES, NEXUS_STEPPER, RESUMABLE_STEPPER, TIMER_STEPPER, STEPPER,
                                               TICKET_STEPPER)
from tempo.industries.travel.workflows import BookingWorkflow

SMALL = [(420, "SFO → SEA", 1), (465, "BOS → DCA", 1), (389, "AUS → DEN", 1), (495, "ORD → MSP", 2)]
BAD_PASSPORT = "56781234"  # a digit short: the airline can't ticket it
FIXED_PASSPORT = "567812349"
LARGE_EXTRA = 900  # a large trip is this much over the manager's approval limit


def sample(kind: str, run_id: str, demo: DemoSettings) -> Booking:
    """kind is "small" (no approval needed), "large" (over the threshold) or "resumable"."""
    if kind == "large":
        return Booking(run_id, "SFO → JFK", 4, demo.approval_threshold + LARGE_EXTRA)
    total, route, nights = random.choice([p for p in SMALL if p[0] <= demo.approval_threshold]
                                         or [(demo.approval_threshold, "SFO → SEA", 1)])
    booking = Booking(run_id, route, nights, total)
    if kind == "resumable":
        booking.passport = BAD_PASSPORT
    return booking


INDUSTRY = Industry(
    id="travel", label="Travel", noun="booking", plural="bookings", pane="Trip bookings",
    workflows={"main": BookingWorkflow, "resumable": ResumableBookingWorkflow, "nexus": NexusBookingWorkflow, "timer": TimerBookingWorkflow},
    activities=[*a.ALL, a.issue_ticket, check_hotel_rates],
    modules={"workflows": "tempo.industries.travel.workflows",
             "activities": "tempo.industries.travel.activities",
             "resumable": "tempo.industries.travel.resumable",
             "nexus": "tempo.industries.travel.nexus",
             "timer": "tempo.industries.travel.timer",
             "api": "tempo.industries.travel.api",
             "service": "tempo.industries.travel.service",
             "partner": "tempo.industries.travel.airline"},
    steppers={"main": STEPPER, "resumable": RESUMABLE_STEPPER, "nexus": NEXUS_STEPPER, "timer": TIMER_STEPPER},
    compensates=COMPENSATES,
    names={"api": "check_hotel_rates", "reserve": "hold_flight", "charge": "charge_card", "ship": "book_hotel",
           "notify": "send_itinerary", "fix": "issue_ticket", "update": "add_loyalty_number",
           "operation": "ticket", "service": "TicketingService", "handler": "TicketingServiceHandler"},
    team=Team(id="airline", label="airline", namespace="airline", task_queue="airline", endpoint="airline",
              workflows=[TicketWorkflow], activities=[confirm_seat, issue_eticket],
              handlers=[TicketingServiceHandler], steppers={"TicketWorkflow": TICKET_STEPPER}),
    stories={
        "workflows": "One {lang} class describes the whole trip. Place a booking and watch the Workflow step "
                     "through it.",
        "activities": "Everything that talks to an airline, a hotel or the card network is an Activity. The "
                      "Workflow calls them; Temporal records every result.",
        "workers": "Kill the Worker in the middle of a booking. The held seat isn't lost. Restart it and the "
                   "booking carries on. The Worker traffic tab shows the Worker pulling every task.",
        "retries": "Turn the card failure rate up. {fn:charge_card} has no retry loop; the RetryPolicy retries with "
                   "backoff. Each attempt may run for up to 30 seconds ({timeout:start_to_close}).",
        "signals": "Expensive trips wait for a manager. The Workflow waits on {wait} until the approve "
                   "Signal arrives.",
        "queries": "Ask a running booking what it is doing. The Worker answers from {field:status}; nothing is "
                   "added to the history.",
        "messages": "Three ways to talk to a running Workflow. A Query reads {field:status} and leaves no trace. "
                    "A Signal (approve) is written to the history but returns nothing. An Update "
                    "({fn:add_loyalty_number}) is written to the history and returns the discounted total, and its "
                    "validator can reject it first. Place a large booking, add the loyalty number, then approve.",
        "saga": "When the hotel is sold out, the Workflow undoes what it already did, in reverse: refund the "
                "card, then release the flight.",
        "resumable": "The passport number is a digit short, so retrying can't fix it. When retries run out the "
                     "Workflow doesn't fail: it parks on {wait} until an operator sends "
                     "{fn:retry_with_correction} with the right number, then tickets again. The seat and the charge "
                     "are kept. Lower Max attempts to park sooner.",
        "nexus": "Ticketing belongs to the airline team, in another Namespace. The booking calls it through a "
                 "Nexus Endpoint and waits durably, even while the airline team's Worker is down.",
        "timers": "The booking first asks the hotel for today's rate, a real HTTP call the Worker holds open until {fn:check_hotel_rates} gets an answer. Then the traveller may still cancel for free, so it waits out the window on {sleep}: a durable Timer that Temporal keeps, not the Worker. Place 1,000 bookings and compare the Worker's CPU and RAM while 1,000 API calls are open with the same numbers while 1,000 Timers run. Kill the Worker during the Timers: they still fire, and the hotel is booked once it restarts. Pick a Timer mode to bound the API call: with Activity timeout each attempt gets API time limit ({timeout:start_to_close}) and Temporal retries the slow ones; with Timer deadline the Workflow waits on {wait} for the answer or a Timer, whichever comes first. Set API response time above the limit to see the fallback.",
    },
    sample=sample, update_arg=lambda total: "FF482913", fixed=FIXED_PASSPORT,
    text={"place_timer": 'Place booking (free-cancel window)', "place_large": "Place ${amount} booking", "large_extra": str(LARGE_EXTRA),
          "place_resumable": "Place booking (passport a digit short)",
          "place_nexus": "Place booking (tickets via Nexus)",
          "approval": "manager approval", "correction": "correction"},
    knobs={"payment_failure_rate": ("Card failure rate", "Read by {fn:charge_card} on every attempt"),
           "ship_fails": ("Hotel sold out", "Non-retryable error that triggers the Saga"),
           "max_attempts": ("Max attempts", "Passed into RetryPolicy for new bookings"),
           "approval_threshold": ("Manager approval above", "New bookings above this wait for the approve Signal")},
)
