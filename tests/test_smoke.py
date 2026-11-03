async def test_dev_server_answers(env):
    assert await env.client.service_client.check_health()
