from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.finance.activities import credit_payee_account, debit_account, hold_funds, send_receipt
    from cockpit.industries.finance.models import Transfer

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class ResumableTransferWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.account = ""
        self.corrected = False

    @workflow.signal
    def retry_with_correction(self, account: str) -> None:
        if not account.strip():
            return  # not a correction: keep waiting
        self.account = account
        self.corrected = True

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, transfer: Transfer, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        self.account = transfer.payee_account
        self.status = "holding"
        await workflow.execute_activity(hold_funds, transfer, retry_policy=retry, **TIMEOUTS)

        self.status = "debiting"
        await workflow.execute_activity(debit_account, transfer, retry_policy=retry, **TIMEOUTS)

        while True:
            self.status = "crediting"
            try:
                await workflow.execute_activity(
                    credit_payee_account, args=[transfer, self.account], retry_policy=retry, **TIMEOUTS)
                break
            except ActivityError:
                # Retries are used up. Park here, durably, until an operator sends a fix.
                self.status = "awaiting correction"
                self.corrected = False
                await workflow.wait_condition(lambda: self.corrected)

        self.status = "notifying"
        await workflow.execute_activity(send_receipt, transfer, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
