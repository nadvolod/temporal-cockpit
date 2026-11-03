from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from cockpit.industries.ecommerce.activities import (
        charge_payment,
        refund_payment,
        release_inventory,
        reserve_inventory,
        send_confirmation,
        ship_order,
    )
    from cockpit.industries.demo import DemoSettings
    from cockpit.industries.ecommerce.models import Order

TIMEOUTS = {
    "start_to_close_timeout": timedelta(seconds=30),
    "heartbeat_timeout": timedelta(seconds=3),  # notices a dead Worker in seconds
}
COUPONS = {"SAVE20": 20}  # code -> percent off


@workflow.defn
class OrderWorkflow:
    def __init__(self) -> None:
        self.status = "received"
        self.approved = False
        self.order: Order | None = None
        self.coupon: str | None = None

    @workflow.signal
    def approve(self) -> None:
        self.approved = True

    @workflow.query
    def get_status(self) -> str:
        return self.status

    @workflow.update
    def apply_coupon(self, code: str) -> int:
        self.coupon = code
        self.order.total -= self.order.total * COUPONS[code] // 100
        return self.order.total

    @apply_coupon.validator
    def validate_coupon(self, code: str) -> None:
        if code not in COUPONS:
            raise ValueError(f"unknown coupon {code}")
        if self.coupon:
            raise ValueError("a coupon is already applied")
        if self.status not in ("reserving", "awaiting approval"):
            raise ValueError("too late, payment is already charged")

    @workflow.run
    async def run(self, order: Order, settings: DemoSettings) -> str:
        self.order = order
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
