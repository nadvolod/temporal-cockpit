"""The airline team's code. It runs in the airline Namespace, on the airline team's Worker."""
from datetime import timedelta

from temporalio import activity, nexus, workflow

with workflow.unsafe.imports_passed_through():
    import nexusrpc

    from cockpit.industries.travel.models import Booking
    from cockpit.industries.travel.service import TicketingService
    from cockpit.industries.travel.services import flights

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@activity.defn
async def confirm_seat(booking: Booking) -> str:
    return await flights.confirm_seat(booking)


@activity.defn
async def issue_eticket(booking: Booking) -> str:
    return await flights.ticket(booking.id, booking.passport)


@workflow.defn
class TicketWorkflow:
    @workflow.run
    async def run(self, booking: Booking) -> str:
        await workflow.execute_activity(confirm_seat, booking, **TIMEOUTS)
        return await workflow.execute_activity(issue_eticket, booking, **TIMEOUTS)


@nexusrpc.handler.service_handler(service=TicketingService)
class TicketingServiceHandler:
    @nexus.workflow_run_operation
    async def ticket(self, ctx: nexus.WorkflowRunOperationContext, booking: Booking) -> nexus.WorkflowHandle[str]:
        return await ctx.start_workflow(TicketWorkflow.run, booking, id=f"ticket-{booking.id}")
