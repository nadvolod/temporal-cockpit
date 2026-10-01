import os
import signal
import subprocess
import sys

from tests.helpers import wait_until


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_worker_exits_when_the_app_that_started_it_dies(env):
    """An app that dies uncleanly leaves its Worker reparented. It must not live on
    to attach to the next run's proxy."""
    parent = ("import subprocess, sys, time\n"
              "p = subprocess.Popen([sys.executable, '-m', 'cockpit.worker'], stdout=subprocess.DEVNULL)\n"
              "print(p.pid, flush=True)\n"
              "time.sleep(3)\n")  # long enough for the Worker to start; then die without cleanup
    env_vars = {**os.environ, "COCKPIT_PROXY": env.client.service_client.config.target_host,
                "COCKPIT_SETTINGS_URL": "http://127.0.0.1:1/"}
    proc = subprocess.Popen([sys.executable, "-c", parent], stdout=subprocess.PIPE, text=True, env=env_vars)
    worker = int(proc.stdout.readline())
    try:
        proc.wait(timeout=10)
        await wait_until(lambda: not _alive(worker), timeout=5)
    finally:
        if _alive(worker):
            os.kill(worker, signal.SIGKILL)
