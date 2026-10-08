import shutil

import pytest_asyncio
from temporalio.testing import WorkflowEnvironment


@pytest_asyncio.fixture(scope="session")
async def env():
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal")
    ) as env:
        yield env


@pytest_asyncio.fixture
async def shipping(env):
    """A client on the shipping Namespace. Shipments left running are terminated afterwards,
    because every test shares the one queue the Endpoint targets."""
    from temporalio.client import Client
    from cockpit.features.nexus.setup import NAMESPACE, TASK_QUEUE, ensure
    await ensure(env.client)
    client = Client(env.client.service_client, namespace=NAMESPACE)
    yield client
    async for w in client.list_workflows(f'TaskQueue="{TASK_QUEUE}" AND ExecutionStatus="Running"'):
        try:
            await client.get_workflow_handle(w.id).terminate("test teardown")
        except Exception:
            pass
