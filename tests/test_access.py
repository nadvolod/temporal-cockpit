"""The Nexus access Lesson: the Outside team, the Temporal Service switch, and the Cloud Registry."""
import itertools
import uuid

import pytest
from temporalio.api.cloud.cloudservice.v1 import (CreateNexusEndpointResponse, GetAsyncOperationResponse,
                                                  GetNexusEndpointsResponse, UpdateNexusEndpointResponse)
from temporalio.api.cloud.nexus.v1 import Endpoint
from temporalio.api.cloud.operation.v1 import AsyncOperation

from tempo import cloud, knobs, settings
from tempo.access import CLOUD, DEV_ONLY, NO_ALLOWLIST, Access, Refused
from tempo.catalog import build_catalog
from tempo.control import Controller
from tempo.gate import Gate
from tempo.hub import Hub
from tempo.industries.demo import DemoSettings
from tempo.industries.endpoints import on_cloud
from tempo.industries.partner import ensure
from tempo.industries.partner_worker import partner_worker
from tempo.registry import discover, load_industry
from tempo.steps import builders_for, dispatcher
from tempo.tracker import Tracker
from tests.helpers import wait_until

ECOMMERCE = load_industry("ecommerce")


@pytest.fixture(autouse=True)
def fast_settings():
    settings.update({"activity_duration": 0.0, "payment_failure_rate": 0.0, "ship_fails": False})
    yield
    settings.update(knobs.defaults("runtime"))


# --- the Outside team, on the Dev server ---------------------------------------

async def test_the_outside_team_calls_the_partner_endpoint_and_the_dev_server_lets_it(env, industry, partner):
    """No allowlist on the Dev server: a Namespace nobody listed still gets through."""
    team, outside = industry.team, industry.outside
    partner_client = await partner(team)
    outside_client = await partner(outside)
    run = industry.sample("small", f"{outside.id}-{uuid.uuid4().hex[:6]}", DemoSettings())
    async with partner_worker(partner_client, team), partner_worker(outside_client, outside):
        handle = await outside_client.start_workflow(outside.workflows[0].run, args=[run, DemoSettings()],
                                                     id=run.id, task_queue=outside.task_queue)
        assert await handle.result() == "completed"


