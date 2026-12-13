"""Cleanup loop and disk guard.

Every ``SWEEP_INTERVAL_S`` (60 s) the janitor:

- deletes the folder of a delivered job after a 2-minute grace (a browser may retry the fetch),
- expires ``ready`` jobs nobody fetched within ``JOB_TTL_MIN`` and deletes their folders,
- deletes leftover folders of failed or cancelled jobs, and folders no job owns,
- drops job records 1 hour after they reached an end state,
- keeps only the newest cached YouTube players of the challenge solver (ADR-0012).

At startup it deletes every job folder: job state lives in memory, so nothing survives a restart.
"""

import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

from ldlp.jobs.models import JobState
from ldlp.ytdlp.base import prune_player_cache

if TYPE_CHECKING:
    from ldlp.jobs.manager import JobManager

log = logging.getLogger("ldlp.janitor")

SWEEP_INTERVAL_S = 60.0
DELIVERED_GRACE_S = 120.0
RECORD_TTL_S = 3600.0


def free_disk(path: Path) -> int:
    """Free bytes on the file system holding ``path`` (or its nearest existing parent)."""
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def remove_tree(path: Path, attempts: int = 10, delay: float = 0.2) -> bool:
    """Delete a folder. Retries briefly: on Windows a just-killed process may still hold a file."""
    for attempt in range(attempts):
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            return True
        except OSError as exc:
            if attempt == attempts - 1:
                log.warning("could not delete %s: %s", path, exc)
                return False
            time.sleep(delay)
        else:
            return True
    return False


class Janitor:
    def __init__(
        self,
        manager: JobManager,
        *,
        job_ttl_s: float,
        interval_s: float = SWEEP_INTERVAL_S,
        delivered_grace_s: float = DELIVERED_GRACE_S,
        record_ttl_s: float = RECORD_TTL_S,
    ) -> None:
        self._manager = manager
        self.job_ttl_s = job_ttl_s
        self.interval_s = interval_s
        self.delivered_grace_s = delivered_grace_s
        self.record_ttl_s = record_ttl_s

    def startup_sweep(self) -> None:
        jobs_dir = self._manager.jobs_dir
        if not jobs_dir.is_dir():
            return
        for child in jobs_dir.iterdir():
            if child.is_dir():
                remove_tree(child)
            else:
                child.unlink(missing_ok=True)

    async def run(self) -> None:
        while True:
            await asyncio.sleep(self.interval_s)
            try:
                await self.sweep()
            except Exception:
                log.exception("janitor sweep failed")

    async def sweep(self) -> None:
        manager = self._manager
        now = manager.clock()
        doomed: list[Path] = []
        for job in list(manager.jobs.values()):
            if job.state is JobState.READY and job.ready_at + self.job_ttl_s <= now:
                manager.expire(job)
            if job.state is JobState.DELIVERED:
                if job.delivered_at + self.delivered_grace_s <= now:
                    doomed.append(job.dir)
            elif job.state.is_end:
                doomed.append(job.dir)
            if job.state.is_end and job.ended_at + self.record_ttl_s <= now:
                manager.drop(job)

        owned = {job.dir.name for job in manager.jobs.values()}
        if manager.jobs_dir.is_dir():
            doomed.extend(
                child
                for child in manager.jobs_dir.iterdir()
                if child.is_dir() and child.name not in owned
            )
        for path in doomed:
            if path.exists():
                await asyncio.to_thread(remove_tree, path)
        await asyncio.to_thread(prune_player_cache, manager.settings)
