import shutil

import pytest
import pytest_asyncio
from temporalio.testing import WorkflowEnvironment

from cockpit.registry import INDUSTRIES, load_industry


@pytest_asyncio.fixture(scope="session")
async def env():
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal")
    ) as env:
        yield env


@pytest.fixture(params=INDUSTRIES)
def industry(request):
    """Run the test once per Industry."""
    return load_industry(request.param)


@pytest_asyncio.fixture
async def partner(env):
    """partner(team) -> a client on that team's Namespace. Its runs left running are terminated
    afterwards, because every test shares the one queue the team's Endpoint targets."""
    from temporalio.client import Client
    from cockpit.industries.partner import ensure
    made = []

    async def make(team):
        await ensure(env.client, team)
        client = Client(env.client.service_client, namespace=team.namespace)
        made.append((client, team))
        return client

    yield make
    for client, team in made:
        await _terminate(client, f'TaskQueue="{team.task_queue}" AND ExecutionStatus="Running"')
    # Nexus runs in the default Namespace would keep re-sending Nexus tasks to the shared queue.
    nexus = " OR ".join(f'WorkflowType="{load_industry(i).workflows["nexus"].__name__}"' for i in INDUSTRIES)
    await _terminate(env.client, f'({nexus}) AND ExecutionStatus="Running"')


@pytest_asyncio.fixture
async def shipping(partner):
    """A client on the Ecommerce shipping team's Namespace."""
    return await partner(load_industry("ecommerce").team)


async def _terminate(client, query: str) -> None:
    try:
        async for w in client.list_workflows(query):
            try:
                await client.get_workflow_handle(w.id).terminate("test teardown")
            except Exception:
                pass
    except Exception:
        pass
