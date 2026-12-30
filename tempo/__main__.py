"""`uv run tempo`: the app, the proxy and the Worker, on one laptop."""
import asyncio
import contextlib
import os
import signal
from pathlib import Path

import uvicorn

from tempo.app import create_app
from tempo.catalog import build_catalogs, page_payload
from tempo.control import Controller
from tempo.gate import Gate, lanes_with
from tempo.hub import Hub
from tempo.proxy import Proxy
from tempo.registry import all_teams, discover, load_industries
from tempo.sdks import PYTHON, available
from tempo.steps import SdkSteps, builders_for, dispatcher
from tempo.supervisor import Supervisor
from tempo.tracker import Tracker
from tempo.ui_proxy import create_ui_proxy
from tempo.worker import TASK_QUEUE

STATIC = Path(__file__).parent / "static"
SIGNALS = (signal.SIGINT, signal.SIGTERM)


class _Server(uvicorn.Server):
    """A uvicorn server that leaves signal handling to run().

    Stock uvicorn re-raises a captured SIGINT or SIGTERM when serve() returns,
    which cancels run()'s cleanup and orphans the Worker child.
    """

    @contextlib.contextmanager
    def capture_signals(self):
        yield

    def stop(self) -> None:
        if self.should_exit:
            self.force_exit = True  # a second signal skips the graceful wait
        self.should_exit = True


async def run(port: int = 8000, proxy_port: int = 7234, temporal: str = "127.0.0.1:7233",
              host: str = "127.0.0.1", metrics_port: int = 7235, ui_port: int = 8234,
              temporal_ui: str = "http://127.0.0.1:8233") -> None:
    features, industries = discover(), load_industries()
    sdks = available(industries)
    catalogs = build_catalogs(features, industries, sdks)
    teams = all_teams(industries)

    def builders(sdk):  # each run's steps come from its own Workflow's builder
        return dispatcher({name: b for i in industries for name, b in builders_for(
            i, catalogs[i.id].sdk_maps[sdk.id], sdk, catalogs[i.id].maps).items()})

    builder = SdkSteps(builders(PYTHON), {s.id: builders(s) for s in sdks if s is not PYTHON})
    steppers = {name: rows for c in catalogs.values() for name, rows in c.steppers.items()}
    hub, gate = Hub(), Gate(lanes=lanes_with([t.id for t in teams]))
    controller: Controller
    tracker = Tracker(builder, lambda: controller.publish_soon(), steppers)
    controller = Controller(gate, tracker, hub, task_queue=TASK_QUEUE, industries=industries)

    queues = {("default", TASK_QUEUE): "", **{(t.namespace, t.task_queue): f"{t.id}:" for t in teams}}
    proxy = Proxy(temporal, queues, gate, controller.on_traffic)
    await proxy.start(proxy_port)
    controller.proxy = proxy
    worker_env = {"TEMPO_PROXY": f"127.0.0.1:{proxy_port}",
                  "TEMPO_SETTINGS_URL": f"http://127.0.0.1:{port}/api/settings",
                  "TEMPO_API_URL": f"http://127.0.0.1:{port}/api/demo",
                  "TEMPO_WORKER_METRICS": f"127.0.0.1:{metrics_port}"}
    controller.supervisor = Supervisor(worker_env, controller.on_worker)
    controller.metrics_url = f"http://127.0.0.1:{metrics_port}/metrics"
    controller.team_supervisors = {
        t.id: Supervisor({**worker_env, "TEMPO_INDUSTRY": i.id, "TEMPO_TEAM": role},
                         lambda running, tid=t.id: controller.on_team_worker(tid, running),
                         module=t.worker_module)
        for i in industries for role, t in (("partner", i.team), ("outside", i.outside)) if t is not None}
    # Temporal Cloud's Workers, for the Nexus access Lesson; started the first time it switches to Cloud
    controller.access.supervisor = Supervisor(worker_env, controller.access.on_worker, module="tempo.cloud_worker")

    app = create_app(controller, page_payload(catalogs), STATIC)
    server = _Server(uvicorn.Config(app, host=host, port=port, log_level="warning",
                                    timeout_graceful_shutdown=1))
    # The Temporal UI on a port of its own, so the page can show it beside the runs (tempo/ui_proxy.py)
    ui_server = _Server(uvicorn.Config(create_ui_proxy(temporal_ui), host=host, port=ui_port, log_level="warning",
                                       timeout_graceful_shutdown=1))
    controller.ui_embed_port = ui_port
    loop = asyncio.get_running_loop()

    def on_signal() -> None:
        app.state.close_streams()
        server.stop()
        ui_server.stop()

    for sig in SIGNALS:  # held through cleanup, so a signal never interrupts it
        loop.add_signal_handler(sig, on_signal)
    connect = asyncio.create_task(controller.connect_loop(temporal))
    usage = asyncio.create_task(controller.usage_loop())
    ui = asyncio.create_task(_serve_ui(ui_server, controller))
    print(f"Tempo: {page_url(host, port)}  (Temporal at {temporal})", flush=True)
    try:
        await server.serve()
    finally:
        connect.cancel()
        usage.cancel()
        ui_server.stop()
        with contextlib.suppress(asyncio.CancelledError):
            await ui
        with contextlib.suppress(asyncio.CancelledError):
            await connect
        with contextlib.suppress(asyncio.CancelledError):
            await usage
        await controller.supervisor.kill()
        for sup in controller.team_supervisors.values():
            await sup.kill()
        await controller.access.supervisor.kill()
        await proxy.stop()
        for sig in SIGNALS:
            loop.remove_signal_handler(sig)


async def _serve_ui(server: uvicorn.Server, controller: Controller) -> None:
    """Serve the Temporal UI pass-through; without it the page links to the Temporal UI instead of showing it."""
    try:
        await server.serve()
    except (SystemExit, OSError):  # uvicorn exits when the port is taken
        print(f"Tempo: port {server.config.port} is taken, so the page links to the Temporal UI instead of showing it",
              flush=True)
    if not server.should_exit:
        controller.ui_embed_port = None
        controller.publish_soon()


def page_url(host: str, port: int) -> str:
    """Where to open the page: a wildcard bind is reached as localhost."""
    return f"http://{'localhost' if host in ('0.0.0.0', '::') else host}:{port}"


def main() -> None:
    try:
        asyncio.run(run(
            port=int(os.environ.get("TEMPO_PORT", 8000)),
            proxy_port=int(os.environ.get("TEMPO_PROXY_PORT", 7234)),
            temporal=os.environ.get("TEMPORAL_ADDRESS", "127.0.0.1:7233"),
            host=os.environ.get("TEMPO_HOST", "127.0.0.1"),
            metrics_port=int(os.environ.get("TEMPO_METRICS_PORT", 7235)),
            ui_port=int(os.environ.get("TEMPO_UI_PORT", 8234)),
            temporal_ui=os.environ.get("TEMPORAL_UI", "http://127.0.0.1:8233"),
        ))
    except KeyboardInterrupt:
        pass  # Ctrl+C before the signal handlers were installed
