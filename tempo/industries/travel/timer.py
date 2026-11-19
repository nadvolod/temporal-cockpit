from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.travel.activities import book_hotel, send_itinerary
    from tempo.industries.travel.api import check_hotel_rates
    from tempo.industries.travel.models import Booking

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class TimerBookingWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, booking: Booking, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        # Ask the hotel for today's rate. A real HTTP call: the Worker holds it open until the API answers.
        self.status = "checking hotel rates"
        await workflow.execute_activity(check_hotel_rates, booking, retry_policy=retry,
                                        start_to_close_timeout=timedelta(seconds=60))

        # The traveller may still cancel for free. Wait out the window on a durable Timer.
        # Temporal keeps the Timer, so the Worker holds nothing while it runs.
        self.status = "in free-cancellation window"
        await workflow.sleep(timedelta(seconds=settings.timer_seconds))

        self.status = "booking hotel"
        await workflow.execute_activity(book_hotel, booking, retry_policy=retry, **TIMEOUTS)

        self.status = "notifying"
        await workflow.execute_activity(send_itinerary, booking, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
