from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.travel.activities import charge_card, hold_flight, send_itinerary
    from cockpit.industries.travel.models import Booking
    from cockpit.industries.travel.service import TicketingService

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class NexusBookingWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, booking: Booking, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        self.status = "holding flight"
        await workflow.execute_activity(hold_flight, booking, retry_policy=retry, **TIMEOUTS)

        self.status = "charging"
        await workflow.execute_activity(charge_card, booking, retry_policy=retry, **TIMEOUTS)

        # Ticketing belongs to the airline team, in another Namespace. Call it through its Endpoint.
        self.status = "ticketing"
        airline = workflow.create_nexus_client(service=TicketingService, endpoint="airline")
        await airline.execute_operation(TicketingService.ticket, booking)

        self.status = "sending itinerary"
        await workflow.execute_activity(send_itinerary, booking, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
