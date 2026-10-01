"""HTTP API and SSE stream for the Cockpit page."""
import asyncio
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles


def create_app(controller, catalog_payload: dict, static_dir: Path) -> FastAPI:
    app = FastAPI(title="Temporal Cockpit")
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    async def index():
        return FileResponse(static_dir / "index.html")

    @app.get("/api/features")
    async def features():
        return catalog_payload

    @app.get("/api/settings")
    async def get_settings():
        return controller.settings

    @app.put("/api/settings")
    async def put_settings(values: dict = Body(...)):
        try:
            return await controller.set_settings(values)
        except (KeyError, ValueError, TypeError) as err:
            raise HTTPException(400, f"Unknown or invalid setting: {err}")

    @app.put("/api/mode")
    async def put_mode(body: dict = Body(...)):
        try:
            await controller.set_mode(body.get("mode"))
        except ValueError:
            raise HTTPException(400, "Mode must be auto, slow or step.")
        return {"mode": body["mode"]}

    @app.post("/api/next")
    async def post_next():
        return await controller.next()

    @app.post("/api/actions/{name}")
    async def post_action(name: str, body: dict = Body(default={})):
        try:
            return await controller.action(name, body.get("order_id"))
        except KeyError:
            raise HTTPException(404, f"No action named {name}")

    @app.post("/api/worker/{op}")
    async def post_worker(op: str):
        try:
            await controller.worker(op)
        except KeyError:
            raise HTTPException(404, f"No Worker operation {op}")
        return {"ok": True}

    @app.get("/api/events")
    async def events(request: Request):
        q = controller.hub.subscribe()
        controller.publish()

        async def stream():
            try:
                while not await request.is_disconnected():
                    try:
                        data = await asyncio.wait_for(q.get(), 15)
                        yield f"data: {data}\n\n"
                    except TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                controller.hub.unsubscribe(q)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    return app
