import asyncio
import os
import signal
import socket
import subprocess
import sys

import httpx
import pytest

from tempo.app import create_app
from tempo.hub import Hub
from tests.helpers import wait_until


class FakeController:
    def __init__(self):
        self.hub = Hub()
        self.settings = {"activity_duration": 1.1}
        self.calls = []

    async def set_settings(self, values):
        from tempo import knobs
        self.settings.update(knobs.validate(values))
        return self.settings

    async def set_mode(self, mode):
        if mode not in ("auto", "slow", "step"):
            raise ValueError(mode)
        self.calls.append(("mode", mode))

    async def next(self):
        return {"released": "activity", "reason": ""}

    async def action(self, name, order_id=None, role=None, query=None):
        if name == "nope":
            raise KeyError(name)
        return {"order_id": order_id or "order-1"}

    async def worker(self, op):
        self.calls.append(("worker", op))

    async def set_industry(self, industry):
        if industry not in ("ecommerce", "finance", "travel"):
            raise ValueError(industry)
        self.calls.append(("industry", industry))

    def publish(self):
        self.hub.publish(mode="auto")


@pytest.fixture
def controller():
    return FakeController()


@pytest.fixture
def app(tmp_path, controller):
    (tmp_path / "index.html").write_text("<title>Tempo</title>")
    return create_app(controller, {"features": []}, tmp_path)


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://localhost") as c:
        yield c


async def test_index_and_features(client):
    assert "Tempo" in (await client.get("/")).text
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


async def test_events_sends_a_snapshot_and_unsubscribes_on_disconnect(app, controller):
    # httpx's ASGITransport buffers the whole body, so drive the endpoint as raw ASGI.
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
             "http_version": "1.1", "method": "GET", "scheme": "http", "path": "/api/events",
             "raw_path": b"/api/events", "root_path": "", "query_string": b"", "headers": [],
             "client": ("127.0.0.1", 1), "server": ("t", 80)}
    first_frame, sent_request = asyncio.Event(), False
    bodies: list[bytes] = []

    async def receive():
        nonlocal sent_request
        if not sent_request:
            sent_request = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await first_frame.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body"):
            bodies.append(message["body"])
            first_frame.set()

    await asyncio.wait_for(app(scope, receive, send), 5)
    assert bodies[0].startswith(b"data: ") and b'"mode": "auto"' in bodies[0]
    assert not controller.hub._subs


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _worker_children(parent: int) -> list[int]:
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,command="],
                         capture_output=True, text=True).stdout
    return [int(pid) for pid, ppid, cmd in (line.split(None, 2) for line in out.splitlines())
            if int(ppid) == parent and "tempo.worker" in cmd]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
