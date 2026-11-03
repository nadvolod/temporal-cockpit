from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.travel.activities import charge_card, hold_flight, issue_ticket, send_itinerary
    from cockpit.industries.travel.models import Booking

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class ResumableBookingWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.passport = ""
        self.corrected = False

    @workflow.signal
    def retry_with_correction(self, passport: str) -> None:
        if not passport.strip():
            return  # not a correction: keep waiting
        self.passport = passport
        self.corrected = True

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, booking: Booking, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        self.passport = booking.passport
        self.status = "holding flight"
        await workflow.execute_activity(hold_flight, booking, retry_policy=retry, **TIMEOUTS)

        self.status = "charging"
        await workflow.execute_activity(charge_card, booking, retry_policy=retry, **TIMEOUTS)

        while True:
            self.status = "ticketing"
            try:
                await workflow.execute_activity(
                    issue_ticket, args=[booking, self.passport], retry_policy=retry, **TIMEOUTS)
                break
            except ActivityError:
                # Retries are used up. Park here, durably, until an operator sends a fix.
                self.status = "awaiting correction"
                self.corrected = False
                await workflow.wait_condition(lambda: self.corrected)

        self.status = "sending itinerary"
        await workflow.execute_activity(send_itinerary, booking, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
