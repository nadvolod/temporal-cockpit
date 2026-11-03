import re
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.travel.activities import (
        book_hotel,
        charge_card,
        hold_flight,
        refund_card,
        release_flight,
        send_itinerary,
    )
    from cockpit.industries.travel.models import Booking

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),  # notices a dead Worker in seconds
}
MEMBER_DISCOUNT = 10  # percent off for a loyalty member


@workflow.defn
class BookingWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.approved = False
        self.booking: Booking | None = None
        self.loyalty: str | None = None

    @workflow.signal
    def approve(self) -> None:
        self.approved = True  # a manager signed off on the trip

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.update
    def add_loyalty_number(self, number: str) -> int:
        self.loyalty = number
        self.booking.total -= self.booking.total * MEMBER_DISCOUNT // 100
        return self.booking.total

    @add_loyalty_number.validator
    def validate_loyalty_number(self, number: str) -> None:
        if not re.fullmatch(r"FF\d{6}", number):
            raise ValueError(f"{number} is not a loyalty number like FF123456")
        if self.loyalty:
            raise ValueError("a loyalty number is already on the booking")
        if self.status not in ("holding flight", "awaiting manager approval"):
            raise ValueError("too late, the card is already charged")

    @workflow.run
    async def run(self, booking: Booking, settings: DemoSettings) -> str:
        self.booking = booking
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        compensations = []
        try:
            self.status = "holding flight"
            await workflow.execute_activity(
                hold_flight, booking, retry_policy=retry, **TIMEOUTS)
            compensations.append(release_flight)

            if booking.total > settings.approval_threshold:
                self.status = "awaiting manager approval"
                await workflow.wait_condition(lambda: self.approved)

            self.status = "charging"
            await workflow.execute_activity(
                charge_card, booking, retry_policy=retry, **TIMEOUTS)
            compensations.append(refund_card)

            self.status = "booking hotel"
            await workflow.execute_activity(
                book_hotel, booking, retry_policy=retry, **TIMEOUTS)

            self.status = "sending itinerary"
            await workflow.execute_activity(
                send_itinerary, booking, retry_policy=retry, **TIMEOUTS)
            self.status = "completed"
            return self.status
        except ActivityError:
            self.status = "compensating"
            for undo in reversed(compensations):
                await workflow.execute_activity(undo, booking, **TIMEOUTS)
            self.status = "compensated"
            raise
