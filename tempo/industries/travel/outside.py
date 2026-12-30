"""The travel agency team's code. It runs in its own Namespace, on its own Worker.

It calls the airline team through the same Endpoint the bookings team calls. Whether that call
is let through is up to the Endpoint's allowlist, not to this code.
"""
from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.travel.models import Booking
    from tempo.industries.travel.service import TicketingService


@workflow.defn
class AgencyTicketWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, booking: Booking, settings: DemoSettings) -> str:
        # Another team, another Namespace: the airline Endpoint is all it knows.
        self.status = "ticketing"
        airline = workflow.create_nexus_client(service=TicketingService, endpoint="tempo-airline")
        await airline.execute_operation(TicketingService.ticket, booking)
        self.status = "completed"
        return self.status
