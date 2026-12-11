import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.ecommerce.activities import ship_order, send_confirmation
    from tempo.industries.ecommerce.api import quote_shipping
    from tempo.industries.ecommerce.models import Order

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}
FLAT_RATE = "$9.90"  # what the order charges when the carrier doesn't quote in time


@workflow.defn
class TimerOrderWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.quote = ""

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, order: Order, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        limit = timedelta(seconds=settings.api_timeout)
        # Ask the carrier for a shipping quote. A real HTTP call: the Worker holds it open until the API answers.
        self.status = "quoting shipping"
        if settings.timer_mode == "timeout":
            # An Activity timeout: Temporal gives each attempt `limit`, then retries it.
            try:
                self.quote = await workflow.execute_activity(quote_shipping, order, retry_policy=retry,
                                                             start_to_close_timeout=limit)
            except ActivityError:
                self.quote = FLAT_RATE  # every attempt timed out
        elif settings.timer_mode == "deadline":
            # A Timer as a deadline: the Workflow waits up to `limit` for the quote, then stops waiting.
            quote = workflow.start_activity(quote_shipping, order, retry_policy=retry,
                                            start_to_close_timeout=timedelta(seconds=60))
            try:
                await workflow.wait_condition(quote.done, timeout=limit)
                self.quote = quote.result()
            except asyncio.TimeoutError:
                quote.cancel()
                self.quote = FLAT_RATE  # the deadline passed first
        else:
            self.quote = await workflow.execute_activity(quote_shipping, order, retry_policy=retry,
                                                         start_to_close_timeout=timedelta(seconds=60))

        # The customer may still cancel. Wait out the window on a durable Timer.
        # Temporal keeps the Timer, so the Worker holds nothing while it runs.
        self.status = "in cancellation window"
        await workflow.sleep(timedelta(seconds=settings.timer_seconds))

        self.status = "shipping"
        await workflow.execute_activity(ship_order, order, retry_policy=retry, **TIMEOUTS)

        self.status = "notifying"
        await workflow.execute_activity(send_confirmation, order, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
