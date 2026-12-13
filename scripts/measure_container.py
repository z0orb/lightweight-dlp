"""Measure the running container against the memory and latency budgets (docs/perf.md).

Run from the host while the compose service is up (it restarts the container first, which also
resets the cgroup's ``memory.peak``):

    uv run python scripts/measure_container.py [--option a:mp3:320] [--url …]
        [--playlist URL --items 1-5]

With ``--playlist`` it also lists that playlist and downloads the items the way the page's folder
delivery does (each item fetched as soon as it is ready), sampling memory and the disk use of the
job folders (Phase 7: about one item at a time).

Memory is read from the container's cgroup (v2). Two views are reported, because they differ a
lot: ``docker stats`` (the spec's method) counts *active page cache* — the ffmpeg, ffprobe and Deno
binaries (~460 MB together) and Python's files once read — which the kernel drops under pressure.
The *working set* (``anon + kernel + shmem`` from ``memory.stat``; tmpfs counts as shmem) is what
the processes really hold and can't give back without swapping.
"""

import argparse
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
HEADERS = {"Origin": BASE, "Content-Type": "application/json"}
DEFAULT_URL = "https://www.youtube.com/watch?v=FUyIG3jXTwg"
SECOND_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
MIB = 1024 * 1024
STOP_FILE = "/tmp/.ldlp-sampler-stop"  # noqa: S108 - inside the container's private tmpfs


def docker(*args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed executable, our own arguments
        ["docker", *args],  # noqa: S607 - docker from PATH, as the operator runs it
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    ).stdout.strip()


def request(method: str, path: str, body: dict | None = None) -> tuple[int, dict | bytes]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=HEADERS)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 - localhost only
            raw = resp.read()
            status = resp.status
            kind = resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        raw, status, kind = exc.read(), exc.code, exc.headers.get("Content-Type", "")
    return status, json.loads(raw) if "json" in kind else raw


def cgroup(container: str) -> dict[str, int]:
    out = docker(
        "exec",
        container,
        "sh",
        "-c",
        "cat /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory.peak; "
        "cat /sys/fs/cgroup/memory.stat; cat /sys/fs/cgroup/memory.events",
    )
    lines = out.splitlines()
    values = {"current": int(lines[0]), "peak": int(lines[1])}
    for line in lines[2:]:
        key, value = line.split()
        values[key] = int(value)
    values["working_set"] = values["anon"] + values["kernel"] + values["shmem"]
    return values


def memory(container: str) -> dict:
    values = cgroup(container)
    return {
        "docker_stats": docker_stats(container),
        "working_set_mib": round(values["working_set"] / MIB, 1),
        "anon_mib": round(values["anon"] / MIB, 1),
        "page_cache_mib": round(values["file"] / MIB, 1),
    }


def processes(container: str) -> list[str]:
    """``pid rss_kib command`` for every process in the container (the image has no ``ps``)."""
    script = (
        "for p in /proc/[0-9]*; do [ -r $p/cmdline ] || continue; "
        "r=$(awk '/^VmRSS/{print $2}' $p/status); [ -n \"$r\" ] || continue; "
        "echo \"${p#/proc/} $r $(tr '\\0' ' ' < $p/cmdline | cut -c1-90)\"; done"
    )
    return docker("exec", container, "sh", "-c", script).splitlines()


def docker_stats(container: str) -> str:
    return docker("stats", "--no-stream", "--format", "{{.MemUsage}}", container)


