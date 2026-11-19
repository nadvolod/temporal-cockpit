"""Start, kill and restart the Worker as a real child process."""
import asyncio
import os
import sys
from typing import Callable


class Supervisor:
    def __init__(self, env: dict[str, str], on_change: Callable[[bool], None],
                 module: str = "tempo.worker"):
        self._env = env
        self._module = module
        self._on_change = on_change
        self._proc: asyncio.subprocess.Process | None = None
        self._watcher: asyncio.Task | None = None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc else None

    @property
    def running(self) -> bool:
        return self._proc is not None

    async def start(self) -> None:
        if self._proc:
            return
        self._proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", self._module, env={**os.environ, **self._env})
        self._on_change(True)
        self._watcher = asyncio.create_task(self._watch(self._proc))

    async def _watch(self, proc) -> None:
        await proc.wait()
        if proc is self._proc:
            self._proc = None
            self._on_change(False)

    async def kill(self) -> None:
        proc = self._proc
        if not proc:
            return
        self._proc = None
        try:
            proc.kill()
        except ProcessLookupError:
            pass  # it already exited on its own
        await proc.wait()
        self._on_change(False)

    async def restart(self) -> None:
        await self.kill()
        await self.start()
