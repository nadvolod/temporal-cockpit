"""`uv run cockpit`: the app, the proxy and the Worker, on one laptop."""
import asyncio
import os
from pathlib import Path

import uvicorn

from cockpit.app import create_app
from cockpit.catalog import build_catalog
from cockpit.control import Controller
from cockpit.gate import Gate
from cockpit.hub import Hub
from cockpit.proxy import Proxy
from cockpit.registry import discover
from cockpit.steps import StepBuilder
from cockpit.supervisor import Supervisor
from cockpit.tracker import Tracker
from cockpit.worker import TASK_QUEUE

STATIC = Path(__file__).parent / "static"


async def run(port: int = 8000, proxy_port: int = 7234, temporal: str = "127.0.0.1:7233") -> None:
    catalog = build_catalog(discover())
    builder = StepBuilder(catalog.maps["workflows.py"], catalog.maps["activities.py"])
    hub, gate = Hub(), Gate()
    controller: Controller
    tracker = Tracker(builder, lambda: controller.publish())
    controller = Controller(gate, tracker, hub, task_queue=TASK_QUEUE)

    proxy = Proxy(temporal, TASK_QUEUE, gate, controller.on_traffic)
    await proxy.start(proxy_port)
    controller.proxy = proxy
    controller.supervisor = Supervisor(
        {"COCKPIT_PROXY": f"127.0.0.1:{proxy_port}",
         "COCKPIT_SETTINGS_URL": f"http://127.0.0.1:{port}/api/settings"},
        controller.on_worker)

    app = create_app(controller, catalog.payload, STATIC)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    connect = asyncio.create_task(controller.connect_loop(temporal))
    print(f"Temporal Cockpit: http://127.0.0.1:{port}  (Temporal at {temporal})")
    try:
        await server.serve()
    finally:
        connect.cancel()
        await controller.supervisor.kill()
        await proxy.stop()


def main() -> None:
    asyncio.run(run(
        port=int(os.environ.get("COCKPIT_PORT", 8000)),
        proxy_port=int(os.environ.get("COCKPIT_PROXY_PORT", 7234)),
        temporal=os.environ.get("TEMPORAL_ADDRESS", "127.0.0.1:7233"),
    ))
