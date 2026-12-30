from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.travel.activities import (
        assign_group_seats,
        charge_card,
        hold_flight,
        refund_card,
        release_flight,
        send_itinerary,
    )
    from tempo.industries.travel.models import Booking

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class HeartbeatBookingWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, booking: Booking, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        compensations = []
        try:
            self.status = "holding flight"
            await workflow.execute_activity(hold_flight, booking, retry_policy=retry, **TIMEOUTS)
            compensations.append(release_flight)

            self.status = "charging"
            await workflow.execute_activity(charge_card, booking, retry_policy=retry, **TIMEOUTS)
            compensations.append(refund_card)

            # Seating the group takes a while. A cancel reaches assign_group_seats only through a heartbeat.
            self.status = "seating group"
            await workflow.execute_activity(
                assign_group_seats, args=[booking, settings.heartbeats], retry_policy=retry,
                start_to_close_timeout=timedelta(minutes=2),
                heartbeat_timeout=timedelta(seconds=3) if settings.heartbeats else None)

            self.status = "sending itinerary"
            await workflow.execute_activity(send_itinerary, booking, retry_policy=retry, **TIMEOUTS)
            self.status = "completed"
            return self.status
        except ActivityError as err:
            if not is_cancelled_exception(err):
                raise
            # The customer cancelled: undo what was done, in reverse, then end as Canceled
            self.status = "cancelling"
            for undo in reversed(compensations):
                await workflow.execute_activity(undo, booking, **TIMEOUTS)
            self.status = "cancelled"
            raise
