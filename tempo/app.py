"""HTTP API and SSE stream for Tempo page."""
import asyncio
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from tempo.access import Refused


def create_app(controller, catalog_payload: dict, static_dir: Path) -> FastAPI:
    app = FastAPI(title="Tempo")
    streams: set[asyncio.Queue] = set()
    closing = asyncio.Event()

    def close_streams() -> None:
        """End every open SSE stream, so a graceful shutdown doesn't wait on them."""
        closing.set()
        for q in streams:
            if q.full():
                q.get_nowait()
            q.put_nowait(None)

    app.state.close_streams = close_streams
    app.add_middleware(_SameOriginWrites)
    app.mount("/static", _Revalidated(directory=static_dir), name="static")

    @app.get("/")
    async def index():
        return FileResponse(static_dir / "index.html", headers=_NO_CACHE)

    @app.get("/api/features")
    async def features():
        return catalog_payload

    @app.get("/api/settings")
    async def get_settings():
        return controller.settings

    # A stand-in for the outside APIs the Timers Lesson's Activities call. It answers after
    # the "API response time" knob, and costs Tempo nothing while it waits.
    DEMO_API = {"carrier-quote": "quote", "fraud-score": "score", "hotel-rates": "rate"}

    @app.get("/api/demo/{name}")
    async def demo_api(name: str, id: str = "", total: int = 0):
        if name not in DEMO_API:
            raise HTTPException(404, f"No demo API named {name}")
        await asyncio.sleep(float(controller.settings.get("api_delay", 10)))
        value = {"quote": f"${4 + total % 17}.90", "score": f"{(total * 7) % 100}/100 low risk",
                 "rate": f"${89 + total % 60}/night"}[DEMO_API[name]]
        return {"id": id, "result": value}

    @app.put("/api/settings")
    async def put_settings(values: dict = Body(...)):
        try:
            return await controller.set_settings(values)
        except (KeyError, ValueError, TypeError) as err:
            raise HTTPException(400, f"Unknown or invalid setting: {err}")

    @app.put("/api/industry")
    async def put_industry(body: dict = Body(...)):
        try:
            await controller.set_industry(body.get("industry"))
        except ValueError:
            raise HTTPException(400, "Unknown industry.")
        return {"industry": body["industry"]}

    @app.put("/api/mode")
    async def put_mode(body: dict = Body(...)):
        try:
            await controller.set_mode(body.get("mode"))
        except Refused as err:
            raise HTTPException(409, str(err))
        except ValueError:
            raise HTTPException(400, "Mode must be auto, slow or step.")
        return {"mode": body["mode"]}

    @app.put("/api/service")
    async def put_service(body: dict = Body(...)):
        """The Nexus access Lesson's Temporal Service: "dev" or "cloud" (docs/adr/0003)."""
        try:
            await controller.access.set_service(body.get("service"))
        except Refused as err:
            raise HTTPException(409, str(err))
        except ValueError:
            raise HTTPException(400, "The Temporal Service is dev or cloud.")
        if controller.access.error:
            raise HTTPException(502, controller.access.error)
        return {"service": controller.access.service}

    @app.post("/api/next")
    async def post_next():
        return await controller.next()

    @app.post("/api/actions/{name}")
    async def post_action(name: str, body: dict = Body(default={})):
        try:
            return await controller.action(name, body.get("order_id"), body.get("role"), body.get("query"))
        except KeyError:
            raise HTTPException(404, f"No action named {name}")

    @app.post("/api/worker/{op}")
    async def post_worker(op: str, team: str | None = None):
        try:
            await (controller.worker(op, team=team) if team else controller.worker(op))
        except KeyError:
            raise HTTPException(404, f"No Worker operation {op}" if not team else f"No Worker {op} for team {team}")
        return {"ok": True}

    @app.get("/api/events")
    async def events(request: Request):
        async def stream():
            q = controller.hub.subscribe()  # here, so a client gone before the first frame leaks nothing
            streams.add(q)
            try:
                controller.publish()
                while not closing.is_set() and not await request.is_disconnected():
                    try:
                        data = await asyncio.wait_for(q.get(), 15)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if data is None:
                        break
                    yield f"data: {data}\n\n"
            finally:
                streams.discard(q)
                controller.hub.unsubscribe(q)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    return app


_NO_CACHE = {"Cache-Control": "no-cache"}


class _Revalidated(StaticFiles):
    """Static files the browser re-checks on every load, so an edited page shows at once."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(_NO_CACHE)
        return response


class _SameOriginWrites:
    """Refuse a write sent by another site's page: its browser names that site in Origin.

    Same-origin means the Origin's host:port is the Host the browser sent, so a page served
    on any host port (Docker's -p 9000:8000, say) can still write to itself. The Host must
    also be loopback, so a DNS-rebound name pointing at this machine cannot write either.
    """

    DEFAULT_PORTS = {"http": "80", "https": "443"}
    LOOPBACK = {"localhost", "127.0.0.1", "[::1]"}

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            headers = dict(scope["headers"])
            origin = headers.get(b"origin")
            host = headers.get(b"host", b"").decode("latin-1")
            if not self._loopback(host) or (
                    origin is not None and not self._same(origin.decode("latin-1"), host)):
                await JSONResponse({"detail": "Cross-origin request refused."}, 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)

    @classmethod
    def _loopback(cls, host: str) -> bool:
        name = host.lower()
        if not name.startswith("["):
            name = name.partition(":")[0]
        elif "]" in name:
            name = name[: name.index("]") + 1]
        return name in cls.LOOPBACK

    @classmethod
    def _same(cls, origin: str, host: str) -> bool:
        scheme, sep, origin_host = origin.partition("://")
        if not sep or not host:
            return False
        default = cls.DEFAULT_PORTS.get(scheme.lower())

        def bare(h: str) -> str:
            h = h.lower()
            return h[: -len(default) - 1] if default and h.endswith(f":{default}") else h

        return bare(origin_host) == bare(host)
