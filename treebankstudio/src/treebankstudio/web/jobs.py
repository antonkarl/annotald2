"""Query jobs for the web interface.

A job runs in a worker process (workers.py): the server stays responsive,
several users can query at once, and a query that runs too long, is
cancelled, or crashes is killed without affecting anything else. The web
process keeps the finished results for paging, the summary and the TSV.

Limits for a public server: a visitor is a browser (a random key the page keeps, sent as
X-TBS-Client) on a network (an IPv4 address, or an IPv6 /64). Per visitor:
queries at a time and per minute, as a person uses the site. Per network,
much more, so that a class or a workshop behind one address works, while one
address cannot flood the server: a script that sends no key counts as a
single visitor; one that invents keys meets the network's limits. A free
quick worker goes to the waiting network that has used the least worker time
lately (decaying, with its running queries counted), and within a network to
its visitors in turn: a network that sends many or slow queries waits for
itself, and the others' quick queries go ahead. While other networks are
active, the network using most of the worker time may hold at most all but
one quick worker, so that the others never wait for its slow queries. Also: a maximum queue, a maximum number of
results per query, and expiry of finished jobs.

Two lanes: every query
starts in the quick lane. One still running after `heavy_after` seconds is
a large query: it moves to the heavy lane, which has fewer workers, higher
memory and disk limits, a lower CPU priority and the full timeout, so that
large queries never hold up quick ones. If a heavy worker is free, the query
is promoted where it runs (nothing is lost); if not, it is stopped and queued
for the heavy lane, where it starts again. It may first go on in the quick
lane up to `quick_max` seconds, in case the heavy lane frees up, but only
while no quick query waits for a worker and one quick worker stays free. A
query whose progress shows that it will be done within `quick_max` is not a
large one, only a slow one on a busy server: it stays, whoever waits, since
starting it again later would cost everyone more. A
query that runs out of memory or disk in the quick lane is also queued for
the heavy lane. One large query per visitor and `net_heavy` per network at a
time, and at most `max_heavy_queue` waiting.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ..engine import Corpus, ResultSet
from ..pacql import DEFAULT, LEGACY
from .workers import Control, WorkerPool


class LimitExceeded(Exception):
    """Too many queries from one client, or the server is full (HTTP 429)."""


@dataclass
class Job:
    id: str
    corpus_id: str
    query: str
    legacy: bool
    state: str = "queued"           # queued, running, done, error, cancelled
    progress: float = 0.0
    left: float | None = None       # of a long query: seconds it still takes, and
    expected: int | None = None     # the number of results, both estimated (engine.Estimate)
    error: str | None = None
    error_line: int | None = None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    result: ResultSet | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    client: str = ""            # network (address or IPv6 /64), kept in memory only, for the limits
    browser: str = ""           # the page's random key, kept in memory only, for the limits
    visitor: str = ""           # daily hash, for the statistics
    lane: str = "quick"         # quick, heavy
    position: int = 0           # place in the heavy lane's queue (1 = next)
    restarted: bool = False     # stopped in the quick lane and run again in the heavy lane
    overtime: bool = False      # a large query going on in the quick lane
    base: str | None = None     # local server: the folder 'define: FILE' is read from
    notice: str | None = None   # display.query_notice, worked out once when done
    packed: bytes | None = None         # display.packed, for the processes that show results
    not_shown: set = field(default_factory=set)     # what took too long to show
    # the corpus as it was when the job was submitted: on a local server an
    # index may be rebuilt and swapped in meanwhile,
    # and the job's results belong to the index it ran on
    corpus: Corpus | None = None

    def status(self) -> dict:
        end = self.finished or time.time()
        return {
            "id": self.id, "corpus": self.corpus_id, "state": self.state,
            "progress": round(self.progress, 1),
            "left": round(self.left) if self.left is not None and self.state == "running" else None,
            "expected": self.expected if self.state == "running" else None,
            "seconds": round(end - self.started, 2) if self.started else 0.0,
            "error": self.error, "error_line": self.error_line,
            "total": len(self.result) if self.result is not None else None,
            "coding": self.result.query.columns if self.result is not None else [],
            "lane": self.lane, "position": self.position if self.state == "queued" else 0,
        }


MEMORY_MESSAGE = ("The query needed more memory than the server can give one query, and was "
                  "stopped. This happens when a query compares very many pairs of nodes, for "
                  "example with broad label patterns such as .* on both sides of precedes or "
                  "ccommands. Try narrower label patterns, or fewer nodes under 'meta: node'.")


class JobManager:
    def __init__(self, corpora: dict[str, Corpus], max_running: int = 2,
                 timeout: float | None = 120, keep: int = 1000, max_query_chars: int = 20_000,
                 max_results: int = 1_000_000, per_minute: int = 30, per_client: int = 2,
                 max_queue: int = 200, ttl: float = 3600, worker_settings: dict | None = None,
                 keep_rows: int = 20_000_000, net_per_minute: int = 600, net_concurrent: int = 40,
                 net_heavy: int = 3, usage_halflife: float = 60.0,
                 usage=None, heavy_workers: int = 0, heavy_after: float = 2.0,
                 quick_max: float = 10.0, max_heavy_queue: int = 10, local: bool = False):
        self.corpora = corpora
        self.local = local              # the user's own computer, not a server for many
        self.timeout = timeout
        self.keep, self.ttl, self.keep_rows = keep, ttl, keep_rows
        self.max_query_chars = max_query_chars
        self.max_results = max_results
        self.per_minute, self.per_client, self.max_queue = per_minute, per_client, max_queue
        self.net_per_minute, self.net_concurrent, self.net_heavy = net_per_minute, net_concurrent, net_heavy
        self.usage = usage
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self.recent: dict[tuple, deque] = defaultdict(deque)     # (network, browser) -> submit times
        self.net_recent: dict[str, deque] = defaultdict(deque)   # network -> submit times
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        # quick queries waiting, in turn by network, then by browser
        self.waiting: OrderedDict[str, OrderedDict[str, deque]] = OrderedDict()
        self.closed = False
        # worker time used per network: (seconds, when), halving every usage_halflife
        self.net_usage: dict[str, tuple[float, float]] = {}
        self.usage_halflife = usage_halflife
        self.net_running: dict[str, int] = defaultdict(int)     # quick slots held per network
        self.heavy_usage: dict[str, tuple[float, float]] = {}   # the same for the heavy lane
        settings = dict(worker_settings or {})
        self.workers = WorkerPool(max_running, settings)        # the quick lane
        self.heavy_workers = heavy_workers
        self.quick_workers = max_running
        self.heavy_after, self.quick_max = heavy_after, quick_max
        self.max_heavy_queue = max_heavy_queue
        self.heavy_active = 0                   # heavy slots in use (promoted or restarted)
        self.heavy_waiting: deque[Job] = deque()
        self.heavy = (WorkerPool(heavy_workers, {**settings, "start_heavy": True, "single_use": True, "warm": None})
                      if heavy_workers else None)
        # Runner threads take waiting quick queries in turn, each once it holds
        # a quick slot (one per quick worker), so that the turn is decided when
        # a worker is free. A promoted query gives its slot back and keeps its
        # thread: one more thread per heavy slot.
        self.quick_slots = threading.Semaphore(max_running)
        self.runners = [threading.Thread(target=self._runner, daemon=True, name=f"query-{i}")
                        for i in range(max_running + heavy_workers)]
        for t in self.runners:
            t.start()
        self.heavy_pool = (ThreadPoolExecutor(max_workers=heavy_workers, thread_name_prefix="heavy")
                           if heavy_workers else None)

    def _check_limits(self, client: str, browser: str):
        now = time.monotonic()
        active = [j for j in self.jobs.values() if j.state in ("queued", "running")]
        # the heavy lane has its own limit (max_heavy_queue)
        if sum(1 for j in active if j.lane == "quick") >= self.max_queue:
            raise LimitExceeded("The server is busy; please try again in a minute.")
        if not client:
            return
        net_times, times = self.net_recent[client], self.recent[(client, browser)]
        for ts in (net_times, times):
            while ts and now - ts[0] > 60:
                ts.popleft()
        if (sum(1 for j in active if j.client == client) >= self.net_concurrent
                or len(net_times) >= self.net_per_minute):
            raise LimitExceeded("Very many queries are coming from your network at the moment; "
                                "please try again in a minute.")
        if sum(1 for j in active if j.client == client and j.browser == browser) >= self.per_client:
            raise LimitExceeded(f"At most {self.per_client} queries at a time; "
                                "wait for one to finish or cancel it.")
        if len(times) >= self.per_minute:
            raise LimitExceeded(f"At most {self.per_minute} queries per minute; please wait a moment.")
        times.append(now)
        net_times.append(now)
        if len(self.recent) > 10_000:           # forget visitors idle for a minute
            for k in [k for k, ts in self.recent.items() if not ts or now - ts[-1] > 60]:
                del self.recent[k]
            for k in [k for k, ts in self.net_recent.items() if not ts or now - ts[-1] > 60]:
                del self.net_recent[k]

    def submit(self, corpus_id: str, query: str, legacy: bool = False,
               client: str = "", visitor: str = "", browser: str = "", base: str | None = None) -> Job:
        if corpus_id not in self.corpora:
            raise KeyError(corpus_id)
        if len(query) > self.max_query_chars:
            raise ValueError(f"query longer than {self.max_query_chars} characters")
        job = Job(uuid.uuid4().hex, corpus_id, query, legacy, client=client, visitor=visitor,
                  browser=browser, corpus=self.corpora[corpus_id], base=base)
        with self.lock:
            self._trim()
            self._check_limits(client, browser)
            self.jobs[job.id] = job
            self.waiting.setdefault(client, OrderedDict()).setdefault(browser, deque()).append(job)
            self.cond.notify_all()
        return job

    def _used(self, net: str, now: float, usage: dict | None = None) -> float:
        seconds, when = (self.net_usage if usage is None else usage).get(net, (0.0, now))
        return seconds * 0.5 ** ((now - when) / self.usage_halflife)

    def _charge(self, job: Job, seconds: float, usage: dict | None = None):
        """Count a query's worker time against its network (under the lock)."""
        usage = self.net_usage if usage is None else usage
        now = time.monotonic()
        usage[job.client] = (self._used(job.client, now, usage) + seconds, now)
        if len(usage) > 10_000:
            for k in [k for k in usage if self._used(k, now, usage) < 0.01]:
                del usage[k]

    def _take(self) -> Job | None:
        """The next waiting quick query: from the network that has used the
        least worker time lately (its running quick queries counted so far;
        equal ones in turn), and within it its browsers in turn (under the
        lock)."""
        now, wall = time.monotonic(), time.time()
        running: dict[str, float] = defaultdict(float)
        for j in self.jobs.values():
            if j.state == "running" and j.lane == "quick" and j.started:
                running[j.client] += wall - j.started
        while self.waiting:
            used = {n: self._used(n, now) + running[n]
                    for n in set(self.waiting) | set(self.net_usage) | set(running)}
            hog = max(used, key=used.get)
            others_active = any(k != hog and ts and now - ts[-1] < 60 for k, ts in self.net_recent.items())
            if not (self.quick_workers >= 2 and others_active and used[hog] > 0.5 * sum(used.values())):
                hog = None
            candidates = [n for n in self.waiting
                          if n != hog or self.net_running[n] < self.quick_workers - 1]
            if not candidates:
                return None         # this worker stays free for the other networks
            net = min(candidates, key=lambda n: used[n])
            browsers = self.waiting[net]
            self.waiting.move_to_end(net)
            b, jobs = next(iter(browsers.items()))
            browsers.move_to_end(b)
            job = jobs.popleft()
            if not jobs:
                del browsers[b]
            if not browsers:
                del self.waiting[net]
            if job.state == "queued" and not job.cancel.is_set():
                self.net_running[net] += 1
                return job
        return None

    def _free_slot(self, job: Job, slot: list):
        """A quick query leaves its quick slot (under the lock)."""
        if slot[0]:
            slot[0] = False
            self.quick_slots.release()
            self.net_running[job.client] -= 1
            if self.net_running[job.client] <= 0:
                del self.net_running[job.client]
            self.cond.notify_all()

    def _runner(self):
        while True:
            self.quick_slots.acquire()
            with self.cond:
                job = None
                while not self.closed and (job := self._take()) is None:
                    self.cond.wait()
            if job is None:                     # closed
                self.quick_slots.release()
                return
            slot = [True]
            try:
                self._run(job, slot)
            except Exception:                   # never lose a runner
                pass
            finally:
                with self.lock:
                    self._free_slot(job, slot)

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            return self.jobs.get(job_id)

    def cancel(self, job_id: str) -> Job | None:
        job = self.get(job_id)
        if job and job.state in ("queued", "running"):
            job.cancel.set()
            with self.lock:
                if job.state == "queued":
                    job.state, job.finished = "cancelled", time.time()
                    if job in self.heavy_waiting:
                        self.heavy_waiting.remove(job)
                        self._number_waiting()
        return job

    def _trim(self):
        """Drop finished jobs that are too old, then the oldest beyond 'keep'
        jobs or 'keep_rows' result rows in all (12-16 bytes a row: 20M rows
        is about 0.3 GB); never running ones."""
        now = time.time()
        for jid in [jid for jid, j in self.jobs.items()
                    if j.finished and now - j.finished > self.ttl]:
            del self.jobs[jid]
        rows = sum(len(j.result) for j in self.jobs.values() if j.result is not None)
        while len(self.jobs) > self.keep or rows > self.keep_rows:
            for jid, j in self.jobs.items():
                if j.state not in ("queued", "running"):
                    rows -= len(j.result) if j.result is not None else 0
                    del self.jobs[jid]
                    break
            else:
                return

    # -- the two lanes ----------------------------------------------------------

    def _task(self, job: Job):
        corpus = job.corpus or self.corpora[job.corpus_id]
        return ("query", (str(corpus.path), job.query, job.legacy, self.timeout, self.max_results,
                          job.base))

    def _heavy_of(self, job: Job) -> tuple[int, int]:
        """Other large queries waiting or running: this visitor's, this network's."""
        mine = net = 0
        for j in self.jobs.values():
            if j is not job and j.lane == "heavy" and j.state in ("queued", "running") \
                    and j.client == job.client:
                net += 1
                mine += j.browser == job.browser
        return mine, net

    @staticmethod
    def _time_left(job: Job, seconds: float) -> float | None:
        """How long a query in the quick lane still takes at its pace so far;
        None before it has any progress. It has progress only once it runs
        slice by slice, after a first try in one piece (Corpus.run)."""
        if not job.progress:
            return None
        return max(seconds - Corpus.FIRST_TRY, 0.0) * (100 - job.progress) / job.progress

    def _decider(self, job: Job, slot: list):
        def decide(seconds: float):
            if seconds < self.heavy_after:
                return None
            with self.lock:
                mine, net = self._heavy_of(job)
                if (self.heavy_active < self.heavy_workers and not self.heavy_waiting
                        and not mine and (not job.client or net < self.net_heavy)):
                    self.heavy_active += 1
                    job.lane, job.overtime = "heavy", False
                    self._free_slot(job, slot)  # the pool puts a fresh quick worker in its place
                    return "promote"
                left = self._time_left(job, seconds)
                if left is not None and left <= max(self.quick_max - seconds, 1.0):
                    job.overtime = True
                    return None
                # going on in the quick lane must not hold up quick queries
                waiting = any(j.state == "queued" and j.lane == "quick" for j in self.jobs.values())
                over = sum(1 for j in self.jobs.values() if j is not job and j.overtime
                           and j.state == "running" and j.lane == "quick")
                if seconds >= self.quick_max or waiting or over + 1 >= self.quick_workers:
                    job.overtime = False
                    return "stop"
                job.overtime = True
                return None
        return decide

    def _heavy_order(self) -> list[Job]:
        """Waiting large queries in the order they will run: networks that
        have used the heavy lane least lately first, then by arrival; the
        running large queries count for their networks (under the lock)."""
        now, wall = time.monotonic(), time.time()
        running: dict[str, float] = defaultdict(float)
        for j in self.jobs.values():
            if j.state == "running" and j.lane == "heavy" and j.started:
                running[j.client] += wall - j.started
        arrival = {id(j): i for i, j in enumerate(self.heavy_waiting)}
        return sorted(self.heavy_waiting, key=lambda j: (
            self._used(j.client, now, self.heavy_usage) + running[j.client], arrival[id(j)]))

    def _number_waiting(self):
        for i, j in enumerate(self._heavy_order(), 1):
            j.position = i

    def _dispatch(self):
        """Start waiting large queries on free heavy slots (under the lock)."""
        while self.heavy_active < self.heavy_workers and self.heavy_waiting:
            job = self._heavy_order()[0]
            self.heavy_waiting.remove(job)
            if job.cancel.is_set():
                continue
            self.heavy_active += 1
            self.heavy_pool.submit(self._run_heavy, job)
        self._number_waiting()

    def _to_heavy(self, job: Job) -> str | None:
        """Queue a query stopped in the quick lane for the heavy lane; an
        error message if that is not possible."""
        with self.lock:
            if job.cancel.is_set():
                return "cancelled"
            mine, net = self._heavy_of(job)
            if mine:
                return ("This is a large query, and you already have one waiting or running; "
                        "large queries run one at a time per visitor. Wait for the other one to "
                        "finish, or cancel it, and run this one again.")
            if job.client and net >= self.net_heavy:
                return ("This is a large query, and several large queries from your network are "
                        "already waiting or running; please run it again when one has finished.")
            if len(self.heavy_waiting) >= self.max_heavy_queue:
                return ("This is a large query, and too many large queries are waiting for the "
                        "server; please try again in a few minutes.")
            job.lane, job.state, job.progress, job.restarted = "heavy", "queued", 0.0, True
            job.left = job.expected = None
            job.overtime = False
            self.heavy_waiting.append(job)
            self._dispatch()
        return None

    def _started(self, job: Job):
        def on_start():
            job.state, job.started, job.position = "running", time.time(), 0
        return on_start

    def _progress(self, job: Job):
        return lambda p: setattr(job, "progress", p)

    def _estimate(self, job: Job):
        def on_estimate(left: float, results: int):
            job.left, job.expected = left, results
        return on_estimate

    def _run(self, job: Job, slot: list | None = None):
        """A query in the quick lane; slot: [True] while it holds a quick slot."""
        if job.cancel.is_set():
            return
        slot = slot if slot is not None else [False]
        control = Control(self._decider(job, slot)) if self.heavy_workers else None
        t0 = time.monotonic()
        try:
            answer = self.workers.run(self._task(job), self.timeout, job.cancel,
                                      on_progress=self._progress(job), control=control,
                                      on_start=self._started(job), on_estimate=self._estimate(job))
        except Exception as e:  # report, never kill the job thread
            answer = ("error", f"{type(e).__name__}: {e}")
        finally:
            with self.lock:
                # the quick lane's time (a promoted query's later time is in
                # the heavy lane, which has its own limits)
                self._charge(job, min(time.monotonic() - t0, self.heavy_after)
                             if control is not None and control.promoted else time.monotonic() - t0)
                if control is not None and control.promoted:
                    self._charge(job, max(0.0, time.monotonic() - t0 - self.heavy_after), self.heavy_usage)
                    self.heavy_active -= 1
                    self._dispatch()
        moved = answer == ("killed", "moved") or (
            self.heavy_workers and not (control and control.promoted)
            and (answer[0] == "memory" or answer == ("killed", "oom")))
        if moved:
            problem = self._to_heavy(job)
            if problem is None:
                return
            answer = ("killed", "cancelled") if problem == "cancelled" else ("refused", problem)
        self._finish(job, answer)

    def _run_heavy(self, job: Job):
        """A large query restarted in the heavy lane."""
        try:
            if job.cancel.is_set():
                return
            t0 = time.monotonic()
            try:
                answer = self.heavy.run(self._task(job), self.timeout, job.cancel,
                                        on_progress=self._progress(job), on_start=self._started(job),
                                        on_estimate=self._estimate(job))
            except Exception as e:
                answer = ("error", f"{type(e).__name__}: {e}")
            with self.lock:
                self._charge(job, time.monotonic() - t0, self.heavy_usage)
            self._finish(job, answer)
        finally:
            with self.lock:
                self.heavy_active -= 1
                self._dispatch()

    def _finish(self, job: Job, answer):
        corpus = job.corpus or self.corpora[job.corpus_id]
        try:
            kind = answer[0]
            if kind == "ok":
                _, query, plans, results, sql = answer
                # only the rows are kept; what is shown of them is read from
                # the index page by page (ResultSet.details)
                job.result = ResultSet(corpus, query, plans, results, LEGACY if job.legacy else DEFAULT, sql)
                job.state, job.progress = "done", 100.0
            elif kind == "query_error":
                job.state, job.error, job.error_line = "error", answer[1], answer[2]
            elif kind == "too_many":
                job.state, job.error = "error", answer[1][:1].upper() + answer[1][1:] + "."
            elif kind == "memory" or answer == ("killed", "oom"):
                job.state = "error"
                job.error = MEMORY_MESSAGE.replace("the server", "this computer") if self.local else MEMORY_MESSAGE
            elif kind in ("refused", "too_broad"):
                job.state, job.error = "error", answer[1]
            elif kind == "timeout" or answer == ("killed", "timeout"):
                job.state = "cancelled"
                job.error = (f"The query was stopped after {self.timeout:.0f} s. Try narrower label "
                             "patterns, or fewer nodes under 'meta: node'.")
            elif answer == ("killed", "cancelled"):
                job.state, job.error = "cancelled", "cancelled"
            elif answer == ("killed", "crashed"):
                job.state, job.error = "error", "The query failed (the worker process stopped)."
            else:
                job.state, job.error = "error", str(answer[1]) if len(answer) > 1 else "error"
        except Exception as e:  # report, never kill the job thread
            job.state, job.error = "error", f"{type(e).__name__}: {e}"
        finally:
            job.finished = time.time()
            if self.usage:
                self.usage.query(job.corpus_id, job.state, job.finished - (job.started or job.created),
                                 len(job.result) if job.result is not None else None,
                                 job.visitor, None if job.state == "done" else (job.error or "")[:80],
                                 lane=job.lane, restarted=job.restarted)

    def warm(self, corpus_id: str) -> bool:
        """Prepare a corpus in every quick worker ahead of its first query
        (workers.py, "Warm workers"); not in the heavy lane, whose workers
        serve one query each."""
        if corpus_id not in self.corpora:
            raise KeyError(corpus_id)
        return self.workers.warm(str(self.corpora[corpus_id].path))

    def health(self) -> dict:
        with self.lock:
            active = sum(1 for j in self.jobs.values() if j.state in ("queued", "running"))
            h = {"status": "ok" if self.workers.alive() > 0 else "degraded",
                 "workers": self.workers.alive(), "active_jobs": active,
                 "workers_replaced": self.workers.killed}
            if self.heavy:
                h.update(heavy_workers=self.heavy_workers, heavy_running=self.heavy_active,
                         heavy_waiting=len(self.heavy_waiting))
        return h

    def shutdown(self):
        for j in list(self.jobs.values()):
            j.cancel.set()
        with self.cond:
            self.closed = True
            self.cond.notify_all()
        for t in self.runners:
            t.join(timeout=10)
        if self.heavy_pool:
            self.heavy_pool.shutdown(wait=True, cancel_futures=True)
        self.workers.shutdown()
        if self.heavy:
            self.heavy.shutdown()
