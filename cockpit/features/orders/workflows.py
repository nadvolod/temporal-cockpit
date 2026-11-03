from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from cockpit.features.orders.activities import (
        charge_payment,
        refund_payment,
        release_inventory,
        reserve_inventory,
        send_confirmation,
        ship_order,
    )
    from cockpit.features.orders.models import DemoSettings, Order

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),  # notices a dead Worker in seconds
}


@workflow.defn
class OrderWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.approved = False

    @workflow.signal
    def approve(self) -> None:
        self.approved = True

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, order: Order, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        compensations = []
        try:
            self.status = "reserving"
            await workflow.execute_activity(
                reserve_inventory, order, retry_policy=retry, **TIMEOUTS)
            compensations.append(release_inventory)

            if order.total > settings.approval_threshold:
                self.status = "awaiting approval"
                await workflow.wait_condition(lambda: self.approved)

            self.status = "charging"
            await workflow.execute_activity(
                charge_payment, order, retry_policy=retry, **TIMEOUTS)
            compensations.append(refund_payment)

            self.status = "shipping"
            await workflow.execute_activity(
                ship_order, order, retry_policy=retry, **TIMEOUTS)

            self.status = "notifying"
            await workflow.execute_activity(
                send_confirmation, order, retry_policy=retry, **TIMEOUTS)
            self.status = "completed"
            return self.status
        except ActivityError:
            self.status = "compensating"
            for undo in reversed(compensations):
                await workflow.execute_activity(undo, order, **TIMEOUTS)
            self.status = "compensated"
            raise
