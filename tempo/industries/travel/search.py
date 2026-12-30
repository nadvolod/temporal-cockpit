from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, SearchAttributeKey

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.travel.activities import (
        book_hotel,
        charge_card,
        hold_flight,
        send_itinerary,
    )
    from tempo.industries.travel.models import Booking

# Custom Search Attributes: registered on the Namespace, set by Workflows.
STATUS = SearchAttributeKey.for_keyword("BookingStatus")
TOTAL = SearchAttributeKey.for_int("BookingTotal")
SEARCH_ATTRIBUTES = [STATUS, TOTAL]

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class SearchableBookingWorkflow:
    @workflow.run
    async def run(self, booking: Booking, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        # Index the booking by its total once, and its status at each step.
        workflow.upsert_search_attributes([
            TOTAL.value_set(booking.total),
        ])
        self.set_status("holding flight")
        await workflow.execute_activity(
            hold_flight, booking, retry_policy=retry, **TIMEOUTS)

        self.set_status("charging")
        await workflow.execute_activity(
            charge_card, booking, retry_policy=retry, **TIMEOUTS)

        self.set_status("booking hotel")
        await workflow.execute_activity(
            book_hotel, booking, retry_policy=retry, **TIMEOUTS)

        self.set_status("sending itinerary")
        await workflow.execute_activity(
            send_itinerary, booking, retry_policy=retry, **TIMEOUTS)

        self.set_status("completed")
        return "completed"

    def set_status(self, status: str) -> None:
        # The Temporal Service stores and indexes the value with the run,
        # so Visibility can find it by status, even while no Worker runs.
        workflow.upsert_search_attributes([STATUS.value_set(status)])
