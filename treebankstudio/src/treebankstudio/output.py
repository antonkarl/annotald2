"""Writing what `tbs query` found: in pieces, with a question before a very
large file, and under another name until the file is whole.

The number of results is known before the first line is written, so the size
and the time can be estimated from a few of them (estimate). Nothing here may
make a script wait for ever: a question is asked only if someone seems to be at
the terminal, and without an answer the work goes on (ask_soon)."""
from __future__ import annotations

import contextlib
import os
import shutil
import stat
import sys
import threading
import time
from heapq import nsmallest
from pathlib import Path
from random import Random

from . import treeout
from .engine import about_time
from .errors import UserError, os_message

ASK_FROM = 500_000_000       # bytes: a larger file is asked about
LOOK_FROM = 100_000          # results: fewer are only looked at if the disk is nearly full
MOST_PER_RESULT = 50_000     # bytes: that is, if it has less room than this per result
ANSWER_TIME = 60             # seconds: with no answer it goes on
BLOCKS, BLOCK = 20, 25       # results whose size is measured: 20 times 25 next to each other

WHAT = {"anchors": "anchors as trees", "trees": "whole trees", "treematches": "a whole tree per result",
        "tsv": "a table", "keys": "file, tree and anchor"}


def size_text(n: float) -> str:
    if n < 1e6:
        return f"{max(1, round(n / 1e3))} kB"
    return f"{n / 1e6:.0f} MB" if n < 995e6 else f"{n / 1e9:.1f} GB" if n < 9.95e9 else f"{n / 1e9:.0f} GB"


def someone_there() -> bool:
    """Whether there is someone to ask: not in a pipe, a scheduled job or a
    job in the background (which reading from the terminal would stop)."""
    try:
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            return False
        return not hasattr(os, "tcgetpgrp") or os.tcgetpgrp(sys.stdin.fileno()) == os.getpgrp()
    except (AttributeError, ValueError, OSError):         # no stdin, or a closed one
        return False


def ask_soon(question: str, seconds: float | None = None) -> bool:
    """Yes is the default, also when nobody answers: a script started from a
    terminal looks like someone sitting there. The end of the input is no."""
    seconds = ANSWER_TIME if seconds is None else seconds
    print(f"{question} [Y/n] (goes on by itself after {seconds:.0f} s) ", end="", file=sys.stderr, flush=True)
    got: list[bytes] = []
    fd = sys.stdin.fileno()

    def read():
        # not sys.stdin.readline(): a thread left waiting in it would hold
        # its lock when the program ends
        with contextlib.suppress(OSError):
            got.append(os.read(fd, 1000))
    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(seconds)
    if not got:
        print(file=sys.stderr)
        return True
    if not got[0]:
        print(file=sys.stderr)
        return False
    return got[0].decode(errors="replace").strip().lower() in ("", "y", "yes")


# -- the results in pieces -------------------------------------------------------

def pieces(rs, fmt: str, query_text: str = "", query_file: str | None = None, legacy: bool = False,
           source: dict | None = None, drawn_from: int | None = None):
    """The output as (results written so far, text)."""
    n = len(rs)
    if fmt in treeout.FORMATS:
        yield 0, treeout.header(rs, fmt, query_text, query_file, legacy, source, drawn_from)
        parts, step = treeout.entries(rs, fmt, source), treeout.CHUNK
    elif fmt == "keys":
        parts, step = rs.iter_keys(), rs.CHUNK
        yield 0, next(parts)
    elif n:
        parts, step = rs.iter_tsv(), rs.CHUNK
        yield 0, next(parts)
    else:                        # as ever: no results, no table
        return
    for i, piece in enumerate(parts, 1):
        yield min(i * step, n), piece


def part_of(rs, keep):
    """The same result set with only some of its rows."""
    return type(rs)(rs.corpus, rs.query, rs.plans, rs.results.select(keep), rs.dialect, None)


def _bytes(rs, fmt: str, source: dict | None) -> int:
    """How many bytes the rows take, without the header and footer."""
    if fmt in treeout.FORMATS:
        parts = treeout.entries(rs, fmt, source, with_footer=False)
    else:
        parts = rs.iter_keys() if fmt == "keys" else rs.iter_tsv()
        next(parts)
    return sum(len(p.encode("utf-8")) for p in parts)


