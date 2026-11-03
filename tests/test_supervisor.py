import asyncio
import subprocess

from cockpit.supervisor import Supervisor
from tests.helpers import wait_until


async def test_start_kill_restart(env):
    changes = []
    sup = Supervisor({"COCKPIT_PROXY": env.client.service_client.config.target_host,
                      "COCKPIT_SETTINGS_URL": "http://127.0.0.1:9/none"}, changes.append)
    await sup.start()
    assert sup.running
    await sup.kill()
    assert not sup.running
    await sup.restart()
    assert sup.running
    await sup.kill()
    assert changes == [True, False, True, False]


async def test_crash_on_its_own_shows_stopped():
    changes = []
    sup = Supervisor({"COCKPIT_PROXY": "127.0.0.1:1"}, changes.append)  # nothing listens there
    await sup.start()
    await wait_until(lambda: not sup.running, timeout=30)
    assert changes[-1] is False


async def test_kill_after_it_exits_on_its_own():
    changes = []
    sup = Supervisor({"COCKPIT_PROXY": "127.0.0.1:1"}, changes.append)  # nothing listens there
    await sup.start()
    # Hold the watcher off so kill() lands in the window after the child has exited
    # but before the watcher has noticed.
    sup._watcher.cancel()
    await sup._proc.wait()
    await sup.kill()
    assert not sup.running
    assert changes == [True, False]


async def test_supervisor_runs_the_given_module(env, shipping):
    changes = []
    sup = Supervisor({"COCKPIT_PROXY": env.client.service_client.config.target_host,
                      "COCKPIT_SETTINGS_URL": "http://127.0.0.1:9/none"}, changes.append,
                     module="cockpit.industries.partner_worker")
    await sup.start()
    try:
        assert sup.running
        pid = sup._proc.pid
        cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
        assert "-m cockpit.industries.partner_worker" in cmd
        await asyncio.sleep(1.5)
        assert sup._proc is not None and sup._proc.returncode is None  # the module imported and is polling
    finally:
        await sup.kill()
    assert changes == [True, False]