async def test_tempo_stops_cleanly_and_takes_the_worker_with_it(env, tmp_path, sig):
    (tmp_path / "index.html").write_text("<title>Tempo</title>")
    port = _free_port()
    code = (f"import asyncio, pathlib, tempo.__main__ as m\n"
            f"m.STATIC = pathlib.Path({str(tmp_path)!r})\n"
            f"asyncio.run(m.run({port}, {_free_port()}, "
            f"{env.client.service_client.config.target_host!r}, ui_port={_free_port()}))\n")
    err = tmp_path / "stderr.txt"
    with err.open("w") as errf:
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=errf)
        try:
            await wait_until(lambda: _worker_children(proc.pid), timeout=30)
            worker = _worker_children(proc.pid)[0]
            async with httpx.AsyncClient(timeout=10) as http:
                async with http.stream("GET", f"http://127.0.0.1:{port}/api/events") as sse:
                    lines = sse.aiter_lines()
                    assert (await anext(lines)).startswith("data: ")  # an SSE tab is open
                    proc.send_signal(sig)
                    await wait_until(lambda: proc.poll() is not None, timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
    assert proc.returncode == 0, err.read_text()
    assert "Traceback" not in err.read_text()
    assert "graceful shutdown exceeded" not in err.read_text()  # the open SSE stream ended itself
    await wait_until(lambda: not _alive(worker), timeout=5)


def test_page_needs_nothing_from_the_network():
    """The page must paint offline: no external stylesheets, and bundled fonts exist."""
    import re
    from pathlib import Path
    static = Path(__file__).parent.parent / "tempo" / "static"
    assert "https://" not in (static / "index.html").read_text()
    urls = re.findall(r"url\(([^)]+)\)", (static / "tempo.css").read_text())
    assert urls and all((static / u.strip("'\"")).is_file() for u in urls)
    # the start screen draws Ziggy and its art inline, and borrows tempo.css's fonts
    landing = (static / "landing.css").read_text()
    assert "https://" not in landing and "url(" not in landing.replace("url(#", "")


def test_the_page_loads_the_start_screen_before_the_panel():
    """landing.js defines what tempo.js's boot() calls, so it must load first and exist."""
    from pathlib import Path
    static = Path(__file__).parent.parent / "tempo" / "static"
    html = (static / "index.html").read_text()
    assert '/static/landing.css' in html
    assert html.index('/static/landing.js') < html.index('/static/tempo.js')
    assert (static / "landing.js").is_file() and (static / "landing.css").is_file()


async def test_writes_from_another_origin_are_refused(client):
    evil = {"origin": "http://evil.example"}
    assert (await client.post("/api/worker/kill", headers=evil)).status_code == 403
    assert (await client.put("/api/mode", json={"mode": "step"}, headers=evil)).status_code == 403
    assert (await client.put("/api/mode", json={"mode": "step"},
                             headers={"origin": "http://127.0.0.1:9999"})).status_code == 403
    assert (await client.put("/api/mode", json={"mode": "step"},
                             headers={"origin": "null"})).status_code == 403


async def test_a_foreign_origin_is_refused_even_on_the_same_port(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://localhost:9000") as c:
        for origin in ("http://evil.example:9000", "http://localhost:9001", "http://localhost"):
            r = await c.put("/api/mode", json={"mode": "step"}, headers={"origin": origin})
            assert r.status_code == 403, origin


@pytest.mark.parametrize("host", ["evil.example:8000", "192.168.1.20:8000", "localhost.evil.example"])
async def test_writes_to_a_non_loopback_host_are_refused(app, host):
    # a DNS-rebound page has a matching Origin, but its Host is not loopback
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url=f"http://{host}") as c:
        for headers in ({"origin": f"http://{host}"}, {}):
            r = await c.put("/api/mode", json={"mode": "step"}, headers=headers)
            assert r.status_code == 403
        assert (await c.get("/api/settings")).status_code == 200  # reads are unaffected


async def test_writes_via_loopback_addresses_are_allowed(app):
    for host in ("127.0.0.1:8000", "[::1]:8000", "[::1]"):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url=f"http://{host}") as c:
            r = await c.put("/api/mode", json={"mode": "step"}, headers={"origin": f"http://{host}"})
            assert r.status_code == 200, host


async def test_writes_are_allowed_when_origin_matches_host_on_any_port(app):
    # Docker's -p 9000:8000 puts the page on a host port the app never listens on
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://localhost:9000") as c:
        r = await c.post("/api/actions/place_order", headers={"origin": "http://localhost:9000"})
        assert r.status_code == 200


async def test_writes_from_the_page_itself_are_allowed(client):
    # the test client sends Host: localhost, as a browser on http://localhost would
    for origin in ("http://localhost", "http://localhost:80", "HTTP://LOCALHOST", None):
        headers = {"origin": origin} if origin else {}
        assert (await client.put("/api/mode", json={"mode": "step"}, headers=headers)).status_code == 200
    assert (await client.get("/api/settings", headers={"origin": "http://evil.example"})).status_code == 200


