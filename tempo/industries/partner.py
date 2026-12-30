"""Creates a team's Namespace and, for a Partner team, the Nexus Endpoint that routes to it."""
from google.protobuf.duration_pb2 import Duration
from temporalio.api.operatorservice.v1 import ListNexusEndpointsRequest
from temporalio.api.workflowservice.v1 import RegisterNamespaceRequest
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from tempo.industries import Team
from tempo.industries.endpoints import on_dev_server


async def ensure(client: Client, team: Team) -> None:
    """Safe on every start: it only creates what is missing. An Outside team has no Endpoint."""
    try:
        await client.workflow_service.register_namespace(RegisterNamespaceRequest(
            namespace=team.namespace, workflow_execution_retention_period=Duration(seconds=24 * 3600)))
    except RPCError as err:
        if err.status != RPCStatusCode.ALREADY_EXISTS:
            raise
    if not team.endpoint:
        return
    # Look first: creating one that exists logs an ERROR on the server
    found = await client.operator_service.list_nexus_endpoints(ListNexusEndpointsRequest(name=team.endpoint))
    if found.endpoints:
        return
    try:
        await on_dev_server(client, team.endpoint, team.namespace, team.task_queue)
    except RPCError as err:
        if err.status != RPCStatusCode.ALREADY_EXISTS:  # another Tempo got there first
            raise
