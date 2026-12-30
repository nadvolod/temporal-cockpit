"""The marketplace sellers team's code. It runs in its own Namespace, on its own Worker.

It calls the shipping team through the same Endpoint the orders team calls. Whether that call
is let through is up to the Endpoint's allowlist, not to this code.
"""
from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.ecommerce.models import Order
    from tempo.industries.ecommerce.service import ShippingService


@workflow.defn
class SellerShipmentWorkflow:
    def __init__(self) -> None:
        self.status = "received"

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.run
    async def run(self, order: Order, settings: DemoSettings) -> str:
        # Another team, another Namespace: the shipping Endpoint is all it knows.
        self.status = "shipping"
        shipping = workflow.create_nexus_client(service=ShippingService, endpoint="tempo-shipping")
        await shipping.execute_operation(ShippingService.ship, order)
        self.status = "completed"
        return self.status