def test_main_reads_its_bind_host_from_the_environment(monkeypatch):
    import tempo.__main__ as m
    seen = {}

    async def fake_run(**kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(m, "run", fake_run)
    monkeypatch.delenv("TEMPO_HOST", raising=False)
    m.main()
    assert seen["host"] == "127.0.0.1"
    monkeypatch.setenv("TEMPO_HOST", "0.0.0.0")
    m.main()
    assert seen["host"] == "0.0.0.0"


async def test_run_binds_uvicorn_to_the_given_host(monkeypatch):
    import tempo.__main__ as m
    seen = {}

    class Proxy:
        def __init__(self, *args): pass
        async def start(self, port): pass
        async def stop(self): pass

    async def serve(self):
        seen["host"] = self.config.host

    monkeypatch.setattr(m, "Proxy", Proxy)
    monkeypatch.setattr(m._Server, "serve", serve)
    monkeypatch.setattr(m.Controller, "connect_loop", lambda self, target: asyncio.sleep(3600))
    await m.run(port=_free_port(), proxy_port=_free_port(), host="0.0.0.0")
    assert seen["host"] == "0.0.0.0"


def test_a_wildcard_bind_is_announced_as_localhost():
    from tempo.__main__ import page_url
    assert page_url("0.0.0.0", 8000) == "http://localhost:8000"
    assert page_url("127.0.0.1", 8001) == "http://127.0.0.1:8001"


class TeamController(FakeController):
    async def worker(self, op, team=None):
        if team not in (None, "shipping"):
            raise KeyError(team)
        self.calls.append(("worker", op, team))


async def test_worker_route_passes_the_team(tmp_path):
    ctl = TeamController()
    (tmp_path / "index.html").write_text("<title>Tempo</title>")
    app = create_app(ctl, {"features": []}, tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as http:
        assert (await http.post("/api/worker/kill?team=shipping")).status_code == 200
        assert (await http.post("/api/worker/kill?team=nope")).status_code == 404
        assert (await http.post("/api/worker/restart")).status_code == 200
        refused = await http.post("/api/worker/kill?team=shipping", headers={"host": "evil.example"})
        assert refused.status_code == 403
    assert ctl.calls == [("worker", "kill", "shipping"), ("worker", "restart", None)]


async def test_features_payload_carries_the_nexus_tabs_and_team():
    from pathlib import Path
    from tempo.catalog import build_catalogs, page_payload
    from tempo.registry import discover, load_industries
    app = create_app(FakeController(), page_payload(build_catalogs(discover(), load_industries())),
                     Path(__file__).parent.parent / "tempo" / "static")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as http:
        page = (await http.get("/api/features")).json()
    assert page["default"] == "ecommerce" and page["industries"][0] == {"id": "ecommerce", "label": "Ecommerce"}
    p = page["catalogs"]["ecommerce"]
    nexus = next(f for f in p["features"] if f["id"] == "nexus")
    assert nexus["actions"] == ["place_nexus_order"] and nexus["team"]["id"] == "shipping"
    assert set(nexus["files"]) <= set(p["files"]) and "ShipmentWorkflow" in p["steppers"]


async def test_industry_route_switches_and_refuses_an_unknown_one(client, controller):
    assert (await client.put("/api/industry", json={"industry": "finance"})).json() == {"industry": "finance"}
    assert (await client.put("/api/industry", json={"industry": "mining"})).status_code == 400
    assert controller.calls == [("industry", "finance")]


async def test_the_demo_api_answers_after_the_api_response_time(client, controller):
    controller.settings["api_delay"] = 0.2
    started = asyncio.get_running_loop().time()
    r = await client.get("/api/demo/carrier-quote", params={"id": "order-1", "total": 129})
    assert r.status_code == 200 and r.json()["id"] == "order-1" and r.json()["result"].startswith("$")
    assert asyncio.get_running_loop().time() - started >= 0.2
    assert (await client.get("/api/demo/nope")).status_code == 404
