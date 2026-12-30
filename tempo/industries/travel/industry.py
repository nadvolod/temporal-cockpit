"""Travel: a trip booking holds the flight, charges the card, books the hotel and sends the itinerary."""
import random

from tempo.industries import Industry, Team
from tempo.industries.demo import DemoSettings
from tempo.industries.travel import activities as a
from tempo.industries.travel.airline import TicketWorkflow, TicketingServiceHandler, confirm_seat, issue_eticket
from tempo.industries.travel.models import Booking
from tempo.industries.travel.outside import AgencyTicketWorkflow
from tempo.industries.travel.nexus import NexusBookingWorkflow
from tempo.industries.travel.resumable import ResumableBookingWorkflow
from tempo.industries.travel.api import check_hotel_rates
from tempo.industries.travel.standalone import run_standalone
from tempo.industries.travel.search import SEARCH_ATTRIBUTES, SearchableBookingWorkflow
from tempo.industries.travel.timer import TimerBookingWorkflow
from tempo.industries.travel.heartbeat import HeartbeatBookingWorkflow
from tempo.industries.travel.stepper import (HEARTBEAT_STEPPER, COMPENSATES, SEARCH_STEPPER, NEXUS_STEPPER, RESUMABLE_STEPPER, TIMER_STEPPER, STEPPER,
                                               TICKET_STEPPER, OUTSIDE_STEPPER)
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
    workflows={"main": BookingWorkflow, "heartbeat": HeartbeatBookingWorkflow, "resumable": ResumableBookingWorkflow, "nexus": NexusBookingWorkflow, "timer": TimerBookingWorkflow, "search": SearchableBookingWorkflow},
    activities=[*a.ALL, a.assign_group_seats, a.issue_ticket, check_hotel_rates],
    modules={"workflows": "tempo.industries.travel.workflows",
             "heartbeat": "tempo.industries.travel.heartbeat",
             "activities": "tempo.industries.travel.activities",
             "resumable": "tempo.industries.travel.resumable",
             "nexus": "tempo.industries.travel.nexus",
             "outside": "tempo.industries.travel.outside",
             "timer": "tempo.industries.travel.timer",
             "search": "tempo.industries.travel.search",
             "standalone": "tempo.industries.travel.standalone",
             "api": "tempo.industries.travel.api",
             "service": "tempo.industries.travel.service",
             "partner": "tempo.industries.travel.airline"},
    steppers={"main": STEPPER, "heartbeat": HEARTBEAT_STEPPER, "resumable": RESUMABLE_STEPPER, "nexus": NEXUS_STEPPER, "timer": TIMER_STEPPER, "search": SEARCH_STEPPER},
    compensates=COMPENSATES,
    names={"pack": "assign_group_seats", "api": "check_hotel_rates", "reserve": "hold_flight", "charge": "charge_card", "ship": "book_hotel",
           "notify": "send_itinerary", "fix": "issue_ticket", "update": "add_loyalty_number",
           "operation": "ticket", "service": "TicketingService", "handler": "TicketingServiceHandler"},
    team=Team(id="airline", label="airline", namespace="airline", task_queue="airline", endpoint="tempo-airline",
              workflows=[TicketWorkflow], activities=[confirm_seat, issue_eticket],
              handlers=[TicketingServiceHandler], steppers={"TicketWorkflow": TICKET_STEPPER}),
    outside=Team(id="agency", label="travel agency", namespace="agency", task_queue="agency", endpoint="",
                 workflows=[AgencyTicketWorkflow], activities=[], handlers=[],
                 steppers={"AgencyTicketWorkflow": OUTSIDE_STEPPER}),
    stories={
        "heartbeats": "Seating takes a while: {fn:assign_group_seats} seats eight travellers, one at a time. Cancel the booking mid-seating. The Workflow hears the cancel at once and refunds, but the Activity only hears it at its next {heartbeat}: Temporal answers that heartbeat with the cancel, so the Activity releases the seats and stops. Turn Heartbeats off and cancel again: the booking is still Canceled, but nothing told the Activity, so it keeps seating to the end. Kill the Worker mid-seating, then restart it: the retry reads the last heartbeat's details and carries on from there.",
        "access": "Who may call the airline team's Endpoint? Place a booking: the bookings team calls it. Then call it from the travel agency's Namespace. On the Dev server that call goes through, because nothing stops it. Switch the Temporal Service to Temporal Cloud and call again: the Endpoint has an allowlist of caller Namespaces, and the agency is not on it. Allow the agency, and the next call goes through. {op:TicketingService.ticket} is the same in both Workflows, on both Services: only the Endpoint's policy changes.",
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
        "search": "Every booking indexes itself in two custom Search Attributes: BookingTotal once, and BookingStatus at every step, with {upsert}. The Temporal Service stores them, so Visibility finds bookings by business data, across thousands of runs, without asking a Worker. Find bookings in the Actions menu: the Temporal UI lists the matches. Place 1,000 bookings, then search them.",
        "standalone": "Charge the card on file, with no Workflow. The client starts {fn:charge_card} as a Standalone Activity: Temporal puts it on the Worker's task queue, retries it with its RetryPolicy and records the result, but there is no Workflow and no Event History. Turn the card failure rate up to watch the retries, then list it with temporal activity list.",
        "timers": "The booking first asks the hotel for today's rate, a real HTTP call the Worker holds open until {fn:check_hotel_rates} gets an answer. Then the traveller may still cancel for free, so it waits out the window on {sleep}: a durable Timer that Temporal keeps, not the Worker. Place 1,000 bookings and compare the Worker's CPU and RAM while 1,000 API calls are open with the same numbers while 1,000 Timers run. Kill the Worker during the Timers: they still fire, and the hotel is booked once it restarts.",
    },
    sample=sample, update_arg=lambda total: "FF482913", fixed=FIXED_PASSPORT,
    search_attributes=SEARCH_ATTRIBUTES,
    standalone=run_standalone,
    finds=['BookingTotal > 400', 'BookingStatus = "booking hotel"', 'BookingStatus = "completed" AND BookingTotal < 450'],
    text={"place_heartbeat": 'Place booking (group seating)', "cancel": 'Cancel booking', "call_outside": "Ticket an agency booking", "allow_outside": "Allow the travel agency", "place_standalone": "Charge card on file", "place_timer": 'Place booking (free-cancel window)', "place_large": "Place ${amount} booking", "large_extra": str(LARGE_EXTRA),
          "place_resumable": "Place booking (passport a digit short)",
          "place_nexus": "Place booking (tickets via Nexus)",
          "approval": "manager approval", "correction": "correction"},
    knobs={"payment_failure_rate": ("Card failure rate", "Read by {fn:charge_card} on every attempt"),
           "ship_fails": ("Hotel sold out", "Non-retryable error that triggers the Saga"),
           "max_attempts": ("Max attempts", "Passed into RetryPolicy for new bookings"),
           "approval_threshold": ("Manager approval above", "New bookings above this wait for the approve Signal")},
)
