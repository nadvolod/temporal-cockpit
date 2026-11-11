"""Creates a partner team's Namespace and the Nexus Endpoint that routes to it."""
from google.protobuf.duration_pb2 import Duration
from temporalio.api.nexus.v1 import EndpointSpec, EndpointTarget
from temporalio.api.operatorservice.v1 import CreateNexusEndpointRequest, ListNexusEndpointsRequest
from temporalio.api.workflowservice.v1 import RegisterNamespaceRequest
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from cockpit.industries import Team


async def ensure(client: Client, team: Team) -> None:
    """Safe on every start: it only creates what is missing."""
    try:
        await client.workflow_service.register_namespace(RegisterNamespaceRequest(
            namespace=team.namespace, workflow_execution_retention_period=Duration(seconds=24 * 3600)))
    except RPCError as err:
        if err.status != RPCStatusCode.ALREADY_EXISTS:
            raise
    # Look first: creating one that exists logs an ERROR on the server
    found = await client.operator_service.list_nexus_endpoints(ListNexusEndpointsRequest(name=team.endpoint))
    if found.endpoints:
        return
    try:
        await client.operator_service.create_nexus_endpoint(CreateNexusEndpointRequest(spec=EndpointSpec(
            name=team.endpoint,
            target=EndpointTarget(worker=EndpointTarget.Worker(namespace=team.namespace, task_queue=team.task_queue)))))
    except RPCError as err:
        if err.status != RPCStatusCode.ALREADY_EXISTS:  # another Cockpit got there first
            raise

