import json
from pathlib import Path

import httpx
import pytest

from cockpit.app import create_app
from cockpit.hub import Hub


class FakeController:
    def __init__(self):
        self.hub = Hub()
        self.settings = {"activity_duration": 1.1}
        self.calls = []

    async def set_settings(self, values):
        from cockpit import knobs
        self.settings.update(knobs.validate(values))
        return self.settings

    async def set_mode(self, mode):
        if mode not in ("auto", "slow", "step"):
            raise ValueError(mode)
        self.calls.append(("mode", mode))

    async def next(self):
        return {"released": "activity", "reason": ""}

    async def action(self, name, order_id=None):
        if name == "nope":
            raise KeyError(name)
        return {"order_id": order_id or "order-1"}

    async def worker(self, op):
        self.calls.append(("worker", op))

    def publish(self):
        self.hub.publish(mode="auto")


@pytest.fixture
def client(tmp_path):
    (tmp_path / "index.html").write_text("<title>Temporal Cockpit</title>")
    app = create_app(FakeController(), {"features": []}, tmp_path)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_index_and_features(client):
    assert "Temporal Cockpit" in (await client.get("/")).text
    assert (await client.get("/api/features")).json() == {"features": []}


async def test_settings_roundtrip(client):
    r = await client.put("/api/settings", json={"activity_duration": 99})
    assert r.json()["activity_duration"] == 10.0
    assert (await client.get("/api/settings")).json()["activity_duration"] == 10.0


async def test_put_settings_rejects_unknown(client):
    assert (await client.put("/api/settings", json={"nope": 1})).status_code == 400


async def test_mode_next_actions_worker(client):
    assert (await client.put("/api/mode", json={"mode": "step"})).status_code == 200
    assert (await client.put("/api/mode", json={"mode": "warp"})).status_code == 400
    assert (await client.post("/api/next")).json()["released"] == "activity"
    assert (await client.post("/api/actions/approve", json={"order_id": "order-7"})).json()["order_id"] == "order-7"
    assert (await client.post("/api/actions/nope", json={})).status_code == 404
    assert (await client.post("/api/worker/kill")).status_code == 200
