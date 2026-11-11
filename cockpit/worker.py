import asyncio
import os
from datetime import timedelta

from temporalio.client import Client
from temporalio.worker import Worker

from cockpit import settings
from cockpit.registry import all_activities, all_workflows, load_industries
from cockpit.worker_guard import exit_with_parent

TASK_QUEUE = "cockpit"


async def main() -> None:
    guard = exit_with_parent()  # never outlive the Cockpit app
    # The Worker talks to Temporal through the Cockpit proxy, which paces its polls
    client = await Client.connect(os.environ.get("COCKPIT_PROXY", "127.0.0.1:7234"))
    industries = load_industries()  # one Worker runs every Industry, so switching needs no restart
    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=all_workflows(industries),
        activities=all_activities(industries),
        # every Activity must arrive by polling, so Step mode can pace it
        disable_eager_activity_execution=True,
        # Step mode may hold a Workflow task for minutes
        sticky_queue_schedule_to_start_timeout=timedelta(minutes=30),
    )
    follow = asyncio.create_task(settings.follow(
        os.environ.get("COCKPIT_SETTINGS_URL", "http://127.0.0.1:8000/api/settings")))
    try:
        await worker.run()
    finally:
        follow.cancel()
        guard.cancel()


if __name__ == "__main__":
    asyncio.run(main())
