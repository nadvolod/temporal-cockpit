"""The clearing team's code. It runs in the clearing Namespace, on the clearing team's Worker."""
from datetime import timedelta

from temporalio import activity, nexus, workflow

with workflow.unsafe.imports_passed_through():
    import nexusrpc

    from cockpit.industries.finance.models import Transfer
    from cockpit.industries.finance.service import ClearingService
    from cockpit.industries.finance.services import clearing

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@activity.defn
async def screen_sanctions(transfer: Transfer) -> None:
    await clearing.screen(transfer)


@activity.defn
async def settle_funds(transfer: Transfer) -> str:
    return await clearing.settle(transfer)


@workflow.defn
class SettlementWorkflow:
    @workflow.run
    async def run(self, transfer: Transfer) -> str:
        await workflow.execute_activity(screen_sanctions, transfer, **TIMEOUTS)
        return await workflow.execute_activity(settle_funds, transfer, **TIMEOUTS)


@nexusrpc.handler.service_handler(service=ClearingService)
class ClearingServiceHandler:
    @nexus.workflow_run_operation
    async def settle(self, ctx: nexus.WorkflowRunOperationContext,
                     transfer: Transfer) -> nexus.WorkflowHandle[str]:
        return await ctx.start_workflow(SettlementWorkflow.run, transfer, id=f"settle-{transfer.id}")
