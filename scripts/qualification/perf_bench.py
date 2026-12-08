"""Compare the search of v3 with the v2 baseline on the same image (reference §11.5, §31.6).

    uv run python scripts/qualification/perf_bench.py --mib 256 --repeat 3

Three synthetic images of the same size, all plain text:

- `no-hit`: the needle never occurs;
- `rare`: 16 occurrences spread over the image;
- `frequent`: one occurrence every 64 KiB.

Each measurement runs in a fresh process, so its peak RSS is its own: wall
time, CPU time, peak RSS, read syscalls and bytes (from `/proc/self/io` when
the OS has it), hits listed, final state and the latency of one preview.
v2 runs from `git archive <base>` (Linux only: v2 has no other backend).

The page cache is warm after the first repeat and nothing is purged: these
are warm-cache figures of this machine, not a universal throughput.
The report goes to stdout as JSON, then as a Markdown table.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
V2_BASE = "639d706"
NEEDLE = "RecoverPyBenchNeedle"
LINE = b"The quick brown fox jumps over the lazy dog, again and again.\n"
SETS = {"no-hit": None, "rare": 16, "frequent": "every 64 KiB"}
FREQUENT_STEP = 64 << 10
TIMEOUT = 1800.0


# ----------------------------------------------------------------- fixtures
def needle_offsets(size: int, hits: int | str | None) -> range:
    if hits is None:
        return range(0)
    step = FREQUENT_STEP if hits == "every 64 KiB" else size // int(hits)
    return range(step // 2 + 1, size - len(NEEDLE), step)


def make_image(path: Path, size: int, hits: int | str | None) -> None:
    """`size` bytes of text, with the needle at deterministic offsets (one
    per 4 KiB block at most, so both versions list each of them)."""
    chunk = (LINE * ((1 << 20) // len(LINE) + 1))[: 1 << 20]
    with path.open("xb") as handle:
        for _ in range(size >> 20):
            handle.write(chunk)
        for offset in needle_offsets(size, hits):
            handle.seek(offset)
            handle.write(NEEDLE.encode())


def io_counters() -> dict[str, int]:
    """Read syscalls and bytes of this process, where the OS exposes them."""
    try:
        text = Path("/proc/self/io").read_text()
    except OSError:
        return {}
    fields = dict(line.split(": ") for line in text.splitlines())
    return {"syscr": int(fields["syscr"]), "rchar": int(fields["rchar"])}


def peak_rss_mib() -> float:
    if sys.platform == "win32":
        return windows_peak_working_set() / (1 << 20)
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1 << 20) if sys.platform == "darwin" else peak / 1024


def windows_peak_working_set() -> int:
    """`PeakWorkingSetSize` of this process (PROCESS_MEMORY_COUNTERS)."""
    assert sys.platform == "win32"
    from ctypes import wintypes

    size_t = ctypes.c_size_t

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", size_t), ("WorkingSetSize", size_t),
                    ("QuotaPeakPagedPoolUsage", size_t), ("QuotaPagedPoolUsage", size_t),
                    ("QuotaPeakNonPagedPoolUsage", size_t), ("QuotaNonPagedPoolUsage", size_t),
                    ("PagefileUsage", size_t), ("PeakPagefileUsage", size_t)]

    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters),
                                      counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.PeakWorkingSetSize


def wait(condition: Callable[[], bool], timeout: float = TIMEOUT, step: float = 0.005) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError("the search did not finish")
        time.sleep(step)


# ------------------------------------------------------------------ v3 run
def run_v3(image: Path) -> dict[str, object]:
    from recoverpy.bootstrap import build_controller
    from recoverpy.lib.search.models import ScanState

    controller = build_controller(sys.platform)
    try:
        assert controller.open_image(str(image))
        wait(lambda: controller.poll().source is not None)
        before, started, cpu = io_counters(), time.perf_counter(), time.process_time()
        assert controller.start_search(NEEDLE)
        limits = 0

        def finished() -> bool:
            nonlocal limits
            run = controller.poll().run
            if run is not None and run.state is ScanState.PAUSED_LIMIT:
                limits += 1
                controller.resume()  # what a user does to keep searching
            return run is not None and run.state.terminal

        wait(finished)
        wall, cpu = time.perf_counter() - started, time.process_time() - cpu
        after = io_counters()
        run = controller.poll().run
        assert run is not None
        page = controller.page(0)
        latency = None
        if page is not None and page.rows:
            hit = page.rows[0]
            started = time.perf_counter()
            ticket = controller.request_preview(hit.block_index, hit)

            def loaded() -> bool:
                preview = controller.poll().preview
                return preview is not None and preview.ticket == ticket

            wait(loaded, step=0.0002)  # the poll period must not hide the latency
            latency = time.perf_counter() - started
        return {
            "wall_s": wall, "cpu_s": cpu, "state": run.state.value,
            "hits": run.counters.admitted, "limit_pauses": limits,
            "preview_ms": None if latency is None else latency * 1000,
            **{key: after[key] - before[key] for key in after},
        }
    finally:
        controller.shutdown()
        controller.wait_idle(30)


# ------------------------------------------------------------------ v2 run
def run_v2(image: Path) -> dict[str, object]:
    import asyncio
    import importlib

    # The v2 modules, from the extracted base (untyped for this checker).
    search: Any = importlib.import_module("recoverpy.lib.search.search_engine")
    reader: Any = importlib.import_module("recoverpy.lib.storage.byte_range_reader")
    read_block = reader.read_block
    engine = search.SearchEngine(str(image), NEEDLE)
    before, started, cpu = io_counters(), time.perf_counter(), time.process_time()
    asyncio.run(engine.start_search())
    threads = (engine._scan_thread, engine._convert_thread)
    wait(lambda: not any(thread is not None and thread.is_alive() for thread in threads))
    wall, cpu = time.perf_counter() - started, time.process_time() - cpu
    after = io_counters()
    first: int | None = None
    if not engine.formatted_results_queue.empty():
        first = engine.formatted_results_queue.get_nowait().inode
    latency = None
    if first is not None:
        started = time.perf_counter()
        read_block(str(image), engine.search_params.block_size, first)
        latency = time.perf_counter() - started
    progress = engine.search_progress
    return {
        "wall_s": wall, "cpu_s": cpu,
        "state": "failed" if progress.error_message else "completed",
        "hits": progress.result_count, "limit_pauses": 0,
        "preview_ms": None if latency is None else latency * 1000,
        **{key: after[key] - before[key] for key in after},
    }


def child(version: str, image: Path) -> int:
    result = run_v3(image) if version == "v3" else run_v2(image)
    result["peak_rss_mib"] = peak_rss_mib()
    print(json.dumps(result))
    return 0


# ------------------------------------------------------------------ parent
def extract_v2(folder: Path) -> Path:
    archive = subprocess.run(["git", "-C", REPO, "archive", V2_BASE, "recoverpy"],
                             check=True, capture_output=True).stdout
    with tarfile.open(fileobj=BytesIO(archive)) as tar:
        tar.extractall(folder, filter="data")
    return folder


def measure(version: str, image: Path, v2_root: Path | None) -> dict[str, object]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(v2_root if version == "v2" else REPO)
    done = subprocess.run(
        [sys.executable, "-X", "utf8", __file__, "--child", version, str(image)],
        check=True, capture_output=True, text=True, env=env, cwd=image.parent,
        timeout=TIMEOUT,
    )
    return json.loads(done.stdout.splitlines()[-1])


def summary(runs: list[dict[str, object]]) -> dict[str, object]:
    def numbers(key: str) -> list[float]:
        return [float(value) for run in runs if isinstance(value := run.get(key), int | float)]

    out: dict[str, object] = {"state": runs[-1]["state"], "hits": runs[-1]["hits"],
                              "limit_pauses": runs[-1]["limit_pauses"]}
    for key in ("wall_s", "cpu_s", "peak_rss_mib", "preview_ms", "syscr", "rchar"):
        values = numbers(key)
        if values:
            out[key] = statistics.median(values)
            out[key + "_spread"] = max(values) - min(values)
    return out


def table(size_mib: int, results: dict[str, dict[str, dict[str, object]]]) -> str:
    rows = [
        f"Image: {size_mib} MiB of text per set, warm page cache, median of the repeats.",
        "",
        ("| Set | Version | State | Hits | Wall (s) | CPU (s) | MiB/s | Peak RSS (MiB) "
         "| Read syscalls | Preview (ms) |"),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, versions in results.items():
        for version, row in versions.items():
            wall = float(row["wall_s"])  # type: ignore[arg-type]
            preview = row.get("preview_ms")
            rows.append(
                f"| {name} | {version} | {row['state']} | {row['hits']} | {wall:.2f} "
                f"| {float(row['cpu_s']):.2f} | {size_mib / wall:.0f} "  # type: ignore[arg-type]
                f"| {float(row['peak_rss_mib']):.0f} "  # type: ignore[arg-type]
                f"| {int(row['syscr']) if 'syscr' in row else 'n/a'} "  # type: ignore[arg-type]
                f"| {'n/a' if preview is None else f'{float(preview):.1f}'} |"  # type: ignore[arg-type]
            )
    return "\n".join(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare the search of v3 with v2.")
    parser.add_argument("--mib", type=int, default=256, help="image size per set")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--no-v2", action="store_true", help="measure v3 only")
    parser.add_argument("--markdown", type=Path, help="also append the table to this file")
    parser.add_argument("--child", nargs=2, metavar=("VERSION", "IMAGE"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        return child(args.child[0], Path(args.child[1]))
    with_v2 = not args.no_v2 and sys.platform.startswith("linux")
    wrong: list[str] = []
    results: dict[str, dict[str, dict[str, object]]] = {}
    with tempfile.TemporaryDirectory(prefix="recoverpy-perf-") as folder:
        work = Path(folder)
        v2_root = extract_v2(work / "v2") if with_v2 else None
        for name, hits in SETS.items():
            image = work / f"{name}.img"
            make_image(image, args.mib << 20, hits)
            versions = ("v3", "v2") if with_v2 else ("v3",)
            results[name] = {
                version: summary([measure(version, image, v2_root) for _ in range(args.repeat)])
                for version in versions
            }
            image.unlink()
            expected = len(needle_offsets(args.mib << 20, hits))
            wrong += [f"{name} {version}: {row['state']}, {row['hits']} hits, expected {expected}"
                      for version, row in results[name].items()
                      if row["state"] != "completed" or row["hits"] != expected]
    print(json.dumps({"platform": sys.platform, "python": sys.version.split()[0],
                      "mib": args.mib, "repeat": args.repeat, "results": results}, indent=2))
    report = table(args.mib, results)
    print(report)
    if args.markdown is not None:
        with args.markdown.open("a", encoding="utf-8") as handle:
            handle.write(f"### Search performance ({sys.platform})\n\n{report}\n")
    for problem in wrong:
        print(f"WRONG RESULT: {problem}", file=sys.stderr)
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