async def test_an_outside_team_gets_a_namespace_and_no_endpoint(env, monkeypatch):
    calls = []

    async def create(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(env.client.operator_service, "create_nexus_endpoint", create)
    await ensure(env.client, ECOMMERCE.outside)
    assert calls == []


@pytest.fixture
async def ctl(env):
    cat = build_catalog(discover(), ECOMMERCE)
    tracker = Tracker(dispatcher(builders_for(ECOMMERCE, cat.maps)), lambda: None, cat.steppers)
    c = Controller(Gate(), tracker, Hub(), task_queue=uuid.uuid4().hex, industries=[ECOMMERCE])
    c.access = Access(c, None, ["profile tempo-orders"])  # never the developer's own Cloud config
    c.client = env.client
    c._seq = itertools.count(uuid.uuid4().int % 10**9)
    yield c


async def test_calling_from_outside_starts_a_run_in_the_outside_namespace(ctl, env, partner):
    await partner(ECOMMERCE.team)
    await partner(ECOMMERCE.outside)
    for team in (ECOMMERCE.team, ECOMMERCE.outside):
        await ctl._setup_team(team)
    placed = await ctl.action("call_from_outside")
    view = ctl.tracker.orders[placed["order_id"]]
    assert view.id.startswith("sellers-") and view.namespace == "sellers" and view.service == "dev"
    assert view.workflow == "SellerShipmentWorkflow" and list(view.steps) == ["ship"]
    async with partner_worker(ctl.team_clients["shipping"], ECOMMERCE.team), \
            partner_worker(ctl.team_clients["sellers"], ECOMMERCE.outside):
        await wait_until(lambda: view.status == "completed", timeout=30)
    assert view.steps["ship"].status == "done"
    assert view.remote and view.remote.namespace == "shipping"


async def test_the_dev_server_has_no_allowlist_to_change(ctl):
    for name in ("allow_outside", "reset_allowlist"):
        assert await ctl.action(name) == {"error": NO_ALLOWLIST}


async def test_the_dev_server_endpoint_card_has_no_allowlist_and_no_project(ctl, env):
    await ensure(env.client, ECOMMERCE.team)
    await ctl.access.refresh()
    assert ctl.access.endpoint == {"name": "tempo-shipping", "target_namespace": "shipping", "task_queue": "shipping",
                                   "allowlist": None, "project": None}
    assert ctl.hub.state["access"]["endpoint"]["allowlist"] is None


async def test_cloud_is_refused_when_it_is_not_configured(ctl):
    with pytest.raises(Refused, match="missing profile tempo-orders"):
        await ctl.access.set_service(CLOUD)
    assert ctl.access.service == "dev"


async def test_on_cloud_step_slow_and_bulk_runs_are_refused(ctl):
    ctl.access.service = CLOUD
    with pytest.raises(Refused, match="Dev server only"):
        await ctl.set_mode("step")
    assert ctl._place_bulk("main")["error"].startswith("A bulk run would cost Actions")
    assert "switch the Temporal Service back" in (await ctl.action("place_order"))["error"]
    assert DEV_ONLY.startswith("On Temporal Cloud")


def test_the_access_lesson_shows_the_outside_team_and_the_endpoint_code():
    cat = build_catalog(discover(), ECOMMERCE)
    access = next(f for f in cat.payload["features"] if f["id"] == "access")
    assert access["outside"] == {"id": "sellers", "label": "marketplace sellers", "namespace": "sellers"}
    assert access["team"]["endpoint"] == "tempo-shipping"
    assert access["files"] == ["nexus", "outside", "endpoint"]
    assert access["highlight"]["endpoint"] and access["highlight"]["outside"]
    assert cat.payload["steppers"]["SellerShipmentWorkflow"] == [{"key": "ship", "label": "Ship"}]


# --- the Cloud config -----------------------------------------------------------

PROFILES = b"""
[profile.tempo-orders]
address = "us-east-1.aws.api.temporal.io:7233"
namespace = "orders.acct"
api_key = "orders-key"
[profile.tempo-partner]
address = "us-east-1.aws.api.temporal.io:7233"
namespace = "partner.acct"
[profile.tempo-outside]
address = "us-east-1.aws.api.temporal.io:7233"
namespace = "outside.acct"
api_key = "outside-key"
"""


def test_cloud_needs_three_profiles_and_an_ops_key():
    config, missing = cloud.load(env={}, config_source=b"")
    assert config is None
    assert missing == ["profile tempo-orders", "profile tempo-partner", "profile tempo-outside",
                       "TEMPORAL_CLOUD_API_KEY"]


def test_a_profile_without_a_key_uses_temporal_api_key_and_env_never_overrides_profiles(monkeypatch):
    monkeypatch.setenv("TEMPORAL_NAMESPACE", "default")  # the Dev server's, never the profiles'
    config, missing = cloud.load(env={"TEMPORAL_API_KEY": "shared-key"}, config_source=PROFILES)
    assert missing == []
    assert {r: config.namespace(r) for r in cloud.ROLES} == {
        "orders": "orders.acct", "partner": "partner.acct", "outside": "outside.acct"}
    assert config.connect["partner"]["api_key"] == "shared-key" and config.connect["orders"]["api_key"] == "orders-key"
    assert config.ops_key == "shared-key"


def test_tempos_own_cloud_key_comes_first_for_ops_and_keyless_profiles():
    config, _ = cloud.load(env={"TEMPORAL_CLOUD_API_KEY": "tempo", "TEMPORAL_API_KEY": "x"}, config_source=PROFILES)
    assert config.ops_key == "tempo"
    assert config.connect["partner"]["api_key"] == "tempo" and config.connect["orders"]["api_key"] == "orders-key"


# --- the Cloud Registry, against a fake Cloud Ops API ---------------------------

def _done(op_id="op-1"):
    return AsyncOperation(id=op_id, state=AsyncOperation.STATE_FULFILLED)


class FakeCloud:
    """The few Cloud Ops calls the Registry makes, over one in-memory Account."""

    def __init__(self, endpoints=(), states=(AsyncOperation.STATE_IN_PROGRESS, AsyncOperation.STATE_FULFILLED)):
        self.endpoints = {e.spec.name: e for e in endpoints}
        self.states = list(states)
        self.updates, self.creates, self.polls = [], [], 0

    async def get_nexus_endpoints(self, req):
        return GetNexusEndpointsResponse(endpoints=[e for n, e in self.endpoints.items() if n == req.name])

    async def create_nexus_endpoint(self, req):
        self.creates.append(req.spec)
        self.endpoints[req.spec.name] = Endpoint(id="ep-1", resource_version="v1", spec=req.spec)
        return CreateNexusEndpointResponse(endpoint_id="ep-1",
                                           async_operation=AsyncOperation(id="op-1", state=AsyncOperation.STATE_PENDING))

    async def update_nexus_endpoint(self, req):
        self.updates.append(req)
        e = self.endpoints[req.spec.name]
        self.endpoints[req.spec.name] = Endpoint(id=e.id, resource_version="v2", spec=req.spec)
        return UpdateNexusEndpointResponse(async_operation=AsyncOperation(id="op-2", state=AsyncOperation.STATE_PENDING))

    async def get_async_operation(self, req):
        self.polls += 1
        state = self.states.pop(0) if self.states else AsyncOperation.STATE_FULFILLED
        return GetAsyncOperationResponse(async_operation=AsyncOperation(id=req.async_operation_id, state=state,
                                                                       failure_reason="no permission"))


async def test_the_registry_creates_a_missing_endpoint_and_waits_for_it():
    fake = FakeCloud()
    endpoint = await cloud.Registry(fake, poll=0).ensure("shipping", "partner.acct", "shipping", ["orders.acct"])
    assert fake.polls == 2  # pending, in progress, then fulfilled
    assert cloud.card(endpoint) == {"name": "shipping", "target_namespace": "partner.acct", "task_queue": "shipping",
                                    "allowlist": ["orders.acct"], "project": None}


async def test_a_name_taken_by_another_teams_endpoint_is_left_alone():
    theirs = Endpoint(id="x", spec=on_cloud("shipping", "someone-else.acct", "q", []))
    fake = FakeCloud([theirs])
    with pytest.raises(cloud.NameTaken):
        await cloud.Registry(fake, poll=0).ensure("shipping", "partner.acct", "shipping", ["orders.acct"])
    assert fake.creates == [] and fake.updates == []


async def test_setting_the_callers_replaces_the_allowlist_at_the_current_version():
    mine = Endpoint(id="ep-1", resource_version="v1", spec=on_cloud("shipping", "partner.acct", "shipping", ["orders.acct"]))
    fake = FakeCloud([mine], states=[AsyncOperation.STATE_FULFILLED])
    endpoint = await cloud.Registry(fake, poll=0).set_callers(mine, ["orders.acct", "outside.acct"])
    assert fake.updates[0].resource_version == "v1" and fake.updates[0].endpoint_id == "ep-1"
    assert cloud.card(endpoint)["allowlist"] == ["orders.acct", "outside.acct"]


async def test_a_failed_cloud_change_says_why():
    mine = Endpoint(id="ep-1", resource_version="v1", spec=on_cloud("shipping", "partner.acct", "shipping", []))
    fake = FakeCloud([mine], states=[AsyncOperation.STATE_FAILED])
    with pytest.raises(RuntimeError, match="no permission"):
        await cloud.Registry(fake, poll=0).set_callers(mine, ["orders.acct"])


async def test_switching_to_cloud_resets_the_allowlist_once_and_allowing_adds_the_outside_team(ctl, monkeypatch):
    config, _ = cloud.load(env={"TEMPORAL_API_KEY": "k"}, config_source=PROFILES)
    ctl.access = access = Access(ctl, config, [])
    loose = Endpoint(id="ep-1", resource_version="v1",
                     spec=on_cloud("tempo-shipping", "partner.acct", "shipping", ["orders.acct", "outside.acct"]))
    fake = FakeCloud([loose], states=[])

    async def connect():  # no real Cloud: the fake Account stands in for the Cloud Ops API
        access.registry = cloud.Registry(fake, poll=0)

    monkeypatch.setattr(access, "_connect", connect)
    await access.set_service(CLOUD)
    assert access.service == CLOUD and access.error == ""
    assert access.endpoint["allowlist"] == ["orders.acct"]  # every demo starts with only the orders team
    assert await ctl.action("allow_outside") == {"endpoint": access.endpoint}
    assert access.endpoint["allowlist"] == ["orders.acct", "outside.acct"]
    await access.set_service("dev")
    await access.set_service(CLOUD)
    assert access.endpoint["allowlist"] == ["orders.acct", "outside.acct"]  # reset once a session, not every switch
    assert ctl.hub.state["access"]["service"] == CLOUD and not ctl.hub.state["access"]["applying"]
