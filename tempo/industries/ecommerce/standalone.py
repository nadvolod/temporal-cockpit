"""A Standalone Activity: one Activity a client starts, with no Workflow around it."""
from datetime import timedelta

from temporalio.client import ActivityHandle, Client
from temporalio.common import RetryPolicy

from tempo.industries.demo import DemoSettings
from tempo.industries.ecommerce.activities import charge_payment
from tempo.industries.ecommerce.models import Order


async def run_standalone(client: Client, order: Order, settings: DemoSettings,
                         task_queue: str) -> ActivityHandle[str]:
    # Charge a saved card. One call needs no Workflow: the client asks Temporal to
    # run the Activity, and Temporal schedules it, retries it and records it.
    return await client.start_activity(
        charge_payment, order,
        id=order.id,
        task_queue=task_queue,
        start_to_close_timeout=timedelta(seconds=30),
        retry_policy=RetryPolicy(
            maximum_attempts=settings.max_attempts),
    )
