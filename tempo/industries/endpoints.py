"""How a Partner team's Nexus Endpoint is made, on each Temporal Service. Tempo runs this code.

The caller's Workflow code is the same on both: it names the Endpoint, nothing else.
What differs is who may call it.
"""
from temporalio.api.cloud.nexus.v1 import (AllowedCloudNamespacePolicySpec, EndpointPolicySpec,
                                           EndpointSpec as CloudEndpointSpec, EndpointTargetSpec,
                                           WorkerTargetSpec)
from temporalio.api.nexus.v1 import EndpointSpec, EndpointTarget
from temporalio.api.operatorservice.v1 import CreateNexusEndpointRequest


async def on_dev_server(client, name: str, namespace: str, task_queue: str) -> None:
    # temporal operator nexus endpoint create --name tempo-shipping \
    #   --target-namespace shipping --target-task-queue shipping
    # No allowlist: on the Dev server any Namespace can call any Endpoint.
    target = EndpointTarget(worker=EndpointTarget.Worker(namespace=namespace, task_queue=task_queue))
    spec = EndpointSpec(name=name, target=target)
    await client.operator_service.create_nexus_endpoint(CreateNexusEndpointRequest(spec=spec))


def on_cloud(name: str, namespace: str, task_queue: str, callers: list[str]) -> CloudEndpointSpec:
    # temporal cloud nexus endpoint create --name tempo-shipping \
    #   --target-namespace partner.acct --target-task-queue shipping \
    #   --allow-namespace orders.acct
    # The name is unique across the whole Account (hence tempo-); the allowlist says who may call.
    target = WorkerTargetSpec(namespace_id=namespace, task_queue=task_queue)
    return CloudEndpointSpec(
        name=name,
        target_spec=EndpointTargetSpec(worker_target_spec=target),
        policy_specs=[allow(caller) for caller in callers])


def allow(caller: str) -> EndpointPolicySpec:
    """One entry on the allowlist: a caller Namespace, with its Account suffix."""
    namespace = AllowedCloudNamespacePolicySpec(namespace_id=caller)
    return EndpointPolicySpec(allowed_cloud_namespace_policy_spec=namespace)
