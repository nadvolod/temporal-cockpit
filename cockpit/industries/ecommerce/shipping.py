"""The shipping team's code. It runs in the shipping Namespace, on the shipping team's Worker."""
from datetime import timedelta

from temporalio import activity, nexus, workflow

with workflow.unsafe.imports_passed_through():
    import nexusrpc

    from cockpit.industries.ecommerce.models import Order
    from cockpit.industries.ecommerce.service import ShippingService
    from cockpit.industries.ecommerce.services import shipping

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@activity.defn
async def create_label(order: Order) -> str:
    return await shipping.create_label(order)


@activity.defn
async def schedule_pickup(label: str) -> str:
    return await shipping.schedule_pickup(label)


@workflow.defn
class ShipmentWorkflow:
    @workflow.run
    async def run(self, order: Order) -> str:
        label = await workflow.execute_activity(create_label, order, **TIMEOUTS)
        return await workflow.execute_activity(schedule_pickup, label, **TIMEOUTS)


@nexusrpc.handler.service_handler(service=ShippingService)
class ShippingServiceHandler:
    @nexus.workflow_run_operation
    async def ship(self, ctx: nexus.WorkflowRunOperationContext, order: Order) -> nexus.WorkflowHandle[str]:
        return await ctx.start_workflow(ShipmentWorkflow.run, order, id=f"ship-{order.id}")
