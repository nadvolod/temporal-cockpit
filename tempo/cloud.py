"""Temporal Cloud, for the Nexus access Lesson only (docs/adr/0003).

Tempo reaches Cloud when three env-config profiles name the three Namespaces it may use, and an
API key can call the Cloud Ops API. Without them the Lesson runs on the Dev server, as Tempo always does.

    temporal.toml: ~/Library/Application Support/temporalio/ on macOS, ~/.config/temporalio/ on
    Linux, or wherever TEMPORAL_CONFIG_FILE points
    [profile.tempo-orders]     # the orders, transfers or bookings team
    [profile.tempo-partner]    # the Partner team: shipping, clearing or the airline
    [profile.tempo-outside]    # the Outside team: sellers, a fintech partner or a travel agency

Each profile gives address, namespace (with its Account suffix) and api_key or tls. A profile
with no api_key and no tls, and the Cloud Ops API, use TEMPORAL_CLOUD_API_KEY, else TEMPORAL_API_KEY:
so Tempo can have its own key without changing the one your other Namespaces use.
"""
import asyncio
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from temporalio.api.cloud.cloudservice.v1 import (CreateNexusEndpointRequest, GetAsyncOperationRequest,
                                                  GetNexusEndpointsRequest, UpdateNexusEndpointRequest)
from temporalio.api.cloud.operation.v1 import AsyncOperation
from temporalio.envconfig import ClientConfigProfile

from tempo.industries.endpoints import allow, on_cloud

ROLES = ("orders", "partner", "outside")
PROFILE = {role: f"tempo-{role}" for role in ROLES}
OPS_KEYS = ("TEMPORAL_CLOUD_API_KEY", "TEMPORAL_API_KEY")
# The Cloud Ops API refuses a request that doesn't name its version; this is the one temporalio 1.34 is built on
API_VERSION = "v0.17.0"
_DONE = (AsyncOperation.STATE_FULFILLED,)
_FAILED = (AsyncOperation.STATE_FAILED, AsyncOperation.STATE_CANCELLED, AsyncOperation.STATE_REJECTED)


@dataclass(frozen=True)
class CloudConfig:
    connect: dict[str, dict]    # role -> Client.connect keyword arguments
    ops_key: str

    def namespace(self, role: str) -> str:
        return self.connect[role]["namespace"]


def load(env: Mapping[str, str] | None = None, config_source=None) -> tuple[CloudConfig | None, list[str]]:
    """The Cloud config, or None and what is missing. Profiles are read without environment
    overrides, so TEMPORAL_ADDRESS and TEMPORAL_NAMESPACE (the Dev server's) never leak into them."""
    env = os.environ if env is None else env
    if config_source is None and env.get("TEMPORAL_CONFIG_FILE"):  # disable_env would skip it
        config_source = Path(env["TEMPORAL_CONFIG_FILE"])
    missing, connect = [], {}
    key = next((env[k] for k in OPS_KEYS if env.get(k)), "")
    for role in ROLES:
        try:
            profile = ClientConfigProfile.load(PROFILE[role], disable_env=True, config_source=config_source)
        except Exception:
            missing.append(f"profile {PROFILE[role]}")
            continue
        kw = dict(profile.to_client_connect_config())
        if not kw.get("target_host") or not kw.get("namespace"):
            missing.append(f"address and namespace in profile {PROFILE[role]}")
            continue
        if not kw.get("api_key") and not kw.get("tls"):
            if not key:
                missing.append(f"api_key or tls in profile {PROFILE[role]}")
                continue
            kw.update(api_key=key, tls=True)
        connect[role] = kw
    if not key:
        missing.append("TEMPORAL_CLOUD_API_KEY")
    return (CloudConfig(connect, key) if not missing else None), missing


class NameTaken(Exception):
    """The Endpoint name is used in this Account by an Endpoint that targets another Namespace."""


def card(endpoint) -> dict:
    """What the Endpoint card shows of a Cloud Endpoint."""
    spec = endpoint.spec
    target = spec.target_spec.worker_target_spec
    return {
        "name": spec.name,
        "target_namespace": target.namespace_id,
        "task_queue": target.task_queue,
        "allowlist": [p.allowed_cloud_namespace_policy_spec.namespace_id for p in spec.policy_specs
                      if p.HasField("allowed_cloud_namespace_policy_spec")],
        # Newer Cloud Ops API versions say which Project the Endpoint belongs to
        "project": getattr(endpoint, "project_id", "") or None,
    }


class Registry:
    """The Account's Nexus Registry, through the Cloud Ops API. `cloud` is a CloudService."""

    def __init__(self, cloud, poll: float = 1.0, timeout: float = 300.0):
        self.cloud, self.poll, self.timeout = cloud, poll, timeout

    async def get(self, name: str):
        found = await self.cloud.get_nexus_endpoints(GetNexusEndpointsRequest(name=name))
        return next((e for e in found.endpoints if e.spec.name == name), None)

    async def ensure(self, name: str, namespace: str, task_queue: str, callers: list[str]):
        """The Endpoint, created if missing. One with this name that targets another Namespace is
        someone else's: names are unique across the Account, so Tempo refuses rather than touch it."""
        endpoint = await self.get(name)
        if endpoint is None:
            made = await self.cloud.create_nexus_endpoint(CreateNexusEndpointRequest(
                spec=on_cloud(name, namespace, task_queue, callers)))
            await self.wait(made.async_operation)
            endpoint = await self.get(name)
        elif endpoint.spec.target_spec.worker_target_spec.namespace_id != namespace:
            raise NameTaken(name)
        return endpoint

    async def set_callers(self, endpoint, callers: list[str]):
        """Replace the Endpoint's allowlist. Returns the Endpoint once the change has applied."""
        spec = type(endpoint.spec)()
        spec.CopyFrom(endpoint.spec)
        del spec.policy_specs[:]
        spec.policy_specs.extend(allow(c) for c in callers)
        changed = await self.cloud.update_nexus_endpoint(UpdateNexusEndpointRequest(
            endpoint_id=endpoint.id, spec=spec, resource_version=endpoint.resource_version))
        await self.wait(changed.async_operation)
        return await self.get(endpoint.spec.name)

    async def wait(self, operation) -> None:
        """Cloud Ops changes are asynchronous: wait until this one has applied."""
        deadline = asyncio.get_running_loop().time() + self.timeout
        while operation.state not in _DONE:
            if operation.state in _FAILED:
                raise RuntimeError(f"Temporal Cloud could not apply the change: {operation.failure_reason or 'failed'}")
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError("Temporal Cloud is still applying the change")
            await asyncio.sleep(self.poll)
            operation = (await self.cloud.get_async_operation(
                GetAsyncOperationRequest(async_operation_id=operation.id))).async_operation
