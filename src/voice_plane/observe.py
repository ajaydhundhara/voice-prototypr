"""Per-call records for reviewing real calls: transcript, stage timings, token use and machine
load, one JSON object per line.

Records hold caller speech as text, so they are kept apart from logs: opt-in through
`CALL_RECORDS_DIR`, readable only by the owner, and pruned after `CALL_RECORDS_DAYS`. Review them
with `python -m voice_plane.calls`.
"""

import asyncio
import ctypes
import ctypes.util
import json
import os
import sys
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlparse

import httpx
import psutil

from .adapters import LOCAL_HOSTS

SAMPLE_SECONDS = 2.0
PRESSURE = {1: "normal", 2: "warn", 4: "critical"}


class CallRecord:
    def __init__(self, path: Path):
        self.path = path
        self.turn = 0
        self.started = time.time()
        self.sampler: asyncio.Task | None = None
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self.file = os.fdopen(fd, "a", buffering=1, encoding="utf-8")

    @classmethod
    def open(cls, directory: Path, session: str) -> "CallRecord":
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return cls(directory / f"{time.strftime('%Y%m%d-%H%M%S')}-{session[:8]}.jsonl")

    def write(self, kind: str, **data):
        """Append one record. Never raises: a full disk must not end the call."""
        if self.file.closed:
            return
        line = {"kind": kind, "t": round(time.time(), 3), **data}
        with suppress(OSError, TypeError, ValueError):
            self.file.write(json.dumps(line, ensure_ascii=False) + "\n")

    def event(self, event: dict):
        """An engine event, as sent to the browser; later usage records take its turn."""
        self.turn = event.get("turn", self.turn)
        self.write("event", **{k: v for k, v in event.items() if k not in ("session", "kind", "t")})

    def usage(self, fields: dict):
        """Token counts from an adapter (`on_usage`), attributed to the current turn."""
        self.write("asr" if fields.get("purpose") == "asr" else "llm", turn=self.turn, **fields)

    def start_sampling(self, machine: "Machine", interval: float = SAMPLE_SECONDS):
        async def run():
            while True:
                self.write("machine", **machine.sample())
                await asyncio.sleep(interval)

        self.sampler = asyncio.create_task(run())

    async def close(self, **data):
        if self.sampler:
            self.sampler.cancel()
            await asyncio.gather(self.sampler, return_exceptions=True)
        self.write("call_ended", duration_s=round(time.time() - self.started, 1), **data)
        with suppress(OSError):
            self.file.close()


