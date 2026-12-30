"""The Nexus access Lesson: which Temporal Service its runs use, and the Partner team's Endpoint there.

The rest of Tempo always runs on the Dev server. Only this Lesson can switch to Temporal Cloud,
and only when tempo/cloud.py finds a config (docs/adr/0003).
"""
import asyncio
import logging
from typing import Any

from temporalio.api.operatorservice.v1 import ListNexusEndpointsRequest
from temporalio.client import Client, CloudOperationsClient

from tempo import cloud
from tempo.industries import Industry

log = logging.getLogger(__name__)
DEV, CLOUD = "dev", "cloud"
NO_ALLOWLIST = "Dev server: Endpoints have no allowlist. Any Namespace can call."
DEV_ONLY = "On Temporal Cloud this Lesson runs in Auto: Step and Slow motion work on the Dev server only."


class Refused(ValueError):
    """An action the current Temporal Service can't do; its message says why."""


class Access:
    def __init__(self, controller, config: cloud.CloudConfig | None = None, missing: list[str] | None = None):
        self.ctl = controller
        if config is None and missing is None:
            config, missing = cloud.load()
        self.config, self.missing = config, missing or []
        self.service = DEV
        self.supervisor = None           # the Cloud Workers' process (tempo/cloud_worker.py)
        self.running = False
        self.clients: dict[str, Client] = {}   # role -> a Client on that Cloud Namespace
        self.registry: cloud.Registry | None = None
        self.endpoint: dict | None = None      # the shown Industry's Endpoint card
        self.applying = ""                     # what is being applied in Cloud right now
        self.error = ""
        self._reset: set[str] = set()          # Industries whose Cloud allowlist was reset this session
        self._lock = asyncio.Lock()

    # --- what the page sees -----------------------------------------------
    def state(self) -> dict:
        return {"service": self.service,
                "cloud": {"available": self.config is not None, "missing": self.missing,
                          "running": self.running, "namespaces": self._namespaces()},
                "endpoint": self.endpoint, "applying": self.applying, "error": self.error}

    def _namespaces(self) -> dict[str, str] | None:
        return {r: self.config.namespace(r) for r in cloud.ROLES} if self.config else None

    def on_worker(self, running: bool) -> None:
        self.running = running
        self.ctl.publish()

    # --- switching --------------------------------------------------------
    async def set_service(self, service: str) -> None:
        if service not in (DEV, CLOUD):
            raise ValueError(service)
        if service == self.service:
            return
        if service == DEV:
            self.service, self.error = DEV, ""
            await self.refresh()
            return
        if self.config is None:
            raise Refused("Temporal Cloud is not configured: missing " + ", ".join(self.missing))
        if self.ctl.mode != "auto":
            await self.ctl.set_mode("auto")
        self.error = ""
        await self._apply("Connecting to Temporal Cloud…", self._connect)
        if self.error:
            return
        self.service = CLOUD
        await self.refresh()

    async def _connect(self) -> None:
        if not self.clients:
            for role in cloud.ROLES:
                self.clients[role] = await Client.connect(**self.config.connect[role])
            self.ctl.tracker.clients[self.config.namespace("partner")] = self.clients["partner"]
        if self.registry is None:
            ops = await CloudOperationsClient.connect(api_key=self.config.ops_key, version=cloud.API_VERSION)
            self.registry = cloud.Registry(ops.cloud_service)
        if self.supervisor is not None and not self.supervisor.running:
            await self.supervisor.start()

    async def _apply(self, what: str, work) -> Any:
        """Run one Cloud change, with the page told it is applying, and any failure kept as the error."""
        async with self._lock:
            self.applying = what
            self.ctl.publish()
            try:
                return await work()
            except cloud.NameTaken as err:
                self.error = (f"Endpoint name {err} is taken in this Account by an Endpoint that targets another "
                              "Namespace. Names are unique account-wide, so Tempo leaves it alone.")
            except Exception as err:
                log.exception("Temporal Cloud: %s failed", what)
                self.error = f"Temporal Cloud: {getattr(err, 'message', None) or err}"
            finally:
                self.applying = ""
                self.ctl.publish()

    # --- the Endpoint -----------------------------------------------------
    async def refresh(self) -> None:
        """Read the shown Industry's Endpoint on the current Temporal Service."""
        ind = self.ctl.ind
        if self.service == CLOUD:
            await self._apply("Reading the Endpoint…", lambda: self._cloud_endpoint(ind))
        else:
            self.endpoint = await self._dev_endpoint(ind)
        self.ctl.publish()

    async def _dev_endpoint(self, ind: Industry) -> dict | None:
        team, client = ind.team, self.ctl.client
        if client is None:
            return None
        try:
            found = await client.operator_service.list_nexus_endpoints(ListNexusEndpointsRequest(name=team.endpoint))
        except Exception:
            return None
        e = next(iter(found.endpoints), None)
        if e is None:
            return None
        return {"name": e.spec.name, "target_namespace": e.spec.target.worker.namespace,
                "task_queue": e.spec.target.worker.task_queue, "allowlist": None, "project": None}

    async def _cloud_endpoint(self, ind: Industry) -> None:
        orders = self.config.namespace("orders")
        endpoint = await self.registry.ensure(ind.team.endpoint, self.config.namespace("partner"),
                                              ind.team.task_queue, [orders])
        if ind.id not in self._reset:  # every demo starts with only the orders team allowed
            self.applying = "Resetting the allowlist…"
            self.ctl.publish()
            endpoint = await self.registry.set_callers(endpoint, [orders])
            self._reset.add(ind.id)
        self.endpoint = cloud.card(endpoint)

    async def set_callers(self, outside_allowed: bool) -> None:
        if self.service != CLOUD:
            raise Refused(NO_ALLOWLIST)
        ind = self.ctl.ind
        callers = [self.config.namespace("orders")] + ([self.config.namespace("outside")] if outside_allowed else [])
        what = f"Adding the {ind.outside.label} to the allowlist…" if outside_allowed else "Resetting the allowlist…"

        async def change():
            endpoint = await self.registry.ensure(ind.team.endpoint, self.config.namespace("partner"),
                                                  ind.team.task_queue, callers)
            self.endpoint = cloud.card(await self.registry.set_callers(endpoint, callers))
            self._reset.add(ind.id)

        self.error = ""
        await self._apply(what, change)

    # --- where runs go ----------------------------------------------------
    def target(self, team: str) -> tuple[Client, str]:
        """(client, Namespace) for a run the given team starts: "orders" or "outside"."""
        if self.service == CLOUD:
            return self.clients[team], self.config.namespace(team)
        if team == "orders":
            return self.ctl.client, self.ctl.client.namespace
        outside = self.ctl.ind.outside
        return self.ctl.team_clients[outside.id], outside.namespace