def spread(n: int) -> list[int]:
    """The numbers of some of ``n`` results: BLOCKS times BLOCK next to each
    other, from the first to the last; all of them if they are few."""
    if n <= BLOCKS * BLOCK:
        return list(range(n))
    step = (n - BLOCK) / (BLOCKS - 1)
    return sorted({i for b in range(BLOCKS) for i in range(round(b * step), round(b * step) + BLOCK)})


def _size(rs, fmt: str, source: dict | None = None) -> float:
    keep = spread(len(rs))
    return _bytes(part_of(rs, keep), fmt, source) * len(rs) / max(len(keep), 1)


def estimate(rs, fmt: str, source: dict | None = None) -> tuple[float, float]:
    """About how many bytes the output will have and how many seconds it
    takes to write."""
    n, size = len(rs), _size(rs, fmt, source)
    chunk = treeout.CHUNK if fmt in treeout.FORMATS else rs.CHUNK
    # a chunk costs something of its own (looking up its nodes) and something per result
    few, many = 100, min(chunk, 5_000, n // 2)
    if many <= few:
        return size, 0.0
    took = []
    for k in (few, few, many):               # the first only to get the file read
        t = time.perf_counter()
        _bytes(part_of(rs, range(n // 2, n // 2 + k)), fmt, source)
        took.append(time.perf_counter() - t)
    each = max(took[2] - took[1], 0.0) / (many - few)
    return size, n * each + (n / chunk) * max(took[1] - few * each, 0.0)


def free_space(path: str | None) -> int | None:
    """How much room there is where the output goes: at ``path``, or the file
    stdout goes to; None if it goes to no file."""
    try:
        if path:
            return shutil.disk_usage(_target(path).parent).free
        st = os.fstat(sys.stdout.fileno())
        if stat.S_ISREG(st.st_mode) and hasattr(os, "fstatvfs"):
            v = os.fstatvfs(sys.stdout.fileno())
            return v.f_bavail * v.f_frsize
    except (OSError, ValueError, AttributeError):
        pass
    return None


def go_ahead(rs, fmt: str, path: str | None, yes: bool = False, quiet: bool = False,
             source: dict | None = None) -> bool:
    """Whether to write the output: asks if it is very large. UserError if the
    disk has no room for it."""
    n, free = len(rs), free_space(path)
    if fmt not in WHAT or n < LOOK_FROM and (free is None or free > n * MOST_PER_RESULT):
        return True
    size, seconds = estimate(rs, fmt, source)
    if free is not None and 1.1 * size > free:          # the estimate can be a few percent low
        raise UserError(f"{n:,} results: the file needs about {size_text(size)} ({WHAT[fmt]}), and the disk "
                        f"has {size_text(free)} free. Nothing was written. -f summary gives the counts, "
                        "--sample 500 a random sample")
    if size < ASK_FROM:
        return True
    lines = [f"{n:,} results. The file will be about {size_text(size)} ({WHAT[fmt]}) and take about "
             f"{about_time(seconds)} to write."]
    if fmt in treeout.FORMATS:
        lines.append(f"A table (-f tsv) would be about {size_text(_size(rs, 'tsv'))}.")
    lines.append("Smaller: the counts (-f summary), or a random sample (--sample 500).")
    if not yes and someone_there():
        return ask_soon("\n".join(lines) + "\nWrite it?")
    if not quiet:
        print("\n".join(f"note: {x}" for x in lines[:1]), file=sys.stderr)
    return True


def sample(rs, count: int):
    """``count`` results drawn at random, in the order of the corpus. The same
    ones each time, and those of a smaller sample are in a larger one."""
    if count >= len(rs):
        return rs
    number = Random(0).random
    return part_of(rs, sorted(i for _, i in nsmallest(count, ((number(), i) for i in range(len(rs))))))


# -- the file --------------------------------------------------------------------

def _target(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()             # a link stays: what it points to is written


@contextlib.contextmanager
def whole_file(path: str | Path):
    """A name to write to, which becomes ``path`` once everything is written:
    a file that was broken off never looks finished, and the old one stays until
    then. A device or a pipe is written to directly."""
    out = _target(path)
    if out.exists() and not out.is_file():
        yield out
        return
    part = out.with_name(out.name + ".part")
    try:
        yield part
        if out.exists():
            with contextlib.suppress(OSError):
                shutil.copymode(out, part)
    except BaseException:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        raise
    try:
        os.replace(part, out)
    except OSError as e:                     # Windows: the old file is open in a program
        raise UserError(f"cannot write to {path} ({os_message(e)}); the results are in {part}") from None


class Progress:
    """'writing 45%, about 2 min left' on stderr, from the second second on."""

    def __init__(self, total: int, show: bool, what: str = "writing "):
        self.total, self.show, self.what, self.width = total, show, what, 0
        self.more = ""                  # what else to say after the time
        self.start = time.monotonic()

    def __call__(self, done: float):
        took = time.monotonic() - self.start
        if not self.show or not self.total or took < 1:
            return
        share = done / self.total
        text = f"{self.what}{100 * share:5.1f}%"
        if share > 0.02 and took > 3 and took * (1 - share) / share > 5:
            text += f", about {about_time(took * (1 - share) / share)} left"
        text += self.more
        print("\r" + text.ljust(self.width), end="", file=sys.stderr, flush=True)
        self.width = len(text)

    def end(self):
        if self.width:
            print("\r" + " " * self.width + "\r", end="", file=sys.stderr, flush=True)
            self.width = 0


def write(rs, fmt: str, out, show: bool = False, **what) -> None:
    """The results to an open text file, with progress if ``show``."""
    progress = Progress(len(rs), show)
    try:
        for done, piece in pieces(rs, fmt, **what):
            out.write(piece)
            progress(done)
    finally:
        progress.end()


# -- the summary ------------------------------------------------------------------

def summary_lines(rs, by: str | None = None) -> tuple[str, list[str], list[list[str]], list[str]]:
    """(attribute, columns, rows, the total): the counts per value of an
    attribute, as on the web page. The columns of a coding variable are its
    values, 'ov:1', 'ov:0'."""
    from .summary import STATS, summarize
    attrs = [a for a in rs.corpus.text_attributes if a not in STATS]
    if by is None:
        by = next((a for a in ("century", "period", "decade", "year") if a in attrs), None)
    elif by not in attrs:
        raise UserError(f"--by {by}: the corpus has no such attribute; it has: {', '.join(attrs) or 'none'}")
    s = summarize(rs, by)
    codes = [(v, val) for v, values in s["coding"].items() for val in values]
    header = [by or "group", "texts", "words", "trees", "trees_with_results", "results", "per_1000_words"]
    header += [f"{v}:{val}" for v, val in codes]

    def per_1000(results, words):
        return f"{1000 * results / words:.2f}" if words else ""
    rows, total = [], [0] * (len(header) - 1)
    for g in s["groups"]:
        counts = [g["texts"], g["words"], g["trees"], g["result_trees"], g["results"]]
        of_codes = [g["codes"][v][val] for v, val in codes]
        rows.append([str(g["group"]), *map(str, counts), per_1000(g["results"], g["words"]), *map(str, of_codes)])
        total = [a + b for a, b in zip(total, [*counts, 0, *of_codes])]
    total[0] = len(s["texts"])               # a text can be in several groups (letters of several years)
    return by or "", header, rows, ["total", *map(str, total[:5]), per_1000(total[4], total[1]), *map(str, total[6:])]


def summary_text(header, rows, total, aligned: bool) -> str:
    """A table with tabs for other programs; for reading on the screen, in
    columns and with the total."""
    if not aligned:
        return "".join("\t".join(r) + "\n" for r in [header, *rows])
    table = [header, *rows, total]
    widths = [max(len(r[i]) for r in table) for i in range(len(header))]
    return "".join("  ".join(c.rjust(w) if i else c.ljust(w) for i, (c, w) in enumerate(zip(r, widths))).rstrip() + "\n"
                   for r in table)