class _RUsageV2(ctypes.Structure):
    """`struct rusage_info_v2` from <sys/resource.h>."""

    _fields_ = [("ri_uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64)
        for name in (
            "ri_user_time",
            "ri_system_time",
            "ri_pkg_idle_wkups",
            "ri_interrupt_wkups",
            "ri_pageins",
            "ri_wired_size",
            "ri_resident_size",
            "ri_phys_footprint",
            "ri_proc_start_abstime",
            "ri_proc_exit_abstime",
            "ri_child_user_time",
            "ri_child_system_time",
            "ri_child_pkg_idle_wkups",
            "ri_child_interrupt_wkups",
            "ri_child_pageins",
            "ri_child_elapsed_abstime",
            "ri_diskio_bytesread",
            "ri_diskio_byteswritten",
        )
    ]


_libc = ctypes.CDLL(ctypes.util.find_library("c")) if sys.platform == "darwin" else None


def darwin_usage(pid: int) -> tuple[int | None, int | None]:
    """Physical footprint (MB) and cumulative page-ins of a process on macOS.

    Resident size misses MLX's GPU buffers, so a loaded model server can show a few hundred MB
    resident while holding several GB; the footprint counts them. Page-ins rising during a call
    mean weights were read back from disk or swap."""
    if _libc is None:
        return None, None
    info = _RUsageV2()
    if _libc.proc_pid_rusage(pid, 2, ctypes.byref(info)) != 0:
        return None, None
    return info.ri_phys_footprint >> 20, info.ri_pageins


def memory_pressure() -> str | None:
    if _libc is None:
        return None
    level, size = ctypes.c_int(), ctypes.c_size_t(ctypes.sizeof(ctypes.c_int))
    name = b"kern.memorystatus_vm_pressure_level"
    if _libc.sysctlbyname(name, ctypes.byref(level), ctypes.byref(size), None, 0) != 0:
        return None
    return PRESSURE.get(level.value, str(level.value))


class Machine:
    """Samples system load and the CPU and memory of named processes (model servers, worker)."""

    def __init__(self, processes: dict[str, int]):
        self.procs: dict[str, psutil.Process] = {}
        self.pageins: dict[str, int] = {}
        for name, pid in processes.items():
            with suppress(psutil.Error):
                process = psutil.Process(pid)
                process.cpu_percent(None)  # primes the per-process CPU counter
                self.procs[name] = process
                self.pageins[name] = darwin_usage(pid)[1] or 0
        psutil.cpu_percent(None)
        self.swap_in = psutil.swap_memory().sin

    def sample(self) -> dict:
        memory, swap = psutil.virtual_memory(), psutil.swap_memory()
        out = {
            "cpu_pct": psutil.cpu_percent(None),
            "mem_available_mb": memory.available >> 20,
            "swap_used_mb": swap.used >> 20,
            "swap_in_mb": max(0, swap.sin - self.swap_in) >> 20,
            "pressure": memory_pressure(),
            "procs": {},
        }
        self.swap_in = swap.sin
        for name, process in list(self.procs.items()):
            try:
                with process.oneshot():
                    cpu, rss = process.cpu_percent(None), process.memory_info().rss
            except psutil.Error:
                out["procs"][name] = {"gone": True}
                del self.procs[name]
                continue
            footprint, pageins = darwin_usage(process.pid)
            stats = {"cpu_pct": cpu, "rss_mb": rss >> 20}
            if footprint is not None:
                stats["footprint_mb"] = footprint
            if pageins is not None:
                stats["pageins"] = max(0, pageins - self.pageins[name])
                self.pageins[name] = pageins
            out["procs"][name] = stats
        return out


def _local_port(url: str) -> int | None:
    parsed = urlparse(url)
    return parsed.port if parsed.hostname in LOCAL_HOSTS else None


async def local_servers(urls: dict[str, str]) -> dict[str, int]:
    """Process IDs listening behind local model-server URLs, keyed by role. Roles served by one
    process are joined ("asr+llm"); hosted URLs are skipped."""
    ports: dict[int, list[str]] = {}
    for role, url in urls.items():
        if port := _local_port(url):
            ports.setdefault(port, []).append(role)
    found = {}
    for port, roles in ports.items():
        try:
            lsof = await asyncio.create_subprocess_exec(
                "lsof",
                "-ti",
                f"tcp:{port}",
                "-sTCP:LISTEN",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError:
            continue
        try:
            out, _ = await asyncio.wait_for(lsof.communicate(), 3)
            found["+".join(roles)] = int(out.split()[0])
        except (TimeoutError, ValueError, IndexError):
            with suppress(ProcessLookupError):
                lsof.kill()
    return found


async def server_info(client: httpx.AsyncClient, url: str) -> dict:
    """Context limit and prompt-cache counters from a local mlx_vlm server; empty otherwise."""
    if not _local_port(url):
        return {}
    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    info: dict = {}
    with suppress(Exception):
        response = await client.get(base + "/health", timeout=2)
        if response.is_success and response.json().get("effective_context_limit"):
            info["context_limit"] = response.json()["effective_context_limit"]
    with suppress(Exception):
        response = await client.get(base + "/v1/cache/stats", timeout=2)
        if response.is_success:
            stats = response.json()
            keys = ("enabled", "exact_hits", "exact_stores", "lookups_hit", "lookups_miss")
            info["cache"] = {key: stats[key] for key in keys if key in stats}
    return info


def prune(directory: Path, days: int, now: float | None = None) -> int:
    """Delete records older than the retention period; returns how many were removed."""
    if not directory.is_dir():
        return 0
    cutoff = (now if now is not None else time.time()) - days * 86400
    removed = 0
    for path in directory.glob("*.jsonl"):
        with suppress(OSError):
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
    return removed
