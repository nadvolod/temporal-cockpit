from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.ecommerce.activities import (
        charge_payment,
        pack_order,
        refund_payment,
        release_inventory,
        reserve_inventory,
        send_confirmation,
    )
    from tempo.industries.ecommerce.models import Order

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class HeartbeatOrderWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, order: Order, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        compensations = []
        try:
            self.status = "reserving"
            await workflow.execute_activity(reserve_inventory, order, retry_policy=retry, **TIMEOUTS)
            compensations.append(release_inventory)

            self.status = "charging"
            await workflow.execute_activity(charge_payment, order, retry_policy=retry, **TIMEOUTS)
            compensations.append(refund_payment)

            # Packing takes a while. A cancel reaches pack_order only through a heartbeat.
            self.status = "packing"
            await workflow.execute_activity(
                pack_order, args=[order, settings.heartbeats], retry_policy=retry,
                start_to_close_timeout=timedelta(minutes=2),
                heartbeat_timeout=timedelta(seconds=3) if settings.heartbeats else None)

            self.status = "notifying"
            await workflow.execute_activity(send_confirmation, order, retry_policy=retry, **TIMEOUTS)
            self.status = "completed"
            return self.status
        except ActivityError as err:
            if not is_cancelled_exception(err):
                raise
            # The customer cancelled: undo what was done, in reverse, then end as Canceled
            self.status = "cancelling"
            for undo in reversed(compensations):
                await workflow.execute_activity(undo, order, **TIMEOUTS)
            self.status = "cancelled"
            raise
