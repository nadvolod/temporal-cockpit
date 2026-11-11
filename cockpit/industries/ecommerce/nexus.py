from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.ecommerce.activities import charge_payment, reserve_inventory, send_confirmation
    from cockpit.industries.ecommerce.models import Order
    from cockpit.industries.ecommerce.service import ShippingService

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class NexusOrderWorkflow:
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

        # Shipping belongs to another team, in another Namespace. Call it through its Endpoint.
        self.status = "shipping"
        shipping = workflow.create_nexus_client(service=ShippingService, endpoint="shipping")
        await shipping.execute_operation(ShippingService.ship, order)

        self.status = "notifying"
        await workflow.execute_activity(send_confirmation, order, retry_policy=retry, **TIMEOUTS)
        self.status = "completed"
        return self.status
