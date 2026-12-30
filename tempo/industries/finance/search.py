from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, SearchAttributeKey

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.finance.activities import (
        credit_account,
        debit_account,
        hold_funds,
        send_receipt,
    )
    from tempo.industries.finance.models import Transfer

# Custom Search Attributes: registered on the Namespace, set by Workflows.
STATUS = SearchAttributeKey.for_keyword("TransferStatus")
TOTAL = SearchAttributeKey.for_int("TransferAmount")
SEARCH_ATTRIBUTES = [STATUS, TOTAL]

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class SearchableTransferWorkflow:
    @workflow.run
    async def run(self, transfer: Transfer, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        # Index the transfer by its total once, and its status at each step.
        workflow.upsert_search_attributes([
            TOTAL.value_set(transfer.total),
        ])
        self.set_status("holding")
        await workflow.execute_activity(
            hold_funds, transfer, retry_policy=retry, **TIMEOUTS)

        self.set_status("debiting")
        await workflow.execute_activity(
            debit_account, transfer, retry_policy=retry, **TIMEOUTS)

        self.set_status("crediting")
        await workflow.execute_activity(
            credit_account, transfer, retry_policy=retry, **TIMEOUTS)

        self.set_status("notifying")
        await workflow.execute_activity(
            send_receipt, transfer, retry_policy=retry, **TIMEOUTS)

        self.set_status("completed")
        return "completed"

    def set_status(self, status: str) -> None:
        # The Temporal Service stores and indexes the value with the run,
        # so Visibility can find it by status, even while no Worker runs.
        workflow.upsert_search_attributes([STATUS.value_set(status)])
