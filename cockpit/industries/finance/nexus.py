from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.finance.activities import debit_account, hold_funds, send_receipt
    from cockpit.industries.finance.models import Transfer
    from cockpit.industries.finance.service import ClearingService

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class NexusTransferWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, transfer: Transfer, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        self.status = "holding"
        await workflow.execute_activity(hold_funds, transfer, retry_policy=retry, **TIMEOUTS)

        self.status = "debiting"
        await workflow.execute_activity(debit_account, transfer, retry_policy=retry, **TIMEOUTS)

        # Settlement belongs to the clearing team, in another Namespace. Call it through its Endpoint.
        self.status = "settling"
        clearing = workflow.create_nexus_client(service=ClearingService, endpoint="clearing")
        await clearing.execute_operation(ClearingService.settle, transfer)

        self.status = "notifying"
        await workflow.execute_activity(send_receipt, transfer, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
