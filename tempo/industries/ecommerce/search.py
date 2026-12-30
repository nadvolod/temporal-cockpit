from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, SearchAttributeKey

with workflow.unsafe.imports_passed_through():
    from tempo.industries.demo import DemoSettings
    from tempo.industries.ecommerce.activities import (
        charge_payment,
        reserve_inventory,
        send_confirmation,
        ship_order,
    )
    from tempo.industries.ecommerce.models import Order

# Custom Search Attributes: registered on the Namespace, set by Workflows.
STATUS = SearchAttributeKey.for_keyword("OrderStatus")
TOTAL = SearchAttributeKey.for_int("OrderTotal")
SEARCH_ATTRIBUTES = [STATUS, TOTAL]

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),
}


@workflow.defn
class SearchableOrderWorkflow:
    @workflow.run
    async def run(self, order: Order, settings: DemoSettings) -> str:
        retry = RetryPolicy(maximum_attempts=settings.max_attempts)
        # Index the order by its total once, and its status at each step.
        workflow.upsert_search_attributes([
            TOTAL.value_set(order.total),
        ])
        self.set_status("reserving")
        await workflow.execute_activity(
            reserve_inventory, order, retry_policy=retry, **TIMEOUTS)

        self.set_status("charging")
        await workflow.execute_activity(
            charge_payment, order, retry_policy=retry, **TIMEOUTS)

        self.set_status("shipping")
        await workflow.execute_activity(
            ship_order, order, retry_policy=retry, **TIMEOUTS)

        self.set_status("notifying")
        await workflow.execute_activity(
            send_confirmation, order, retry_policy=retry, **TIMEOUTS)

        self.set_status("completed")
        return "completed"

    def set_status(self, status: str) -> None:
        # The Temporal Service stores and indexes the value with the run,
        # so Visibility can find it by status, even while no Worker runs.
        workflow.upsert_search_attributes([STATUS.value_set(status)])
