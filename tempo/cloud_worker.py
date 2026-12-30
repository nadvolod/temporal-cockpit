"""Every Worker the Nexus access Lesson needs on Temporal Cloud, in one process (docs/adr/0003).

The orders Worker runs every Industry's Workflows, as tempo/worker.py does on the Dev server; each
Industry's Partner and Outside teams get a Worker in their own Cloud Namespace. They connect to
Cloud directly: Tempo's proxy, and so Step and Slow motion, stays on the Dev server.
"""
import asyncio
import os
from datetime import timedelta

from temporalio.client import Client
from temporalio.worker import Worker

from tempo import cloud, settings
from tempo.industries.partner_worker import partner_worker
from tempo.registry import all_activities, all_workflows, load_industries
from tempo.worker import TASK_QUEUE
from tempo.worker_guard import exit_with_parent


async def main() -> None:
    guard = exit_with_parent()
    config, missing = cloud.load()
    if config is None:
        raise SystemExit(f"Temporal Cloud is not configured: missing {', '.join(missing)}")
    settings_url = os.environ.get("TEMPO_SETTINGS_URL", "http://127.0.0.1:8000/api/settings")
    await settings.load(settings_url)
    clients = {role: await Client.connect(**config.connect[role]) for role in cloud.ROLES}
    industries = load_industries()
    workers = [Worker(clients["orders"], task_queue=TASK_QUEUE, workflows=all_workflows(industries),
                      activities=all_activities(industries),
                      sticky_queue_schedule_to_start_timeout=timedelta(minutes=30))]
    for i in industries:
        workers.append(partner_worker(clients["partner"], i.team))
        if i.outside:
            workers.append(partner_worker(clients["outside"], i.outside))
    follow = asyncio.create_task(settings.follow(settings_url))
    try:
        await asyncio.gather(*(w.run() for w in workers))
    finally:
        follow.cancel()
        guard.cancel()


if __name__ == "__main__":
    asyncio.run(main())
