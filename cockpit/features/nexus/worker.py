"""The shipping team's Worker. It serves the shipping Namespace, Nexus calls included."""
import asyncio
import os
from datetime import timedelta

from temporalio.client import Client
from temporalio.worker import Worker

from cockpit import settings
from cockpit.features.nexus.setup import NAMESPACE, TASK_QUEUE
from cockpit.features.nexus.shipping import ShipmentWorkflow, ShippingServiceHandler, create_label, schedule_pickup
from cockpit.worker_guard import exit_with_parent


def shipping_worker(client: Client) -> Worker:
    return Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[ShipmentWorkflow],
        activities=[create_label, schedule_pickup],
        nexus_service_handlers=[ShippingServiceHandler()],
        disable_eager_activity_execution=True,
        sticky_queue_schedule_to_start_timeout=timedelta(minutes=30),
    )


async def main() -> None:
    guard = exit_with_parent()
    client = await Client.connect(os.environ.get("COCKPIT_PROXY", "127.0.0.1:7234"), namespace=NAMESPACE)
    follow = asyncio.create_task(settings.follow(
        os.environ.get("COCKPIT_SETTINGS_URL", "http://127.0.0.1:8000/api/settings")))
    try:
        await shipping_worker(client).run()
    finally:
        follow.cancel()
        guard.cancel()


if __name__ == "__main__":
    asyncio.run(main())
