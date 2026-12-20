"""The per-user local server:
what `tbs serve --local` adds to the web application.

- **Token.** The server listens on 127.0.0.1 only, but other users of the
  same computer could reach that too, so every request carries a token:
  the header ``X-TBS-Token`` (command line, Annotald) or a cookie, which
  the browser gets by opening ``/?token=...`` once (the command
  `treebankstudio` opens that address). Without it: 403.
- **Staying alive.** The server stops by itself when, for ``idle``
  seconds, it has had no requests and no running query; open pages send a
  heartbeat every minute.
- **Endpoints** (all under /api/local/): ``hello`` (version, pid, start
  time, corpora, running queries), ``stop``, ``heartbeat``, ``corpora``
  and ``reindex`` (the Corpora page, /corpora).

Annotald's leases (attach/detach) and the sync of saved files were set
aside with the live indexes on the branch live-index.
"""
from __future__ import annotations

import hmac
import os
import threading
import time
from dataclasses import dataclass, field

from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

COOKIE = "tbs_token"


@dataclass
class LocalSession:
    token: str
    version: str
    idle: float = 1800.0                   # seconds
    port: int = 0
    on_stop: object = None                 # called (once) to stop the server
    started: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    lock: object = field(default_factory=threading.Lock)
    stopping: bool = False
    why: str = ""                          # why it stopped (logged, and in last-stop.json)

    @property
    def cookie(self) -> str:
        # per port: cookies are per host, and two users' servers share 127.0.0.1
        return f"{COOKIE}_{self.port}"

    def touch(self):
        self.last_activity = time.time()

    def valid(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(token.encode("utf-8", "surrogatepass"), self.token.encode())

    def stop(self, why: str = "asked"):
        with self.lock:
            if self.stopping:
                return
            self.stopping = True
            self.why = why
        if self.on_stop:
            self.on_stop()

    def idle_for(self, active_jobs: int) -> float:
        """Seconds the server has been unused (0 while in use)."""
        if active_jobs:
            return 0.0
        return time.time() - self.last_activity

    def watch(self, active_jobs, every: float = 15.0) -> threading.Thread:
        """Stop the server once it has been unused for ``idle`` seconds."""
        def loop():
            while not self.stopping:
                time.sleep(min(every, max(0.2, self.idle / 4)))
                n = active_jobs()
                if n:
                    self.touch()
                elif self.idle_for(n) >= self.idle:
                    print(f"unused for {self.idle / 60:.0f} minutes: stopping", flush=True)
                    self.stop(f"unused for {self.idle / 60:g} minutes")
                    return
        t = threading.Thread(target=loop, name="idle-watch", daemon=True)
        t.start()
        return t


def middleware(session: LocalSession):
    """Every request needs the token (header or cookie); '/?token=...' sets
    the cookie. Any request counts as use."""
    async def check(request: Request, call_next):
        q = request.query_params.get("token")
        if q is not None and session.valid(q) and request.method == "GET":
            # drop the token from the address, keep it in a cookie
            rest = [(k, v) for k, v in request.query_params.multi_items() if k != "token"]
            url = request.url.path + ("?" + "&".join(f"{k}={v}" for k, v in rest) if rest else "")
            r = RedirectResponse(url, status_code=303)
            r.set_cookie(session.cookie, session.token, httponly=True, samesite="lax",
                         path="/")
            session.touch()
            return r
        if not (session.valid(request.headers.get("x-tbs-token"))
                or session.valid(request.cookies.get(session.cookie))):
            return Response("This Treebank Studio belongs to the user who started it. "
                            "Open it with the command: treebankstudio\n",
                            status_code=403, media_type="text/plain")
        session.touch()
        return await call_next(request)
    return check


def corpus_states(corpora: dict) -> list[dict]:
    """Every corpus of the user's, with the state of its index, for the
    Corpora page: "current"; not loaded, with the kind of problem
    (errors.IndexProblem): "old" (built by an older version: rebuild),
    "damaged", "newer", "unreadable", "busy"; "missing" (no index: rebuild), "gone" (its folder is
    no longer there), "fixed" (an index with no folder of files behind
    it)."""
    from pathlib import Path

    from .. import indexfiles, local
    reg = local.registry()
    cur = indexfiles.current(local.index_dir())
    out = []
    for cid in sorted(set(reg) | set(cur)):
        e, path, c = reg.get(cid), cur.get(cid), corpora.get(cid)
        row = {"id": cid, "name": c.info.get("name", cid) if c else cid,
               "folder": e["folder"] if e else None, "index": path.name if path else None,
               "megabytes": round(path.stat().st_size / 1e6, 1) if path and path.exists() else None}
        if c is not None:
            row.update(trees=c.info.get("trees"), files=c.info.get("files"),
                       built=c.info.get("built"))
        if e is None:
            row["state"] = "fixed"
        elif not Path(e["folder"]).is_dir():
            row["state"] = "gone"
        elif path is None:
            row["state"] = "missing"
        elif c is None:
            problem = local.index_problem(path)
            row["state"] = problem.kind if problem else "old"
        else:
            row["state"] = "current"
        out.append(row)
    return out


def routes(session: LocalSession, corpora: dict, active_jobs, refresh=None) -> list[Route]:
    async def hello(request):
        return JSONResponse({"app": "treebankstudio", "version": session.version, "pid": os.getpid(),
                             "port": session.port,
                             "started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(session.started)),
                             "idle_minutes": session.idle / 60,
                             "corpora": sorted(corpora),
                             "active_jobs": active_jobs()})

    async def stop(request):
        # answered first; the server stops a moment later. "why": who asked
        # (treebankstudio stop, a newer version replacing it), for the log
        try:
            why = str((await request.json()).get("why") or "")[:200]
        except Exception:
            why = ""
        why = why or "asked"
        print(f"stopping: {why}", flush=True)
        threading.Timer(0.2, session.stop, args=(why,)).start()
        return JSONResponse({"stopping": True})

    async def heartbeat(request):
        return JSONResponse({"ok": True})

    async def corpora_list(request):
        from starlette.concurrency import run_in_threadpool
        if refresh is not None:
            await run_in_threadpool(refresh)
        return JSONResponse({"corpora": await run_in_threadpool(corpus_states, corpora)})

    async def reindex(request):
        """{"corpus": id}: rebuild (after the files changed, or an index of
        an older version); the old index is searched until the new one is
        ready."""
        from starlette.concurrency import run_in_threadpool

        from .. import local
        from ..errors import UserError
        try:
            cid = str((await request.json()).get("corpus") or "")
        except Exception:
            cid = ""
        if not cid:
            return JSONResponse({"error": "give 'corpus'"}, status_code=400)
        try:
            info = await run_in_threadpool(lambda: local.reindex(cid, quiet=True))
        except UserError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except Exception as e:
            return JSONResponse({"error": f"{type(e).__name__}: {e}"}, status_code=400)
        if refresh is not None:
            await run_in_threadpool(refresh, True)
        return JSONResponse({"corpus": cid, "trees": info["trees"], "files": info["files"],
                             "seconds": info["seconds"]})

    async def page(request):
        from starlette.responses import FileResponse
        from pathlib import Path
        return FileResponse(Path(__file__).parent / "static" / "corpora.html",
                            headers={"Cache-Control": "no-cache"})

    return [
        Route("/corpora", page),
        Route("/api/local/corpora", corpora_list),
        Route("/api/local/reindex", reindex, methods=["POST"]),
        Route("/api/local/hello", hello),
        Route("/api/local/stop", stop, methods=["POST"]),
        Route("/api/local/heartbeat", heartbeat, methods=["POST"]),
    ]
