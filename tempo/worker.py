import asyncio
import os
from datetime import timedelta

from temporalio.client import Client
from temporalio.runtime import PrometheusConfig, Runtime, TelemetryConfig
from temporalio.worker import Worker

from tempo import settings
from tempo.registry import all_activities, all_workflows, load_industries
from tempo.worker_guard import exit_with_parent

TASK_QUEUE = "tempo"


async def main() -> None:
    guard = exit_with_parent()  # never outlive Tempo app
    # The Worker publishes its metrics (slots in use, Workflows cached) for Tempo to read
    metrics = os.environ.get("TEMPO_WORKER_METRICS", "127.0.0.1:7235")
    runtime = Runtime(telemetry=TelemetryConfig(metrics=PrometheusConfig(bind_address=metrics)))
    # The Worker talks to Temporal through Tempo proxy, which paces its polls
    client = await Client.connect(os.environ.get("TEMPO_PROXY", "127.0.0.1:7234"), runtime=runtime)
    settings_url = os.environ.get("TEMPO_SETTINGS_URL", "http://127.0.0.1:8000/api/settings")
    await settings.load(settings_url)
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
        # how many Workflows stay in memory between tasks; a sleeping one is evicted when the cache is full
        max_cached_workflows=settings.workflow_cache_size,
        # a bulk run opens 1,000 API calls at once; the default would run 100 and queue the rest
        max_concurrent_activities=1000,
    )
    follow = asyncio.create_task(settings.follow(settings_url))
    try:
        await worker.run()
    finally:
        follow.cancel()
        guard.cancel()


if __name__ == "__main__":
    asyncio.run(main())
