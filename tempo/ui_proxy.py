"""The Temporal UI, passed through so Tempo's page can show it beside the runs.

The Temporal UI sends ``X-Frame-Options: SAMEORIGIN``, so a browser refuses to show it in
another page's frame. This pass-through serves the same UI on a port of its own and leaves
that header (and any CSP ``frame-ancestors``) out. Everything else goes through untouched.
"""
from __future__ import annotations

import re

import httpx
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response, StreamingResponse

# Hop-by-hop headers belong to one connection, never to the message passed on
_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
        "transfer-encoding", "upgrade"}
_FRAME_ANCESTORS = re.compile(r"\s*frame-ancestors[^;]*;?", re.IGNORECASE)
START = "/__tempo/start"
# The page opens the UI here first: beside Tempo's panes the UI's own sidebar only takes room, so it starts
# collapsed (the UI keeps that in localStorage as navOpen). Someone who opens it again keeps it open.
_START_PAGE = """<!doctype html><meta charset="utf-8"><title>Temporal UI</title><script>
try { if (localStorage.getItem('navOpen') === null) localStorage.setItem('navOpen', 'false'); } catch (e) {}
var to = new URLSearchParams(location.search).get('to') || '/';
location.replace(to.charAt(0) === '/' && to.charAt(1) !== '/' ? to : '/');
</script>"""


def _response_headers(headers: httpx.Headers, upstream: str) -> list[tuple[str, str]]:
    out = []
    for name, value in headers.multi_items():
        low = name.lower()
        if low in _HOP or low == "x-frame-options":
            continue
        if low == "content-security-policy":
            value = _FRAME_ANCESTORS.sub("", value).strip()
            if not value:
                continue
        if low == "location" and value.startswith(upstream):
            value = value[len(upstream):] or "/"  # stay on the pass-through
        out.append((name, value))
    return out


async def _body(r: httpx.Response):
    """The response's bytes as they arrive, still compressed if they came that way."""
    if r.is_stream_consumed:  # already read, e.g. a response built in memory
        yield r.content
        return
    async for chunk in r.aiter_raw():
        yield chunk


def create_ui_proxy(upstream: str, transport: httpx.AsyncBaseTransport | None = None):
    """An ASGI app serving the Temporal UI at ``upstream`` (e.g. http://127.0.0.1:8233), frameable."""
    upstream = upstream.rstrip("/")
    client = httpx.AsyncClient(base_url=upstream, timeout=httpx.Timeout(30, read=None), follow_redirects=False,
                               transport=transport)

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await client.aclose()
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        request = Request(scope, receive)
        if request.url.path == START:
            await HTMLResponse(_START_PAGE, headers={"cache-control": "no-store"})(scope, receive, send)
            return
        headers = [(k, v) for k, v in request.headers.items() if k.lower() not in _HOP and k.lower() != "host"]
        # The UI checks that a write comes from its own origin, so writes say they come from there
        headers = [(k, upstream if k.lower() == "origin" else v) for k, v in headers]
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        try:
            upstream_request = client.build_request(request.method, path, headers=headers, content=await request.body())
            r = await client.send(upstream_request, stream=True)
        except httpx.HTTPError:
            response = Response("The Temporal UI isn't answering. Is `temporal server start-dev` running?",
                                status_code=502, media_type="text/plain")
            await response(scope, receive, send)
            return
        response = StreamingResponse(_body(r), status_code=r.status_code,
                                     headers=None, background=BackgroundTask(r.aclose))
        response.raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1"))
                                for k, v in _response_headers(r.headers, upstream)]
        await response(scope, receive, send)

    return app
