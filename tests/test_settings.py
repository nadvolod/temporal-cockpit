import asyncio

import httpx

from cockpit import knobs, settings


async def test_follow_survives_bad_answers(monkeypatch):
    answers = iter([b"not json", b"[1, 2]", b'"text"', b'{"payment_failure_rate": 0.5}'])

    def handler(request):
        return httpx.Response(200, content=next(answers, b'{"payment_failure_rate": 0.5}'))

    real = httpx.AsyncClient
    monkeypatch.setattr(settings.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    task = asyncio.create_task(settings.follow("http://cockpit/api/settings", interval=0.01))
    try:
        for _ in range(100):
            await asyncio.sleep(0.01)
            if settings.payment_failure_rate == 0.5:
                break
        assert not task.done(), task.exception() if task.done() else None
        assert settings.payment_failure_rate == 0.5
    finally:
        task.cancel()
        settings.update(knobs.defaults("runtime"))
