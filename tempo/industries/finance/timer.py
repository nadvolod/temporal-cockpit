from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.finance.activities import credit_account, send_receipt
    from tempo.industries.finance.api import score_fraud_risk
    from tempo.industries.finance.models import Transfer

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class TimerTransferWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, transfer: Transfer, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        # Ask the fraud service to score the transfer. A real HTTP call: the Worker holds it open until the API answers.
        self.status = "scoring fraud risk"
        await workflow.execute_activity(score_fraud_risk, transfer, retry_policy=retry,
                                        start_to_close_timeout=timedelta(seconds=60))

        # Fraud review may still stop it. Hold the money on a durable Timer.
        # Temporal keeps the Timer, so the Worker holds nothing while it runs.
        self.status = "in fraud review"
        await workflow.sleep(timedelta(seconds=settings.timer_seconds))

        self.status = "crediting"
        await workflow.execute_activity(credit_account, transfer, retry_policy=retry, **TIMEOUTS)

        self.status = "notifying"
        await workflow.execute_activity(send_receipt, transfer, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
