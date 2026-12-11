import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.finance.activities import credit_account, send_receipt
    from tempo.industries.finance.api import score_fraud_risk
    from tempo.industries.finance.models import Transfer

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}
MANUAL_REVIEW = "manual review"  # what the transfer is scored when the fraud service doesn't answer in time


@workflow.defn
class TimerTransferWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.score = ""

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, transfer: Transfer, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        limit = timedelta(seconds=settings.api_timeout)
        # Ask the fraud service to score the transfer. A real HTTP call: the Worker holds it open until the API answers.
        self.status = "scoring fraud risk"
        if settings.timer_mode == "timeout":
            # An Activity timeout: Temporal gives each attempt `limit`, then retries it.
            try:
                self.score = await workflow.execute_activity(score_fraud_risk, transfer, retry_policy=retry,
                                                             start_to_close_timeout=limit)
            except ActivityError:
                self.score = MANUAL_REVIEW  # every attempt timed out
        elif settings.timer_mode == "deadline":
            # A Timer as a deadline: the Workflow waits up to `limit` for the score, then stops waiting.
            score = workflow.start_activity(score_fraud_risk, transfer, retry_policy=retry,
                                            start_to_close_timeout=timedelta(seconds=60))
            try:
                await workflow.wait_condition(score.done, timeout=limit)
                self.score = score.result()
            except asyncio.TimeoutError:
                score.cancel()
                self.score = MANUAL_REVIEW  # the deadline passed first
        else:
            self.score = await workflow.execute_activity(score_fraud_risk, transfer, retry_policy=retry,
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
