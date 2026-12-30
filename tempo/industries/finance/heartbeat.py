from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.finance.activities import (
        debit_account,
        hold_funds,
        post_ledger_entries,
        release_hold,
        reverse_debit,
        send_receipt,
    )
    from tempo.industries.finance.models import Transfer

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class HeartbeatTransferWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, transfer: Transfer, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        compensations = []
        try:
            self.status = "holding funds"
            await workflow.execute_activity(hold_funds, transfer, retry_policy=retry, **TIMEOUTS)
            compensations.append(release_hold)

            self.status = "debiting"
            await workflow.execute_activity(debit_account, transfer, retry_policy=retry, **TIMEOUTS)
            compensations.append(reverse_debit)

            # Posting the entries takes a while. A cancel reaches post_ledger_entries only through a heartbeat.
            self.status = "posting entries"
            await workflow.execute_activity(
                post_ledger_entries, args=[transfer, settings.heartbeats], retry_policy=retry,
                start_to_close_timeout=timedelta(minutes=2),
                heartbeat_timeout=timedelta(seconds=3) if settings.heartbeats else None)

            self.status = "notifying"
            await workflow.execute_activity(send_receipt, transfer, retry_policy=retry, **TIMEOUTS)
            self.status = "completed"
            return self.status
        except ActivityError as err:
            if not is_cancelled_exception(err):
                raise
            # The customer cancelled: undo what was done, in reverse, then end as Canceled
            self.status = "cancelling"
            for undo in reversed(compensations):
                await workflow.execute_activity(undo, transfer, **TIMEOUTS)
            self.status = "cancelled"
            raise
