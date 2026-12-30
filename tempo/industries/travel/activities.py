import asyncio
import random
import re

from temporalio import activity
from temporalio.exceptions import ApplicationError

from tempo import settings
from tempo.industries.travel.models import Booking
from tempo.industries.travel.services import cards, email, flights, hotels, seats


class CardNetworkError(Exception):
    pass


class InvalidPassport(Exception):
    pass


@activity.defn
async def hold_flight(booking: Booking) -> None:
    await flights.hold(booking.route)


@activity.defn
async def charge_card(booking: Booking) -> str:
    if random.random() < settings.payment_failure_rate:
        raise CardNetworkError("card network timeout")
    return await cards.charge(booking.id, booking.total)


@activity.defn
async def book_hotel(booking: Booking) -> str:
    if settings.ship_fails:
        raise ApplicationError("hotel sold out", non_retryable=True)
    return await hotels.book(booking)


@activity.defn
async def issue_ticket(booking: Booking, passport: str) -> str:
    if not re.fullmatch(r"[A-Z0-9]{9}", passport):
        raise InvalidPassport(f"passport number '{passport}' must be 9 letters or digits")
    return await flights.ticket(booking.id, passport)


@activity.defn
async def send_itinerary(booking: Booking) -> None:
    await email.send(booking.traveler, "Your trip is booked")


@activity.defn
async def release_flight(booking: Booking) -> None:
    await flights.release(booking.route)


@activity.defn
async def refund_card(booking: Booking) -> None:
    await cards.refund(booking.id)


UNITS = 8  # long enough to cancel, or kill the Worker, part-way


@activity.defn
async def assign_group_seats(booking: Booking, heartbeats: bool) -> int:
    """Seat the group one traveller at a time. A retry resumes from the last heartbeat's details."""
    details = activity.info().heartbeat_details
    seated = details[0] if details else 0
    try:
        while seated < UNITS:
            await seats.assign(booking, seated + 1)
            seated += 1
            if heartbeats:
                activity.heartbeat(seated)  # alive, and this far: the reply carries any cancel
        return seated
    except asyncio.CancelledError:
        await seats.release(booking, seated)  # only reached through a heartbeat
        raise


ALL = [hold_flight, charge_card, book_hotel, send_itinerary, release_flight, refund_card]
