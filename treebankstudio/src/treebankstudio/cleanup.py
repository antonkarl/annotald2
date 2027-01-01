"""Find and delete temporary files that nothing needs any more.

DuckDB deletes its spill files when a query ends or the connection closes,
and Python deletes a TemporaryDirectory when the block ends. A process that
is killed (by the OOM killer, a memory cap, kill -9, a crash of WSL) cannot
do either, and its files stay: once 80 GB of spill files next to an index,
and fuzz indexes with their spill in /tmp, which in WSL is RAM.

Only files that are certainly unused are deleted. Most carry the process id
of their creator in their name; they are left if that process still runs,
or if it might be the same process (it started before the file was last
written, so a process id used again by another program does not keep them
forever). What is looked at:

- DuckDB spill files, `duckdb_temp_<pid>_*`, in an index's own spill folder
  (`<index>.duckdb.tmp/`, DuckDB's default), and in the server's spill
  folders;
- the server's spill folders, `<spill root>/w<server pid>-*`;
- our temporary folders, `tbs-<pid>-*` (tests/fuzz.py), in the system's
  temporary folder and in `<index dir>/.tmp/`;
- half-built indexes, `*.tmp.duckdb` (+ `.wal`): no process id in the name,
  so they are deleted only when no process has them open and they have not
  changed for an hour; for a week if they are large (LARGE), since the
  build of a large corpus goes on where it was broken off
  (indexer.build_index).

Nothing here stops or slows a running query: a pass only lists a few
folders and, for half-built indexes, the open files of the user's processes.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

DUCKDB_TEMP = re.compile(r"^duckdb_temp_(\d+)_")
OURS = re.compile(r"^tbs-(\d+)-")
WORKER = re.compile(r"^w(\d+)-")
HALF_BUILT_AGE = 3600          # seconds without change before a half-built index counts as abandoned
LARGE = 100_000_000            # bytes: half-built indexes of this size are kept longer
LARGE_AGE = 7 * 24 * 3600


def _boot_time() -> float | None:
    try:
        for line in open("/proc/stat"):
            if line.startswith("btime "):
                return float(line.split()[1])
    except OSError:
        pass
    return None


_BOOT = _boot_time()
_HZ = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def _started(pid: int) -> float | None:
    """When a process started (seconds since the epoch), if known."""
    if _BOOT is None:
        return None
    try:
        stat = open(f"/proc/{pid}/stat").read()
        ticks = int(stat.rsplit(")", 1)[1].split()[19])
        return _BOOT + ticks / _HZ
    except (OSError, ValueError, IndexError):
        return None


def windows_running(pid: int) -> bool:
    """Windows: is process `pid` running? (os.kill(pid, 0) cannot ask
    there: signal 0 is CTRL_C_EVENT, sent to that process group.) A process
    we may not open, as another user's, counts as running."""
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h = kernel32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5             # ERROR_ACCESS_DENIED: it exists
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
            return True
        return code.value == 259                        # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(h)


