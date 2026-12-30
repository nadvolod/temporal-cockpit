"""A team's Worker. It serves the team's own Namespace, Nexus calls included.

TEMPO_INDUSTRY names the Industry; TEMPO_TEAM says which of its teams: "partner" (the default)
or "outside".
"""
import asyncio
import os
from datetime import timedelta

from temporalio.client import Client
from temporalio.worker import Worker

from tempo import settings
from tempo.industries import Team
from tempo.registry import load_industry
from tempo.worker_guard import exit_with_parent


def partner_worker(client: Client, team: Team) -> Worker:
    return Worker(
        client,
        task_queue=team.task_queue,
        workflows=team.workflows,
        activities=team.activities,
        nexus_service_handlers=[h() for h in team.handlers],
        disable_eager_activity_execution=True,
        sticky_queue_schedule_to_start_timeout=timedelta(minutes=30),
    )


async def main() -> None:
    guard = exit_with_parent()
    industry = load_industry(os.environ.get("TEMPO_INDUSTRY", "ecommerce"))
    team = industry.outside if os.environ.get("TEMPO_TEAM") == "outside" else industry.team
    client = await Client.connect(os.environ.get("TEMPO_PROXY", "127.0.0.1:7234"), namespace=team.namespace)
    follow = asyncio.create_task(settings.follow(
        os.environ.get("TEMPO_SETTINGS_URL", "http://127.0.0.1:8000/api/settings")))
    try:
        await partner_worker(client, team).run()
    finally:
        follow.cancel()
        guard.cancel()


if __name__ == "__main__":
    asyncio.run(main())
