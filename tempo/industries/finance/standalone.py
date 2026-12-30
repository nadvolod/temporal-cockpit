"""A Standalone Activity: one Activity a client starts, with no Workflow around it."""
from datetime import timedelta

from temporalio.client import ActivityHandle, Client
from temporalio.common import RetryPolicy

from tempo.industries.demo import DemoSettings
from tempo.industries.finance.activities import debit_account
from tempo.industries.finance.models import Transfer


async def run_standalone(client: Client, transfer: Transfer, settings: DemoSettings,
                         task_queue: str) -> ActivityHandle[str]:
    # Debit the account on request. One call needs no Workflow: the client asks Temporal to
    # run the Activity, and Temporal schedules it, retries it and records it.
    return await client.start_activity(
        debit_account, transfer,
        id=transfer.id,
        task_queue=task_queue,
        start_to_close_timeout=timedelta(seconds=30),
        retry_policy=RetryPolicy(
            maximum_attempts=settings.max_attempts),
    )