def in_use(pid: int, path: Path) -> bool:
    """Could the process `pid` have made `path` (still be using it)?"""
    if pid == os.getpid():
        return True
    if sys.platform == "win32":
        # no /proc there to tell when it started, so a running process
        # with that number counts as the maker
        return windows_running(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass                    # runs, as another user
    except OSError:
        return True
    started = _started(pid)
    if started is None:
        return True
    try:
        changed = path.stat().st_mtime
    except OSError:
        return False
    # a process that started after the file last changed did not make it:
    # the number was used again (a few seconds' leeway for clock rounding)
    return started <= changed + 5


def _open_files() -> set[str]:
    """Paths open in any process we may look at."""
    out = set()
    for p in Path("/proc").glob("[0-9]*/fd"):
        try:
            for fd in p.iterdir():
                try:
                    out.add(os.readlink(fd))
                except OSError:
                    pass
        except OSError:
            pass
    return out


def _size(p: Path) -> int:
    try:
        if p.is_dir() and not p.is_symlink():
            return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
        return p.stat().st_size
    except OSError:
        return 0


def _listdir(d: Path) -> list[Path]:
    try:
        return list(d.iterdir())
    except OSError:
        return []


def _duckdb_files(d: Path) -> list[Path]:
    """Spill files of processes that are gone, in one folder."""
    out = []
    for f in _listdir(d):
        m = DUCKDB_TEMP.match(f.name)
        if m and f.is_file() and not in_use(int(m[1]), f):
            out.append(f)
    return out


def _by_pid(d: Path, pattern: re.Pattern) -> list[Path]:
    out = []
    for f in _listdir(d):
        m = pattern.match(f.name)
        if m and f.is_dir() and not in_use(int(m[1]), f):
            out.append(f)
    return out


def leftovers(index_dir: str | Path | None = None, spill_root: str | Path | None = None,
              system_temp: bool = True) -> list[Path]:
    """What can be deleted. index_dir: the folder of the indexes; spill_root:
    the server's spill folder (default <index_dir>/.spill or TBS_TEMP_DIR);
    system_temp: also our folders in the system's temporary folder."""
    found: list[Path] = []
    if index_dir is not None:
        index_dir = Path(index_dir)
        for d in _listdir(index_dir):
            if d.name.endswith(".duckdb.tmp") and d.is_dir():     # DuckDB's default spill folder
                files = _duckdb_files(d)
                rest = [f for f in _listdir(d) if f not in files]
                found += files if rest else [d]        # all stale: the whole folder
        half = [f for f in _listdir(index_dir)
                if f.name.endswith((".tmp.duckdb", ".tmp.duckdb.wal")) and f.is_file()]
        if half:
            open_now = _open_files()
            now = time.time()
            for f in half:
                try:
                    # the write-ahead log stays or goes with its index
                    index = f.with_name(f.name.removesuffix(".wal"))
                    st = [x.stat() for x in (index, f) if x.exists()]
                    large = max(x.st_size for x in st) >= LARGE
                    old = now - max(x.st_mtime for x in st) > (LARGE_AGE if large else HALF_BUILT_AGE)
                except (OSError, ValueError):        # gone meanwhile
                    continue
                if old and str(f.resolve()) not in open_now:
                    found.append(f)
        found += _by_pid(index_dir / ".tmp", OURS)
        if spill_root is None:
            spill_root = os.environ.get("TBS_TEMP_DIR") or index_dir / ".spill"
    if spill_root is not None:
        spill_root = Path(spill_root)
        gone = _by_pid(spill_root, WORKER)
        found += gone
        for d in _listdir(spill_root):          # live servers: files of workers that died
            if d.is_dir() and d not in gone:
                found += _duckdb_files(d)
    if system_temp:
        found += _by_pid(Path(tempfile.gettempdir()), OURS)
    return found


def remove(paths: list[Path]) -> int:
    """Delete them; returns the bytes freed (as far as known)."""
    freed = 0
    for p in paths:
        n = _size(p)
        try:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            else:
                p.unlink()
            freed += n
        except FileNotFoundError:
            pass
        except OSError:
            pass
    return freed


def sweep(index_dir=None, spill_root=None, system_temp=True, log=None) -> int:
    """Find and delete; `log(message)` is told what went. Returns bytes freed.
    Never raises: a failed pass is tried again the next time."""
    try:
        found = leftovers(index_dir, spill_root, system_temp)
        if not found:
            return 0
        sizes = [(p, _size(p)) for p in found]
        freed = remove(found)
        if log:
            for p, n in sizes:
                if not p.exists():
                    log(f"removed leftover {p} ({human(n)})")
        return freed
    except Exception as e:          # cleaning must never take anything else down
        if log:
            log(f"cleanup failed: {type(e).__name__}: {e}")
        return 0


def human(n: int) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return str(n)


def scratch_dir(index_dir: str | Path | None = None) -> tempfile.TemporaryDirectory:
    """A temporary folder that `sweep` recognises (tbs-<pid>-...) if the
    process is killed before it can delete it. With index_dir it is made in
    <index_dir>/.tmp (on disk; /tmp is RAM in WSL)."""
    parent = None
    if index_dir is not None:
        parent = Path(index_dir) / ".tmp"
        parent.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=f"tbs-{os.getpid()}-", dir=parent)
