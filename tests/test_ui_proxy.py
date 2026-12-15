"""The Temporal UI pass-through: the same UI, but a page may show it in a frame."""
import httpx

from tempo.ui_proxy import create_ui_proxy

UPSTREAM = "http://127.0.0.1:8233"


def _client(handler):
    app = create_ui_proxy(UPSTREAM, transport=httpx.MockTransport(handler))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8234")


async def test_the_ui_can_be_framed_and_is_otherwise_untouched():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, text="<html>Temporal</html>", headers={
            "x-frame-options": "SAMEORIGIN",
            "content-security-policy": "default-src 'self'; frame-ancestors 'self'; img-src *",
            "set-cookie": "_csrf=abc; Path=/; SameSite=Strict",
            "content-type": "text/html"})

    async with _client(handler) as c:
        r = await c.get("/namespaces/default/workflows/order-1?tab=history")
    assert r.status_code == 200 and r.text == "<html>Temporal</html>"
    assert seen["url"] == f"{UPSTREAM}/namespaces/default/workflows/order-1?tab=history"
    assert "x-frame-options" not in r.headers
    assert r.headers["content-security-policy"] == "default-src 'self'; img-src *"
    assert r.headers["set-cookie"] == "_csrf=abc; Path=/; SameSite=Strict"


async def test_a_policy_that_only_restricted_framing_is_dropped():
    async with _client(lambda request: httpx.Response(200, headers={"content-security-policy": "frame-ancestors 'self'"})) as c:
        r = await c.get("/")
    assert "content-security-policy" not in r.headers


async def test_writes_reach_the_ui_as_if_from_its_own_origin():
    seen = {}

    def handler(request):
        seen.update(method=request.method, origin=request.headers.get("origin"), body=request.content,
                    token=request.headers.get("x-csrf-token"))
        return httpx.Response(200, json={"ok": True})

    async with _client(handler) as c:
        r = await c.post("/api/v1/namespaces/default/workflows/order-1/terminate", content=b'{"reason":"demo"}',
                         headers={"origin": "http://127.0.0.1:8234", "x-csrf-token": "abc"})
    assert r.json() == {"ok": True}
    assert seen == {"method": "POST", "origin": UPSTREAM, "body": b'{"reason":"demo"}', "token": "abc"}


async def test_a_redirect_stays_on_the_pass_through():
    async with _client(lambda request: httpx.Response(302, headers={"location": f"{UPSTREAM}/namespaces/default/workflows"})) as c:
        r = await c.get("/")
    assert r.status_code == 302 and r.headers["location"] == "/namespaces/default/workflows"


async def test_a_ui_that_is_down_says_so():
    def handler(request):
        raise httpx.ConnectError("refused")

    async with _client(handler) as c:
        r = await c.get("/")
    assert r.status_code == 502 and "temporal server start-dev" in r.text


async def test_the_start_page_collapses_the_sidebar_then_goes_on_to_the_ui():
    def handler(request):
        raise AssertionError("the start page is the pass-through's own")

    async with _client(handler) as c:
        r = await c.get("/__tempo/start", params={"to": "/namespaces/default/workflows/order-1"})
    assert r.status_code == 200
    assert "localStorage.setItem('navOpen', 'false')" in r.text  # only when unset, so a reopened sidebar stays open
    assert "location.replace" in r.text and "!== '/'" in r.text  # only to a path on the same pass-through
