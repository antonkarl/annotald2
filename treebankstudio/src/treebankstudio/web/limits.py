"""What one query may use. The public server's limits are for a computer that
many share (serve's options); a user's own server follows the computer it runs
on: what a search in the terminal could do, the page can too, and what is left
are the bounds that keep a mistaken query from making the computer unusable."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

PUBLIC = {"timeout": 120.0, "worker_memory": "2GB", "heavy_memory": "2GB", "heavy_spill": "10GB", "max_results": 1_000_000}
LOCAL_TIMEOUT = 3600.0         # seconds; the page has a Stop button


def total_memory() -> int | None:
    """Bytes of memory the computer has; None if the system does not say."""
    try:
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in ("total", "free", "page_total", "page_free",
                                                            "virtual_total", "virtual_free", "extended")]
            status = Status()
            status.length = ctypes.sizeof(status)
            return status.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        return None


def most_results() -> int:
    """As many results as this computer can collect: 12-28 bytes each when
    done, about 100 for a moment before that, so a third of the memory."""
    return max((total_memory() or 8 * 10**9) // 300, 10_000_000)


def local(spill: Path) -> dict:
    """For the user's own server: 40% of the memory for a large query (at
    least the 2 GB of the public server) and a sixteenth, 1-2 GB, for each of
    the four other processes that read an index, since each keeps what it has
    read of a large one; half of the free disk but at most 100 GB for what does
    not fit in the memory; and most_results()."""
    memory = total_memory() or 8 * 10**9
    while not spill.exists() and spill != spill.parent:
        spill = spill.parent
    try:
        disk = min(shutil.disk_usage(spill).free // 2, 100 * 10**9)
    except OSError:
        disk = 10 * 10**9
    return {"timeout": LOCAL_TIMEOUT, "heavy_memory": f"{max(memory * 2 // 5, 2 * 10**9) // 10**6}MB",
            "worker_memory": f"{min(max(memory // 16, 10**9), 2 * 10**9) // 10**6}MB",
            "heavy_spill": f"{max(disk // 10**6, 1)}MB", "max_results": most_results()}


def fill(args, defaults: dict) -> None:
    """The defaults, for the options of `serve` that were not given."""
    for name, value in defaults.items():
        if getattr(args, name) is None:
            setattr(args, name, value)