def wait_healthy(container: str, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if docker("inspect", "-f", "{{.State.Health.Status}}", container) == "healthy":
            return
        time.sleep(1)
    raise SystemExit("container did not become healthy")


def probe(url: str) -> tuple[float, dict]:
    start = time.perf_counter()
    status, body = request("POST", "/api/probe", {"url": url})
    elapsed = time.perf_counter() - start
    if status != 200 or not isinstance(body, dict):
        raise SystemExit(f"probe failed: {status} {body!r}")
    return elapsed, body


WORKING_SET = "awk '/^(anon|kernel|shmem) /{s+=$2} END{print s}' /sys/fs/cgroup/memory.stat"
JOBS_DISK = "du -sb /data/jobs | cut -f1"


class Sampler(threading.Thread):
    """Runs ``command`` inside the container every 100 ms (default: the working set); keeps the
    maximum of the numbers it prints."""

    def __init__(self, container: str, command: str = WORKING_SET, name: str = "mem") -> None:
        super().__init__(daemon=True)
        stop = f"{STOP_FILE}-{name}"
        script = f"rm -f {stop}; while [ ! -e {stop} ]; do {command}; sleep 0.1; done; rm -f {stop}"
        self._stop_file = stop
        self._container = container
        self._proc = subprocess.Popen(  # noqa: S603 - fixed executable
            ["docker", "exec", container, "sh", "-c", script],  # noqa: S607
            stdout=subprocess.PIPE,
            text=True,
        )
        self.max = 0

    def run(self) -> None:
        for line in self._proc.stdout or ():
            if line.strip().isdigit():
                self.max = max(self.max, int(line))

    def stop(self) -> None:
        # Ending the docker exec client would leave the loop running inside the container.
        docker("exec", self._container, "touch", self._stop_file)
        self._proc.wait(timeout=10)


def run_job(probe_id: str, option: str) -> dict:
    start = time.perf_counter()
    status, body = request("POST", "/api/jobs", {"probe_id": probe_id, "option_id": option})
    if status != 202 or not isinstance(body, dict):
        raise SystemExit(f"job failed to start: {status} {body!r}")
    job = body
    first_progress = None
    while True:
        _, snap = request("GET", f"/api/jobs/{job['job_id']}")
        if not isinstance(snap, dict):
            raise SystemExit(f"bad job snapshot: {snap!r}")
        if first_progress is None and snap["state"] in ("downloading", "processing"):
            first_progress = time.perf_counter() - start
        if snap["state"] in ("ready", "error", "cancelled", "expired"):
            break
        time.sleep(0.1)
    ready = time.perf_counter() - start
    if snap["state"] != "ready":
        raise SystemExit(f"job ended as {snap['state']}: {snap.get('error')}")
    _, data = request("GET", job["file_url"])
    return {
        "state": snap["state"],
        "filename": snap["filename"],
        "size": len(data) if isinstance(data, bytes) else None,
        "to_running_s": round(first_progress or 0, 2),
        "to_ready_s": round(ready, 2),
    }


def run_playlist(container: str, url: str, items: str, option: str) -> dict:
    """List a playlist, then download ``items`` fetching each one as soon as it is ready."""
    start = time.perf_counter()
    status, body = request("POST", "/api/probe", {"url": url, "playlist": True})
    listed = time.perf_counter() - start
    if status != 200 or not isinstance(body, dict) or body.get("kind") != "playlist":
        raise SystemExit(f"playlist probe failed: {status} {body!r}")
    first, _, last = items.partition("-")
    wanted = list(range(int(first), int(last or first) + 1))
    memory_sampler = Sampler(container)
    disk_sampler = Sampler(container, JOBS_DISK, "disk")
    memory_sampler.start()
    disk_sampler.start()
    time.sleep(0.5)
    start = time.perf_counter()
    status, job = request(
        "POST",
        "/api/jobs",
        {"probe_id": body["probe_id"], "option_id": option, "options": {"items": wanted}},
    )
    if status != 202 or not isinstance(job, dict):
        raise SystemExit(f"playlist job failed to start: {status} {job!r}")
    fetched: dict[int, int] = {}
    while True:
        _, snap = request("GET", f"/api/jobs/{job['job_id']}")
        for item in snap["items"]:
            if item["state"] == "ready" and item["index"] not in fetched:
                _, data = request("GET", f"/api/jobs/{job['job_id']}/items/{item['index']}/file")
                fetched[item["index"]] = len(data) if isinstance(data, bytes) else 0
        if snap["state"] in ("delivered", "error", "cancelled", "expired"):
            break
        time.sleep(0.2)
    took = time.perf_counter() - start
    time.sleep(1)
    memory_sampler.stop()
    disk_sampler.stop()
    return {
        "list_s": round(listed, 2),
        "listed_items": body["playlist"]["count"],
        "state": snap["state"],
        "items": {
            str(i["index"]): i["error"]["code"] if i["error"] else i["state"] for i in snap["items"]
        },
        "took_s": round(took, 1),
        "largest_item_mib": round(max(fetched.values(), default=0) / MIB, 1),
        "all_items_mib": round(sum(fetched.values()) / MIB, 1),
        "jobs_disk_peak_mib": round(disk_sampler.max / MIB, 1),
        "working_set_peak_mib": round(memory_sampler.max / MIB, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--container", default="lightweight-dlp-ldlp-1")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--option", default="a:mp3:320")
    parser.add_argument("--no-restart", action="store_true")
    parser.add_argument("--playlist", help="also list this playlist and download --items")
    parser.add_argument("--items", default="1-5", help="playlist items, like 1-5")
    args = parser.parse_args()
    c = args.container
    report: dict = {}

    if not args.no_restart:
        docker("restart", c)
    wait_healthy(c)
    time.sleep(2)
    report["start"] = memory(c)

    cold, body = probe(args.url)
    warm, _ = probe(args.url)
    time.sleep(5)
    report["idle_after_probe"] = memory(c)
    other, _ = probe(SECOND_URL)
    report["probe_s"] = {
        "cold_first_in_process": round(cold, 2),
        "cached_same_link": round(warm, 4),
        "cold_other_link": round(other, 2),
    }

    sampler = Sampler(c)
    sampler.start()
    time.sleep(0.5)
    report["job"] = run_job(body["probe_id"], args.option)
    time.sleep(1)
    sampler.stop()
    after = cgroup(c)
    report["job_memory"] = {
        "option": args.option,
        "cgroup_memory_peak_mib": round(after["peak"] / MIB, 1),
        "working_set_peak_mib": round(sampler.max / MIB, 1),
        "oom_kills": after.get("oom_kill", 0),
        "docker_stats_after": docker_stats(c),
    }
    time.sleep(5)
    report["idle_after_job"] = memory(c)
    if args.playlist:
        report["playlist"] = run_playlist(c, args.playlist, args.items, args.option)
        time.sleep(5)
        report["idle_after_playlist"] = memory(c)
    report["processes"] = processes(c)
    image = docker("inspect", "-f", "{{.Image}}", c)
    size = int(docker("image", "inspect", "-f", "{{.Size}}", image))
    report["image_disk_usage_mib"] = round(size / MIB, 1)  # containerd: unpacked + compressed
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
