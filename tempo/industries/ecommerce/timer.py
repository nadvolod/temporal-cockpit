from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.ecommerce.activities import (
        charge_payment,
        reserve_inventory,
        send_confirmation,
        ship_order,
    )
    from tempo.industries.ecommerce.models import Order

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class TimerOrderWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, order: Order, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        self.status = "reserving"
        await workflow.execute_activity(reserve_inventory, order, retry_policy=retry, **TIMEOUTS)

        self.status = "charging"
        await workflow.execute_activity(charge_payment, order, retry_policy=retry, **TIMEOUTS)

        # The customer may still cancel. Wait out the window on a durable Timer:
        # Temporal keeps the Timer, so no Worker has to stay up while it runs.
        self.status = "in cancellation window"
        await workflow.sleep(timedelta(seconds=settings.timer_seconds))

        self.status = "shipping"
        await workflow.execute_activity(ship_order, order, retry_policy=retry, **TIMEOUTS)

        self.status = "notifying"
        await workflow.execute_activity(send_confirmation, order, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
