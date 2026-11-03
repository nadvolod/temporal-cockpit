from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.finance.activities import (
        credit_account,
        debit_account,
        hold_funds,
        release_hold,
        reverse_debit,
        send_receipt,
    )
    from cockpit.industries.finance.models import Transfer

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),  # notices a dead Worker in seconds
}


@workflow.defn
class TransferWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.approved = False
        self.transfer: Transfer | None = None

    @workflow.signal
    def approve(self) -> None:
        self.approved = True  # compliance has reviewed the transfer

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.update
    def change_amount(self, amount: int) -> int:
        self.transfer.total = amount
        return self.transfer.total

    @change_amount.validator
    def validate_amount(self, amount: int) -> None:
        if amount <= 0:
            raise ValueError("the amount must be positive")
        if amount > self.transfer.total:
            raise ValueError("can't raise the amount above the funds on hold")
        if self.status not in ("holding", "awaiting compliance review"):
            raise ValueError("too late, the debit already went through")

    @workflow.run
    async def run(self, transfer: Transfer, settings: DemoSettings) -> str:
        self.transfer = transfer
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        compensations = []
        try:
            self.status = "holding"
            await workflow.execute_activity(
                hold_funds, transfer, retry_policy=retry, **TIMEOUTS)
            compensations.append(release_hold)

            if transfer.total > settings.approval_threshold:
                self.status = "awaiting compliance review"
                await workflow.wait_condition(lambda: self.approved)

            self.status = "debiting"
            await workflow.execute_activity(
                debit_account, transfer, retry_policy=retry, **TIMEOUTS)
            compensations.append(reverse_debit)

            self.status = "crediting"
            await workflow.execute_activity(
                credit_account, transfer, retry_policy=retry, **TIMEOUTS)

            self.status = "notifying"
            await workflow.execute_activity(
                send_receipt, transfer, retry_policy=retry, **TIMEOUTS)
            self.status = "completed"
            return self.status
        except ActivityError:
            self.status = "compensating"
            for undo in reversed(compensations):
                await workflow.execute_activity(undo, transfer, **TIMEOUTS)
            self.status = "compensated"
            raise
