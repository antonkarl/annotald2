"""Query worker processes.

Queries run in separate processes so that nothing a query does can stall or
crash the web server: a worker that exceeds its time limit (including inside
Python's regular-expression matching, which cannot be interrupted) or is
cancelled is killed and replaced by a fresh one. Workers are started with
'spawn' (no inherited DuckDB connections), keep their corpora open between
queries, and return plain data (the parsed query, the plans and the result
rows as arrays, engine.Results); the web process builds the ResultSet for
display from that.

Resources: each worker has
a DuckDB memory limit, a cap on what it may spill to disk, and a spill
directory of its own, which is deleted when the worker is retired (a killed
worker cannot clean up after itself). A worker can be switched to its
'heavy' settings while a query runs (WorkerPool.run, `control`): higher
limits, a lower CPU priority, and first in line for the kernel's OOM killer.
Such a worker is retired after that query, since its priority cannot be
raised again without privileges.

Warm workers: a worker opens a corpus and loads its word, text-word and
lemma lists the first time a query needs them, which made the first query on
a corpus 0.1-0.4 s slower in each worker.
WorkerPool.warm(path) has every worker do that ahead of time, in a thread of
its own: the page asks for it when it shows a corpus (POST /api/warm). A
worker started later (a replacement) prepares the same corpora at start
(settings 'warm'). A query that arrives meanwhile runs at once and shares
the corpus with the warm-up. Not every corpus at start: the lists cost 5-70
MB per corpus and worker, about 290 MB for all eleven open corpora.

Kept awake: on a virtual server, memory that nothing has used for hours is
slow to get again, and the first query after a long pause took up to 3 s
instead of 0.1. WorkerPool.wake(path, query) has every worker run a small
typical query in the thread for messages, unless it is busy or ran something
within WAKE_AFTER seconds; the public server asks for it every few minutes
(server.py, WAKE_EVERY). A worker started later runs it at start. A visitor's
query that arrives meanwhile stops it.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import pickle
import queue
import shutil
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .. import cleanup

# a worker needs a moment to be killed and replaced; after that it is usable
SPAWN = mp.get_context("spawn")
WAKE_AFTER = 120        # seconds without a query after which a worker is woken when asked
WAKE_TIMEOUT = 10       # seconds a waking query may take


def _set_oom_score(adj: int | None):
    """Make the kernel's OOM killer pick this process before the web server
    (raising the value needs no privileges)."""
    if adj is None:
        return
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write(str(int(adj)))
    except OSError:
        pass


def _lower_priority(nice: int | None):
    """Lower the CPU priority of every thread of this process (on Linux a
    thread's priority is its own; DuckDB's threads exist after the first
    query, and threads started later inherit from their creator)."""
    if not nice or not hasattr(os, "getpriority"):    # Windows has neither call
        return
    try:
        tids = [int(t) for t in os.listdir("/proc/self/task")]
    except OSError:
        tids = [0]
    for tid in tids:
        try:
            cur = os.getpriority(os.PRIO_PROCESS, tid)
            if cur < nice:
                os.setpriority(os.PRIO_PROCESS, tid, nice)
        except OSError:
            pass


def _worker_main(conn, settings: dict, control):
    signal.signal(signal.SIGINT, signal.SIG_IGN)     # Ctrl+C is the server's business
    import duckdb

    from ..engine import Corpus, QueryCancelled, TooBroad, TooManyResults
    from ..pacql import DEFAULT, LEGACY, PacqlError, local_definitions

    corpora: dict[str, Corpus] = {}
    lock = threading.Lock()
    hs = settings.get("heavy") or {}
    limits = {"memory_limit": settings.get("memory_limit"), "max_temp": settings.get("max_temp")}
    _set_oom_score(settings.get("oom_score_adj"))

    def go_heavy():
        _set_oom_score(hs.get("oom_score_adj"))
        _lower_priority(hs.get("nice"))
        with lock:
            limits.update(memory_limit=hs.get("memory_limit") or limits["memory_limit"],
                          max_temp=hs.get("max_temp") or limits["max_temp"])
            for c in corpora.values():
                c.set_limits(limits["memory_limit"], limits["max_temp"])

    stamps: dict[str, tuple] = {}

    def open_corpus(path):
        # a rebuilt index on a local server is a new file name (a new
        # generation, indexfiles.py), opened like any other; a file changed
        # under the same name is opened afresh too, as far as DuckDB allows
        # (it serves an open file's old contents while any connection to it
        # is open). The old connection is left to the garbage collector,
        # since the warm-up thread may still be using it
        try:
            st = os.stat(path)
            stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        with lock:
            c = corpora.get(path)
            if c is None or (stamp is not None and stamps.get(path) != stamp):
                c = corpora[path] = Corpus(path, threads=settings.get("threads"),
                                           temp_dir=settings.get("temp_dir"), **limits)
                stamps[path] = stamp
        return c

    def warm(path):
        try:
            open_corpus(path).warm()
        except Exception:       # a corpus that cannot be opened fails its own queries
            pass

    # for waking: whether a query runs now, when the last one ended, the
    # waking query's stop signal, and how many there have been (for tests)
    busy = threading.Event()
    stop_waking = threading.Event()
    activity = {"last": None, "woken": 0}

    def wake(path, query):
        last = activity["last"]
        if busy.is_set() or last is not None and time.monotonic() - last < WAKE_AFTER:
            return
        stop_waking.clear()
        if busy.is_set():       # a query came just now, before the signal was cleared
            return
        try:
            open_corpus(path).run(query, timeout=WAKE_TIMEOUT, cancel=stop_waking)
        except Exception:       # stopped, or not a query for this corpus: nobody waits for it
            pass
        activity["last"] = time.monotonic()
        activity["woken"] += 1

    # messages from the pool besides tasks, on a pipe of their own read by a
    # thread: ("heavy",) switches to the heavy settings while a query runs,
    # ("warm", path) prepares a corpus, ("wake", path, query) runs a small
    # query after a pause. A pipe, not a multiprocessing Event
    # and SimpleQueue as before: those are named semaphores
    # (files in /dev/shm on Linux) that were left behind, with a
    # "leaked semaphore objects" warning, when a server ended abruptly; a
    # pipe is closed with the process however it ends, on every system
    def listen():
        for path in settings.get("warm") or ():
            warm(path)
        if settings.get("wake"):
            wake(*settings["wake"])
        while True:
            try:
                msg = control.recv()
            except (EOFError, OSError):
                return
            if msg[0] == "heavy":
                go_heavy()
            elif msg[0] == "warm":
                warm(msg[1])
            elif msg[0] == "wake":
                wake(*msg[1:])

    if settings.get("start_heavy"):     # started for the heavy lane
        go_heavy()
    threading.Thread(target=listen, daemon=True, name="control").start()
    lookups = ThreadPoolExecutor(max_workers=2, thread_name_prefix="lookup")      # starts threads when used
    conn.send(("ready",))       # started: the pool starts a query's clock after this

    while True:
        try:
            kind, payload = conn.recv()
        except (EOFError, OSError):
            return
        if kind in ("query", "show"):       # a waking query makes way
            busy.set()
            stop_waking.set()
        try:
            if kind == "query":
                path, query, legacy, timeout, max_results, base = payload
                c = open_corpus(path)
                # base: the local server's 'define: FILE' folder (None on the website,
                # which reads no files)
                defs = local_definitions(base) if base else None
                rs = c.run(query, LEGACY if legacy else DEFAULT, timeout=timeout, max_results=max_results,
                           define_files=defs,
                           on_progress=lambda p: conn.send(("progress", p)),
                           on_estimate=lambda e: conn.send(("estimate", e.left, e.results)))
                # the rows travel as a few arrays (engine.Results), not as objects
                conn.send(("ok", rs.query, rs.plans, rs.results, rs.sql))
            elif kind == "show":                      # something of a query's results
                from .display import show
                path, what, packed, results, legacy, args = payload
                query, plans = pickle.loads(packed)
                try:
                    conn.send(("ok", show(open_corpus(path), what, query, plans, results, legacy, args, lookups)))
                except ValueError as e:
                    conn.send(("bad", str(e)))
            elif kind == "read":                      # how a query is read, while it is typed
                from ..reading import read_query
                conn.send(("ok", read_query(*payload)))
            elif kind == "sleep":                     # for tests
                time.sleep(payload)
                conn.send(("ok",))
            elif kind == "crash":                     # for tests
                os._exit(1)
            elif kind == "oom":                       # for tests: as the kernel's OOM killer
                os.kill(os.getpid(), signal.SIGKILL)
            elif kind == "limits":                    # for tests: after `payload` seconds
                time.sleep(payload or 0)
                with lock:
                    try:
                        adj = int(open("/proc/self/oom_score_adj").read())
                    except OSError:
                        adj = None
                    conn.send(("ok", dict(limits),
                               os.getpriority(os.PRIO_PROCESS, 0) if hasattr(os, "getpriority") else None, adj,
                               settings.get("temp_dir")))
            elif kind == "warmed":                    # for tests: corpora open, lists loaded
                with lock:
                    conn.send(("ok", {p: c._words is not None and c._lemmas is not None
                                      for p, c in corpora.items()}))
            elif kind == "woken":                     # for tests: how often
                conn.send(("ok", activity["woken"]))
            elif kind == "ping":
                conn.send(("pong",))
            else:
                conn.send(("error", f"unknown task {kind!r}"))
        except PacqlError as e:
            conn.send(("query_error", str(e), e.line))
        except TooBroad as e:
            conn.send(("too_broad", str(e)))
        except TooManyResults as e:
            conn.send(("too_many", str(e)))
        except QueryCancelled as e:
            conn.send(("timeout", str(e)))
        except (MemoryError, duckdb.OutOfMemoryException) as e:
            # DuckDB's memory limit, or its cap on spilling to disk
            conn.send(("memory", str(e).split("\n")[0][:200]))
        except Exception as e:          # report; the worker lives on
            conn.send(("error", f"{type(e).__name__}: {e}"))
        finally:
            if busy.is_set():
                activity["last"] = time.monotonic()
                busy.clear()


@dataclass
class _Worker:
    process: mp.Process
    conn: object
    control: object                  # pipe to the worker: ("heavy",), ("warm", path), ("wake", path, query)
    temp_dir: Path | None = None
    promoted: bool = False
    ready: bool = False              # has said ("ready",): started, its imports done
    send_lock: object = field(default_factory=threading.Lock)

    def tell(self, *msg) -> bool:
        """Send a control message; False if the worker is gone."""
        try:
            with self.send_lock:
                self.control.send(msg)
            return True
        except (OSError, EOFError, ValueError):
            return False


@dataclass
class Control:
    """For WorkerPool.run: `decide(seconds)` is asked every 50 ms while the
    task runs and answers None (go on), "promote" (switch the worker to its
    heavy settings, once; the pool starts a replacement at once and retires
    the promoted worker afterwards) or "stop" (kill it: ('killed', 'moved'))."""
    decide: object
    promoted: bool = field(default=False)


class WorkerPool:
    """A fixed number of worker processes; run() hands a task to an idle one
    and waits for its answer, killing it on timeout or cancellation.

    settings: memory_limit, max_temp, threads, oom_score_adj (DuckDB's
    limits and the worker's OOM priority); heavy: the same keys plus nice,
    for a worker switched to the heavy lane; start_heavy: start every worker
    with its heavy settings; single_use: a fresh worker for every task;
    temp_root: under it each worker gets its own spill directory, deleted
    when the worker is retired; warm: index paths every worker prepares as
    soon as it starts (module docstring; more with warm())."""

    def __init__(self, size: int = 2, settings: dict | None = None, grace: float = 5.0):
        self.size = size
        self.settings = dict(settings or {})
        self.grace = grace          # extra seconds before a hard kill
        self.idle: queue.Queue[_Worker] = queue.Queue()
        self.lock = threading.Lock()
        self.workers: list[_Worker] = []
        self.killed = 0
        self.closed = False
        self.serial = 0
        self.warmed: list[str] = list(self.settings.get("warm") or [])
        self.waking: tuple[str, str] | None = None      # what wake() was last asked
        root = self.settings.get("temp_root")
        self.temp_root = Path(root) if root else None
        if self.temp_root:
            # DuckDB creates a worker's own spill folder but not the folders
            # above it: without this a query that had to spill failed at once
            # ('Failed to create directory "index/.spill/w..."'; found with a
            # local server, whose default index/.spill had never been made; the server's is made by setup-server.sh)
            self.temp_root.mkdir(parents=True, exist_ok=True)
            self._clean_stale()
        for _ in range(size):
            self.idle.put(self._spawn())

    def _clean_stale(self):
        """Spill directories left by servers that are no longer running (a
        server killed with SIGKILL cannot clean up), and spill files of
        workers that died (cleanup.py)."""
        cleanup.sweep(spill_root=self.temp_root, system_temp=False)

    def _spawn(self) -> _Worker:
        parent, child = SPAWN.Pipe()
        listen_end, control = SPAWN.Pipe(duplex=False)
        settings = dict(self.settings)
        temp_dir = None
        if self.temp_root:
            with self.lock:
                self.serial += 1
                n = self.serial
            temp_dir = self.temp_root / f"w{os.getpid()}-{id(self) % 10000}-{n}"
            settings["temp_dir"] = str(temp_dir)
        with self.lock:
            settings["warm"] = list(self.warmed)
            settings["wake"] = self.waking
        p = SPAWN.Process(target=_worker_main, args=(child, settings, listen_end), daemon=True)
        p.start()
        child.close()
        listen_end.close()
        w = _Worker(p, parent, control, temp_dir)
        with self.lock:
            self.workers.append(w)
        return w

    def warm(self, path: str) -> bool:
        """Have every worker open the corpus at `path` and load its lists
        ahead of a query (module docstring); workers started later do it at
        start. False if that was asked before."""
        with self.lock:
            if path in self.warmed or self.closed:
                return False
            self.warmed.append(path)
            workers = list(self.workers)
        for w in workers:
            w.tell("warm", path)    # False: a worker that just died; its replacement warms at start
        return True

    def wake(self, path: str, query: str):
        """Have every worker that has been idle for a while run a small query
        (module docstring); workers started later do it at start."""
        with self.lock:
            if self.closed:
                return
            self.waking = (path, query)
            workers = list(self.workers)
        for w in workers:
            w.tell("wake", path, query)

    def _retire(self, w: _Worker, count: bool = True):
        try:
            w.process.kill()
        except Exception:
            pass
        w.process.join(timeout=5)
        for c in (w.conn, w.control):
            try:
                c.close()
            except Exception:
                pass
        if w.temp_dir is not None:
            shutil.rmtree(w.temp_dir, ignore_errors=True)
        with self.lock:
            if w in self.workers:
                self.workers.remove(w)
        if count:
            self.killed += 1

    def alive(self) -> int:
        with self.lock:
            return sum(1 for w in self.workers if w.process.is_alive() and not w.promoted)

    def _died(self, w: _Worker) -> tuple:
        """A worker that stopped by itself: killed by the kernel (SIGKILL,
        normally the OOM killer when memory runs out) or crashed."""
        w.process.join(timeout=1)
        # Windows has no SIGKILL: a worker that dies there is "crashed"
        sigkill = getattr(signal, "SIGKILL", None)
        return ("killed", "oom" if sigkill is not None and w.process.exitcode == -sigkill else "crashed")

    def _wait_ready(self, w: _Worker, cancel: threading.Event | None) -> bool:
        """Wait until the worker has started (its ("ready",)); False if it
        died first. Returns at once when the query is cancelled meanwhile."""
        while not w.ready:
            if w.conn.poll(0.05):
                try:
                    msg = w.conn.recv()
                except (EOFError, OSError):
                    return False
                if msg and msg[0] == "ready":
                    w.ready = True
            elif not w.process.is_alive():
                return False
            elif cancel is not None and cancel.is_set():
                return True
        return True

    def run(self, task, timeout: float | None, cancel: threading.Event | None = None,
            on_progress=None, control: Control | None = None, on_start=None, on_estimate=None):
        """Run a task; returns the worker's answer, or ('killed', reason)
        with reason timeout, cancelled, crashed, oom or moved. ('progress',
        percent) messages on the way go to on_progress, ('estimate', seconds
        left, results) to on_estimate; on_start() is called
        once a worker has been found."""
        w = self.idle.get()
        for tries in range(3):
            # a worker that is still starting is waited for before the
            # query's clock starts: starting one (a new Python process,
            # importing DuckDB) took longer than heavy_after in the tests on
            # Windows, so a quick query sent to a new worker counted as slow
            if w.process.is_alive() and self._wait_ready(w, cancel):
                break
            self._retire(w)                    # died while idle or while starting
            if tries == 2:
                if not self.closed:
                    self.idle.put(self._spawn())
                return ("killed", "crashed")
            w = self._spawn()
        if cancel is not None and cancel.is_set():     # cancelled while waiting for a worker
            self.idle.put(w)
            return ("killed", "cancelled")
        if on_start:
            on_start()
        start = time.monotonic()
        deadline = None if timeout is None else start + timeout + self.grace
        replace = False         # retire w afterwards and put a fresh worker in its place
        try:
            w.conn.send(task)
            while True:
                if w.conn.poll(0.05):
                    try:
                        answer = w.conn.recv()
                    except (EOFError, OSError):
                        answer = self._died(w)
                        replace = True
                    if answer[0] == "progress":
                        if on_progress:
                            on_progress(answer[1])
                        continue
                    if answer[0] == "estimate":
                        if on_estimate:
                            on_estimate(*answer[1:])
                        continue
                    return answer
                if not w.process.is_alive():
                    replace = True
                    return self._died(w)
                stop = "cancelled" if cancel is not None and cancel.is_set() else (
                    "timeout" if deadline is not None and time.monotonic() > deadline else None)
                if stop is None and control is not None and not control.promoted:
                    act = control.decide(time.monotonic() - start)
                    if act == "promote" and not control.promoted:
                        control.promoted = w.promoted = True
                        w.tell("heavy")
                        if not self.closed:              # keep the pool at full strength
                            self.idle.put(self._spawn())
                    elif act == "stop":
                        stop = "moved"
                if stop:
                    replace = True
                    return ("killed", stop)
        finally:
            if w.promoted:
                self._retire(w, count=False)            # its replacement is already there
            elif self.settings.get("single_use") and not replace:
                # a large query leaves the worker holding memory it does not
                # give back (measured: 0.8 GB while idle): use a fresh one
                self._retire(w, count=False)
                if not self.closed:
                    self.idle.put(self._spawn())
            elif replace:
                self._retire(w)
                if not self.closed:
                    self.idle.put(self._spawn())
            elif not self.closed:
                self.idle.put(w)

    def shutdown(self):
        self.closed = True
        with self.lock:
            workers = list(self.workers)
        for w in workers:
            self._retire(w, count=False)
