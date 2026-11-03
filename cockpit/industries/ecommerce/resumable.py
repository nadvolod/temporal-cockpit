from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.ecommerce.activities import (
        charge_payment,
        reserve_inventory,
        send_confirmation,
        ship_to_address,
    )
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.ecommerce.models import Order

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class ResumableOrderWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.address = ""
        self.corrected = False

    @workflow.signal
    def retry_with_correction(self, address: str) -> None:
        if not address.strip():
            return  # not a correction: keep waiting
        self.address = address
        self.corrected = True

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, order: Order, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        self.address = order.address
        self.status = "reserving"
        await workflow.execute_activity(reserve_inventory, order, retry_policy=retry, **TIMEOUTS)

        self.status = "charging"
        await workflow.execute_activity(charge_payment, order, retry_policy=retry, **TIMEOUTS)

        while True:
            self.status = "shipping"
            try:
                await workflow.execute_activity(
                    ship_to_address, args=[order, self.address], retry_policy=retry, **TIMEOUTS)
                break
            except ActivityError:
                # Retries are used up. Park here, durably, until an operator sends a fix.
                self.status = "awaiting correction"
                self.corrected = False
                await workflow.wait_condition(lambda: self.corrected)

        self.status = "notifying"
        await workflow.execute_activity(send_confirmation, order, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
