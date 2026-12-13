import asyncio
import shutil

from ldlp.config import Settings
from ldlp.jobs import janitor as janitor_module
from ldlp.jobs.janitor import Janitor, free_disk, remove_tree
from ldlp.jobs.models import Job, JobState


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeManager:
    """The part of JobManager the janitor uses."""

    def __init__(self, root, clock: Clock) -> None:
        self.settings = Settings(data_dir=root)
        self.jobs_dir = root / "jobs"
        self.jobs: dict[str, Job] = {}
        self.clock = clock
        self.janitor = Janitor(self, job_ttl_s=30 * 60)

    def expire(self, job: Job) -> None:
        job.state = JobState.EXPIRED
        job.ended_at = self.clock()

    def drop(self, job: Job) -> None:
        del self.jobs[job.id]


def make(tmp_path):
    clock = Clock()
    manager = FakeManager(tmp_path, clock)
    manager.jobs_dir.mkdir(parents=True)
    return manager, clock


def add_job(manager: FakeManager, job_id: str, state: JobState, **times) -> Job:
    job = Job(id=job_id, dir=manager.jobs_dir / job_id, option_id="a:mp3:320", created=0.0)
    job.dir.mkdir()
    (job.dir / "file.mp3").write_bytes(b"x")
    job.state = state
    for name, value in times.items():
        setattr(job, name, value)
    manager.jobs[job_id] = job
    return job


def sweep(manager: FakeManager) -> None:
    asyncio.run(manager.janitor.sweep())


def test_delivered_folder_waits_for_the_grace_period(tmp_path):
    manager, clock = make(tmp_path)
    job = add_job(manager, "j_a", JobState.DELIVERED, delivered_at=0.0, ended_at=0.0)
    clock.now = 119
    sweep(manager)
    assert job.dir.exists()
    clock.now = 120
    sweep(manager)
    assert not job.dir.exists()
    assert "j_a" in manager.jobs  # the record stays for status queries


def test_unfetched_ready_job_expires(tmp_path):
    manager, clock = make(tmp_path)
    job = add_job(manager, "j_a", JobState.READY, ready_at=0.0)
    clock.now = 30 * 60 - 1
    sweep(manager)
    assert job.state is JobState.READY
    assert job.dir.exists()
    clock.now = 30 * 60
    sweep(manager)
    assert job.state is JobState.EXPIRED
    assert not job.dir.exists()


def test_failed_and_cancelled_folders_are_removed(tmp_path):
    manager, _ = make(tmp_path)
    failed = add_job(manager, "j_a", JobState.ERROR, ended_at=0.0)
    cancelled = add_job(manager, "j_b", JobState.CANCELLED, ended_at=0.0)
    running = add_job(manager, "j_c", JobState.DOWNLOADING)
    sweep(manager)
    assert not failed.dir.exists()
    assert not cancelled.dir.exists()
    assert running.dir.exists()


def test_old_records_are_dropped(tmp_path):
    manager, clock = make(tmp_path)
    add_job(manager, "j_a", JobState.ERROR, ended_at=0.0)
    add_job(manager, "j_b", JobState.DELIVERED, delivered_at=0.0, ended_at=0.0)
    add_job(manager, "j_c", JobState.QUEUED)
    clock.now = 3599
    sweep(manager)
    assert set(manager.jobs) == {"j_a", "j_b", "j_c"}
    clock.now = 3600
    sweep(manager)
    assert set(manager.jobs) == {"j_c"}


def test_orphan_folders_are_removed(tmp_path):
    manager, _ = make(tmp_path)
    kept = add_job(manager, "j_a", JobState.QUEUED)
    orphan = manager.jobs_dir / "j_orphan"
    orphan.mkdir()
    sweep(manager)
    assert kept.dir.exists()
    assert not orphan.exists()


def test_startup_sweep_clears_everything(tmp_path):
    manager, _ = make(tmp_path)
    (manager.jobs_dir / "j_old").mkdir()
    (manager.jobs_dir / "j_old" / "a.part").write_bytes(b"x")
    (manager.jobs_dir / "stray.txt").write_text("x")
    manager.janitor.startup_sweep()
    assert list(manager.jobs_dir.iterdir()) == []


def test_run_keeps_sweeping_after_an_error(tmp_path, monkeypatch):
    manager, _ = make(tmp_path)
    manager.janitor.interval_s = 0.01
    calls = []

    async def flaky_sweep():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(manager.janitor, "sweep", flaky_sweep)

    async def scenario():
        task = asyncio.create_task(manager.janitor.run())
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(scenario())
    assert len(calls) >= 2


def test_remove_tree_retries_a_locked_folder(tmp_path, monkeypatch):
    target = tmp_path / "locked"
    target.mkdir()
    real_rmtree = shutil.rmtree
    attempts = []

    def rmtree(path):
        attempts.append(path)
        if len(attempts) < 3:
            raise PermissionError("in use")
        real_rmtree(path)

    monkeypatch.setattr(janitor_module.shutil, "rmtree", rmtree)
    assert remove_tree(target, delay=0)
    assert len(attempts) == 3
    assert not target.exists()


def test_remove_tree_gives_up(tmp_path, monkeypatch):
    def rmtree(path):
        raise PermissionError("in use")

    monkeypatch.setattr(janitor_module.shutil, "rmtree", rmtree)
    assert not remove_tree(tmp_path, attempts=2, delay=0)


def test_remove_tree_of_a_missing_folder(tmp_path):
    assert remove_tree(tmp_path / "missing")


def test_free_disk_of_a_folder_that_does_not_exist_yet(tmp_path):
    assert free_disk(tmp_path / "a" / "b") == shutil.disk_usage(tmp_path).free


def test_sweep_prunes_old_cached_players(tmp_path):
    manager, _ = make(tmp_path)
    folder = tmp_path / "cache" / "challenge-solver"
    folder.mkdir(parents=True)
    for name in ("player,1.json", "player,2.json", "player,3.json"):
        (folder / name).write_text("{}")
    asyncio.run(manager.janitor.sweep())
    assert len(list(folder.iterdir())) == 2
