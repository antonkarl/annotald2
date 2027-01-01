"""HTTP server for the Treebank Studio web interface.

    tbs serve --index-dir index --open

Serves the single-page interface (static/) and a small JSON API:

    GET  /api/corpora                    available corpora
    GET  /api/examples                   example queries
    POST /api/warm                       {"corpus"}: prepare it for a first query
    POST /api/read                       {"query", "corpus"}: how the query is read
                                         (roles of its words, plain words)
    POST /api/jobs                       {"corpus", "query", "legacy"} -> job status
    GET  /api/jobs/{id}                  status and progress
                                         (both: wait=S, and count=N for the first
                                         results with the status of a finished job)
    POST /api/jobs/{id}/cancel
    GET  /api/jobs/{id}/results          ?offset=0&count=20&anchor_only=1
    GET  /api/jobs/{id}/summary          ?group_by=century
    GET  /api/context                    ?corpus=&tree=  sentences around a tree
    GET  /api/manuscript                 ?corpus=&ref=   manuscript pages of a tree
    GET  /api/text                       ?corpus=&file=  a text and its edition (About this text)
    GET  /api/jobs/{id}/tsv              download
    GET  /api/jobs/{id}/tsv/size         about how large it will be

By default it listens on 127.0.0.1 only. Queries are PaCQL, compiled to SQL
with integer ids only, so no user text reaches the database as SQL.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import fnmatch
import ipaddress
import os
import re
import threading
import time
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from importlib import resources
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import cleanup, indexfiles, output, xlsx
from ..citation import describe as describe_citation
from ..display import sentence_text
from ..engine import Corpus, Results
from . import display, docpages, localmode
from ..metadata import DEFAULT_DESCRIPTIONS
from ..pacql import BINARY, CANONICAL, EXISTS, NEGATABLE, STRING, UNARY, PacqlError
from ..reading import read_query
from .jobs import JobManager, LimitExceeded
from .editions import Editions
from .manuscripts import Manuscripts
from .stats import UsageLog, is_bot, referrer as stats_referrer, render_html, summarize as summarize_usage
from .workers import WorkerPool

OWNER_COOKIE = "tbs_owner"

# /robots.txt (the Sitemap line is added per request). Wildcards ('*' in a
# path) are understood by the major search engines; others read the plain
# prefixes. Crawlers that ignore the file meet the query limits instead.
ROBOTS = """\
User-agent: *
Allow: /$
Allow: /docs
Allow: /static/
Disallow: /*?
Disallow: /api/
Disallow: /stats
Disallow: /health
Disallow: /manuscripts/
"""

STATIC = Path(str(resources.files("treebankstudio") / "web" / "static"))
EXAMPLES = Path(str(resources.files("treebankstudio") / "examples"))
MAX_PAGE = 200
MAX_PLACES = 10_000   # /places on a public server: results per request
MAX_DOWNLOADS = 20    # downloads at the same time from one network
TOO_SLOW = ("This took too long and was stopped, probably because a pattern in the query is very slow to "
            "match. Try a simpler pattern, without repetition inside repetition.")
CONTEXT = 3           # trees of context on each side of a result
CLEAN_EVERY = 600     # seconds between looks for leftover temporary files
WAKE_EVERY = 300      # seconds between small queries that keep a public server's workers awake (workers.py)
WAKE_EXAMPLE = "02-ov-modal"      # the query: the example the page shows first for DEFAULT_CORPUS
REFRESH_EVERY = 2.0   # local server: seconds between looks for new or rebuilt indexes
BROWSER_KEY = re.compile(r"[0-9a-f]{32}")


class CannotShow(Exception):
    """(HTTP status, message): something of a query's results cannot be shown."""


async def json_object(request: Request) -> dict | None:
    """The request's body, if it is a JSON object."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):          # not JSON, or not UTF-8
        return None
    return body if isinstance(body, dict) else None


def same(a: str, b: str) -> bool:
    """Compare secrets: in constant time, also with letters other than a-z."""
    return hmac.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


def network_key(address: str) -> str:
    """An IPv4 address as it is; an IPv6 address as its /64 network."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


# The page, its script and its stylesheet change together with each deploy.
# Without a Cache-Control header browsers keep their copies for a while by
# their own rule, and a new page could meet an old stylesheet (the query box
# was seen with line numbers but without their styles).
# "no-cache": a browser may keep a copy but asks every time whether it is
# still current; an unchanged file is answered with 304 Not Modified (ETag).
REVALIDATE = {"Cache-Control": "no-cache"}


class RevalidatedStatic(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = REVALIDATE["Cache-Control"]
        return response


DEFAULT_CORPUS = "icepahc-v2024.03"     # what the page shows first (static/app.js, init)


def spill_root(index_dir: Path) -> Path:
    """Where DuckDB spills to disk: TBS_TEMP_DIR, or next to the indexes.
    Every DuckDB instance gets a directory of its own under it (w<server
    pid>-...), so that instances never share spill files; directories of
    servers that no longer run are deleted at start (web/workers.py)."""
    return Path(os.environ.get("TBS_TEMP_DIR") or Path(index_dir) / ".spill")


def load_corpora(index_dir: Path, memory_limit: str | None = None) -> dict[str, Corpus]:
    """Every index in index_dir; of a corpus rebuilt on a local server, its
    newest generation (indexfiles.py)."""
    corpora = {}
    for path in sorted(indexfiles.current(index_dir).values()):
        try:
            c = Corpus(path, memory_limit=memory_limit,
                       temp_dir=spill_root(index_dir) / f"w{os.getpid()}-web-{path.stem}")
        except Exception as e:      # e.g. built by an older version
            print(f"skipping {path.name}: {e}")
            continue
        corpora[c.info["corpus_id"]] = c
    return corpora


def read_examples() -> list[dict]:
    """Example queries. A file starts with '# title' and optionally
    '# corpora: patterns' (shell-style patterns on corpus ids; no line = all
    corpora) and '# default: yes' (the example shown when one of these
    corpora is chosen and no query of the visitor's is shown; otherwise the
    page prefers an OV/VO-with-modals example). Later '#' lines are comments
    and stay in the query."""
    out = []
    for p in sorted(EXAMPLES.glob("*.pacql")):
        lines = p.read_text(encoding="utf-8").splitlines()
        title, patterns = p.stem, ["*"]
        if lines and lines[0].startswith("#"):
            title = lines.pop(0).lstrip("# ").strip()
        if lines and lines[0].lstrip("# ").lower().startswith("corpora:"):
            spec = lines.pop(0).lstrip("# ").split(":", 1)[1].split("(")[0]   # "(...)" is a comment
            patterns = [x.strip() for x in spec.split(",") if x.strip()]
        default = False
        if lines and lines[0].lstrip("# ").lower().startswith("default:"):
            default = lines.pop(0).split(":", 1)[1].strip().lower() in ("yes", "true")
        item = {"id": p.stem, "title": title, "corpora": patterns,
                "query": "\n".join(lines).strip() + "\n"}
        if default:
            item["default"] = True
        out.append(item)
    return out


def corpus_manifest(corpus: Corpus, manifest_dir: Path | None) -> dict:
    """The corpus's manifest from disk if there is one (so corrections to
    citations and descriptions need no reindexing), else the one stored in
    the index."""
    cid = corpus.info["corpus_id"]
    raw = corpus.info.get("manifest", {})
    if manifest_dir:
        for path in Path(manifest_dir).glob("*.toml"):
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
            except (tomllib.TOMLDecodeError, OSError):
                continue
            if data.get("corpus", {}).get("id") == cid:
                raw = data
                break
    return raw


def attribute_list(corpus: Corpus, raw: dict) -> list[dict]:
    """Every attribute of a corpus with its level and an explanation."""
    own = raw.get("metadata", {}).get("descriptions", {})
    out = []
    for a in corpus.text_attributes:
        out.append({"name": a, "level": "tree" if a in corpus.tree_attributes else "text",
                    "description": own.get(a) or DEFAULT_DESCRIPTIONS.get(a, "")})
    return out


# sent with every response
SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data: blob:; "
                                "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


def create_app(index_dir: Path, max_running: int = 2, timeout: float | None = 120,
               memory_limit: str | None = None, manifest_dir: Path | None = None,
               public: list[str] | None = None, *, worker_memory: str | None = "2GB",
               worker_spill: str | None = "4GB", heavy_workers: int = 1,
               heavy_memory: str | None = "2GB", heavy_spill: str | None = "10GB",
               heavy_after: float = 2.0, quick_max: float = 10.0, max_heavy_queue: int = 10,
               max_results: int = 1_000_000, per_minute: int = 30, per_client: int = 2,
               net_per_minute: int = 600, net_concurrent: int = 40, net_heavy: int = 3,
               max_queue: int = 200, log_dir: Path | None = None, stats_key: str | None = None,
               trust_proxy: bool = False, drafts: bool = False, local=None, display_workers: int = 0,
               show_timeout: float = 20.0, read_timeout: float = 2.0) -> Starlette:
    """The web application. Limits and logging matter for a public server:
    see the 'tbs serve' options. With trust_proxy, the client address is taken
    from X-Forwarded-For (only behind a reverse proxy that sets it).

    Query workers: max_running in the quick lane and heavy_workers in the
    heavy lane (web/jobs.py), with DuckDB memory limits and caps on spilling
    to disk for each; spill files go to TBS_TEMP_DIR, or else next to the
    indexes, one directory per worker.

    ``local`` (a localmode.LocalSession): the per-user local server: a
    token on every request, stopping when unused, /api/local/..., and
    indexes added, rebuilt or removed in index_dir while it runs are picked
    up.

    ``display_workers``: processes that prepare what is shown of results, each
    for at most ``show_timeout`` seconds at a time, and one more that reads
    queries while they are typed (``read_timeout``): display.py. A public
    server needs them; 0: all in the web process, for a server of one's own.

    ``public``: the ids of the corpora a public server may offer
    (public.py); the others are not loaded. None: every index in index_dir."""
    corpora = load_corpora(index_dir, memory_limit)
    if public is not None:
        for cid in [cid for cid in corpora if cid not in public]:
            corpora.pop(cid).close()
    if manifest_dir is None:
        manifest_dir = Path(index_dir).resolve().parent / "manifests"
    manifests = {cid: corpus_manifest(c, manifest_dir) for cid, c in corpora.items()}
    citations = {cid: describe_citation(manifests[cid].get("corpus", {}).get("citation"), cid)
                 for cid in corpora}

    # local server: indexes that come, change and go while it runs. A
    # rebuilt index is a new generation, a file of its own name
    # (indexfiles.py; DuckDB would go on serving an open file's old contents
    # under the same name), so a running job keeps the Corpus it started with
    # (Job.corpus) and workers open the new file. Checked at most every
    # REFRESH_EVERY seconds, when a page asks for the corpora or submits a
    # query
    def stamp(path):
        try:
            st = os.stat(path)
            return (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            return None
    known = {str(c.path): (stamp(c.path), cid) for cid, c in corpora.items()}
    refresh_state = {"at": time.time(), "lock": threading.Lock()}

    def refresh(force: bool = False):
        if local is None:
            return
        with refresh_state["lock"]:
            if not force and time.time() - refresh_state["at"] < REFRESH_EVERY:
                return
            refresh_state["at"] = time.time()
            present = set()
            for path in sorted(indexfiles.current(index_dir).values()):
                key, st = str(path), stamp(path)
                present.add(key)
                if key in known and known[key][0] == st:
                    continue
                try:
                    c = Corpus(path, memory_limit=memory_limit,
                               temp_dir=spill_root(index_dir) / f"w{os.getpid()}-web-{path.stem}")
                except Exception as e:      # e.g. built by an older version: say so once
                    print(f"skipping {path.name}: {e}", flush=True)
                    old = known.get(key)
                    if old and old[1] in corpora:
                        _drop(old[1])
                    known[key] = (st, None)
                    continue
                cid = c.info["corpus_id"]
                manifests[cid] = corpus_manifest(c, manifest_dir)
                citations[cid] = describe_citation(manifests[cid].get("corpus", {}).get("citation"), cid)
                corpora[cid] = c       # the old Corpus stays with the jobs that used it
                known[key] = (st, cid)
                print(f"loaded {cid} ({path.name})", flush=True)
            for key in [k for k in known if k not in present]:
                cid = known.pop(key)[1]
                if cid and cid in corpora and str(corpora[cid].path) == key:
                    _drop(cid)
                    print(f"removed {cid}", flush=True)

    def _drop(cid):
        corpora.pop(cid, None)
        manifests.pop(cid, None)
        citations.pop(cid, None)
    examples = read_examples()
    # photos of manuscripts aligned with trees (manuscripts/*.json)
    manuscripts = Manuscripts(Path(index_dir).resolve().parent)
    # links to the pages of editions online (editions/*.toml)
    editions = Editions(Path(index_dir).resolve().parent)
    usage = UsageLog(log_dir)
    jobs = JobManager(corpora, max_running=max_running, timeout=timeout, max_results=max_results,
                      per_minute=per_minute, per_client=per_client, max_queue=max_queue,
                      net_per_minute=net_per_minute, net_concurrent=net_concurrent, net_heavy=net_heavy,
                      worker_settings={
                          "memory_limit": worker_memory, "max_temp": worker_spill,
                          "oom_score_adj": 300,    # the kernel kills a worker before the web server
                          "temp_root": str(spill_root(index_dir)),
                          # the page's default corpus prepared at start; others
                          # when a page shows them (POST /api/warm; workers.py,
                          # "Warm workers")
                          "warm": [str(c.path) for cid, c in corpora.items()
                                   if cid == DEFAULT_CORPUS],
                          "heavy": {"memory_limit": heavy_memory, "max_temp": heavy_spill,
                                    "oom_score_adj": 800, "nice": 10}},
                      heavy_workers=heavy_workers, heavy_after=heavy_after, quick_max=quick_max,
                      max_heavy_queue=max_heavy_queue, usage=usage, local=local is not None)

    def client_of(request) -> str:
        """The client's address (for the usage log's daily visitor hash)."""
        if trust_proxy:
            fwd = request.headers.get("x-forwarded-for")
            if fwd:
                return fwd.split(",")[0].strip()
        return request.client.host if request.client else ""

    def network_of(request) -> str:
        """For the limits: the address, or for IPv6 its /64 (one household or
        device usually has a whole /64, so addresses within it are one)."""
        return network_key(client_of(request))

    def browser_of(request) -> str:
        """The page's random key (app.js), or '' if absent or malformed."""
        key = request.headers.get("x-tbs-client", "")
        return key if BROWSER_KEY.fullmatch(key) else ""

    def visitor_of(request) -> str:
        return usage.visitor(client_of(request), request.headers.get("user-agent", ""))

    # the site owner's browsers carry this cookie (set on /stats with the
    # key), so that their own visits and queries are counted apart
    owner_token = hmac.new(stats_key.encode(), b"owner", "sha256").hexdigest() if stats_key else None

    def is_owner(request) -> bool:
        return bool(owner_token) and same(request.cookies.get(OWNER_COOKIE, ""), owner_token)

    def log_view(request, path: str):
        visitor = visitor_of(request)
        usage.view(path, visitor, ip=client_of(request),
                   ref=stats_referrer(request.headers.get("referer", ""), request.url.hostname or ""),
                   bot=is_bot(request.headers.get("user-agent", ""), request.headers.get("accept-language", "")),
                   owner=is_owner(request))

    def err(msg, status=400):
        return JSONResponse({"error": msg}, status_code=status)

    def job_or_404(request):
        job = jobs.get(request.path_params["job_id"])
        return job

    async def index(request):
        log_view(request, "/")
        return FileResponse(STATIC / "index.html", headers=REVALIDATE)

    async def health(request):
        h = jobs.health()
        h["corpora"] = len(corpora)
        return JSONResponse(h, status_code=200 if h["status"] == "ok" else 503)

    async def stats_page(request):
        # with a key: anyone who has it; without one: only from this computer
        key = request.query_params.get("key", "")
        allowed = (same(key, stats_key) if stats_key
                   else client_of(request) in ("127.0.0.1", "::1", "localhost", "testclient"))
        if not allowed or not log_dir:
            return Response("Not found", status_code=404)
        try:
            days = min(366, max(1, int(request.query_params.get("days") or 30)))
        except ValueError:
            days = 30
        owner = is_owner(request)
        mark = owner_token and request.query_params.get("mark") == "1"
        forget = request.query_params.get("forget") == "1"
        if mark:
            owner = True
        if forget:
            owner = False
        page = render_html(summarize_usage(log_dir, days), owner=owner if owner_token else False, key=key)
        r = Response(page, media_type="text/html", headers={"Cache-Control": "no-store"})
        if mark:
            r.set_cookie(OWNER_COOKIE, owner_token, max_age=2 * 365 * 86400, httponly=True,
                         secure=request.url.scheme == "https" or trust_proxy, samesite="lax")
        elif forget:
            r.delete_cookie(OWNER_COOKIE)
        return r

    async def api_corpora(request):
        await run_in_threadpool(refresh)
        out = []
        for cid, c in corpora.items():
            i = c.info
            m = manifests[cid].get("corpus", {})     # names and versions fresh from the manifest
            out.append({"id": cid, "name": m.get("name", i["name"]), "version": str(m.get("version", i["version"])),
                        "license": m.get("license", i["license"]),
                        "license_url": m.get("license_url", i.get("license_url", "")), "listed": m.get("listed", ""), "trees": i["trees"], "files": i["files"],
                        "words": sum(int(t["totalwords"] or 0) for t in c.texts.values()),
                        "text_attributes": [a for a in c.text_attributes if a not in c.tree_attributes],
                        "attributes": attribute_list(c, manifests[cid]),
                        "tree_attributes": c.tree_attributes,
                        "has_lemmas": c.has_lemmas,
                        "lemma_texts": list(c.lemma_texts) if c.has_lemmas else None,
                        "citation": citations.get(cid)})
        # newest IcePaHC first is a sensible default; otherwise alphabetical
        out.sort(key=lambda x: (x["name"], [-ord(ch) for ch in x["version"]]))
        return JSONResponse({"corpora": out, "timeout": timeout, "local": local is not None,
                             "relations": {"binary": sorted(BINARY), "unary": sorted(UNARY),
                                           "exists": sorted(EXISTS),
                                           "negatable": sorted(NEGATABLE),
                                           "string": sorted(STRING),
                                           "aliases": CANONICAL}})

    async def api_read(request: Request):
        """How a query is read (reading.py): the role of each word, for the
        query box, and the query in plain words. Parsing only, no corpus
        access beyond its attribute names; the page asks while the user types."""
        body = await json_object(request)
        if body is None:
            return err("expected a JSON object")
        query = body.get("query")
        if not isinstance(query, str) or not query.strip():
            return JSONResponse({"empty": True})
        if len(query) > jobs.max_query_chars:
            return err(f"query longer than {jobs.max_query_chars} characters")
        c = corpora.get(str(body.get("corpus")))
        attrs = c.text_attributes if c is not None else ()
        key = (c.info.get("text_key") or None) if c is not None else None
        if read_turns is None:
            try:
                return JSONResponse(await run_in_threadpool(read_query, query, attrs, key))
            except PacqlError as e:
                return JSONResponse({"error": str(e), "error_line": e.line})
        try:
            answer = await read_turns.run(network_of(request), ("read", (query, list(attrs), key)))
        except display.Busy:
            return err("too many requests; please try again in a minute", 429)
        if answer[0] == "ok":
            return JSONResponse(answer[1])
        if answer[0] == "query_error":
            return JSONResponse({"error": answer[1], "error_line": answer[2]})
        return err("this query cannot be read", 503)

    async def api_warm(request: Request):
        """The page shows a corpus: have the workers prepare it, so that the
        first query runs at full speed (workers.py, "Warm workers"). Asking
        again, or for a corpus already prepared, does nothing."""
        body = await json_object(request)
        if body is None:
            return err("expected a JSON object")
        try:
            cid = str(body.get("corpus"))
            jobs.warm(cid)
            if show_turns is not None:
                show_turns.pool.warm(str(corpora[cid].path))
        except KeyError:
            return err("unknown corpus", 404)
        return JSONResponse({"ok": True})

    async def api_examples(request):
        cid = request.query_params.get("corpus")
        out = [e for e in examples
               if not cid or any(fnmatch.fnmatch(cid, p) for p in e["corpora"])]
        return JSONResponse({"examples": out})

    def site_url(request) -> str:
        scheme = "https" if trust_proxy else request.url.scheme
        return f"{scheme}://{request.url.netloc}"

    async def robots(request):
        # crawlers may read the search page and the docs, but not run
        # queries: no query links (/?corpus=...&q=...), no API, no statistics
        return PlainTextResponse(ROBOTS + f"\nSitemap: {site_url(request)}/sitemap.xml\n",
                                 headers={"Cache-Control": "max-age=3600"})

    async def sitemap(request):
        base = site_url(request)
        pages = ["/", "/docs"]
        for path in sorted((STATIC / "docs").glob("*.html")):
            if path.stem != "index" and path.stem.replace("-", "").isalnum() \
                    and (drafts or not docpages.is_draft(path.read_text(encoding="utf-8"))):
                pages.append(f"/docs/{path.stem}")
        body = "".join(f"  <url><loc>{base}{p}</loc></url>\n" for p in pages)
        return Response('<?xml version="1.0" encoding="UTF-8"?>\n'
                        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                        f"{body}</urlset>\n", media_type="application/xml",
                        headers={"Cache-Control": "max-age=3600"})

    # a local server: the versions installed, for the pages that would
    # otherwise offer an older download (docpages.for_installed)
    installed = docpages.installed_versions() if local is not None else None

    async def docs_page(request):
        name = request.path_params.get("page") or "index"
        path = STATIC / "docs" / f"{name}.html"
        if not name.replace("-", "").isalnum() or not path.exists():
            return Response("Not found", status_code=404)
        text = path.read_text(encoding="utf-8")
        if installed is not None:
            text = docpages.for_installed(name, text, *installed)
        if not drafts:
            # unfinished pages and the author's memos stay off the public
            # site; tbs serve --drafts shows them
            if docpages.is_draft(text):
                return Response("Not found", status_code=404)
            text = docpages.public(text)
        log_view(request, f"/docs/{name}" if name != "index" else "/docs")
        return HTMLResponse(text, headers=REVALIDATE)

    async def api_submit(request: Request):
        body = await json_object(request)
        if body is None:
            return err("expected a JSON object")
        query, corpus = body.get("query"), body.get("corpus")
        if not isinstance(query, str) or not query.strip():
            return err("empty query")
        # "base": the folder 'define: FILE' is read from, as with check-server
        # (local server only; the website reads no files)
        base = body.get("base")
        if base is not None:
            if local is None:
                return err("'base' can only be given to a local server")
            if not isinstance(base, str) or not Path(base).expanduser().is_absolute() \
                    or not Path(base).expanduser().is_dir():
                return err(f"'base' must be the absolute path of a folder: {base!r}")
        await run_in_threadpool(refresh)
        usage.mark(visitor_of(request), owner=is_owner(request),
                   bot=is_bot(request.headers.get("user-agent", ""), request.headers.get("accept-language", "")))
        try:
            job = jobs.submit(str(corpus), query, bool(body.get("legacy")),
                              client=network_of(request), visitor=visitor_of(request),
                              browser=browser_of(request), base=base)
        except LimitExceeded as e:
            return err(str(e), 429)
        except KeyError:
            return err(f"unknown corpus {corpus!r}", 404)
        except ValueError as e:
            return err(str(e))
        return await answer(request, job, body.get("wait"), body.get("count"), body.get("anchor_only", 1))

    async def answer(request, job, wait, count, anchor_only):
        """The status of a job, for submit and status requests alike.

        wait=S (at most 1): answer as soon as the job is finished or its
        progress changes, or after S seconds, so that the page learns of a
        finished query at once instead of at its next poll.
        count=N: when the job is done, its first N results come along
        ("page", as from /results), which saves the page a request; with
        'wait' on the submit request a fast query takes one request in all."""
        try:
            wait = min(1.0, max(0.0, float(wait or 0)))
            count = min(MAX_PAGE, max(0, int(count or 0)))
        except (TypeError, ValueError):
            wait, count = 0.0, 0
        end, progress = time.monotonic() + wait, job.progress
        while (job.state in ("queued", "running") and job.progress == progress
               and time.monotonic() < end):
            await asyncio.sleep(0.003)
        status = job.status()
        if job.state == "done" and job.result is not None:
            if job.notice is None:
                try:
                    job.notice = await shown(request, job, "notice")
                except CannotShow:
                    job.notice = ""
            if job.notice:
                status["notice"] = job.notice
        if count and job.state == "done":
            try:
                status["page"] = await page_of(request, job, 0, count, str(anchor_only) != "0")
            except CannotShow:
                pass                # the page asks for /results, which says why
        return JSONResponse(status)

    async def api_status(request):
        job = job_or_404(request)
        if not job:
            return err("no such job (it may have expired)", 404)
        q = request.query_params
        return await answer(request, job, q.get("wait"), q.get("count"), q.get("anchor_only", "1"))

    async def api_cancel(request):
        job = jobs.cancel(request.path_params["job_id"])
        return JSONResponse(job.status()) if job else err("no such job", 404)

    def _done(request):
        job = job_or_404(request)
        if not job:
            return None, err("no such job (it may have expired)", 404)
        if job.state != "done":
            return None, err(f"job is {job.state}", 409)
        return job, None

    # Handlers that only look something up in the index are plain functions,
    # which Starlette runs in a thread pool, so the server keeps answering
    # everyone else meanwhile (each call has its own database cursor).

    lookups = ThreadPoolExecutor(max_workers=4, thread_name_prefix="lookup")

    # What is shown of results matches the query's patterns again: never in
    # this process on a public server (display.py)
    show_turns = read_turns = None
    if display_workers:
        shared = {"oom_score_adj": 200, "temp_root": str(spill_root(index_dir))}
        show_turns = display.Turns(WorkerPool(display_workers, {
            **shared, "memory_limit": memory_limit or worker_memory, "max_temp": worker_spill,
            "warm": [str(c.path) for cid, c in corpora.items() if cid == DEFAULT_CORPUS]}, grace=0.0), show_timeout)
        read_turns = display.Turns(WorkerPool(1, shared, grace=0.0), read_timeout)

    async def shown(request, job, what, start: int = 0, stop: int | None = None, only=None, **args):
        """display.show of the results from ``start`` to ``stop``, or ``only`` those with these numbers. ValueError:
        a wrong request; CannotShow: not possible, with the status and the
        message for the visitor."""
        rs = job.result
        rows = rs.results
        if what == "notice":
            rows = Results()
        elif only is not None:
            rows = rows.select(only)
        elif start or (stop is not None and stop < len(rows)):
            rows = rows.select(range(min(start, len(rows)), len(rows) if stop is None else min(stop, len(rows))))
        if show_turns is None:
            return await run_in_threadpool(display.show, rs.corpus, what, rs.query, rs.plans, rows, job.legacy, args,
                                           lookups)
        if what in job.not_shown:       # it took too long before: not again
            raise CannotShow(503, TOO_SLOW)
        if job.packed is None:
            job.packed = await run_in_threadpool(display.packed, rs.query, rs.plans)
        try:
            answer = await show_turns.run(network_of(request), ("show", (
                str(rs.corpus.path), what, job.packed, rows, job.legacy, args)))
        except display.Busy:
            raise CannotShow(429, "Very many requests are coming from your network at the moment; "
                                  "please try again in a minute.") from None
        if answer[0] == "ok":
            return answer[1]
        if answer[0] == "bad":
            raise ValueError(answer[1])
        if answer[0] in ("killed", "memory"):
            job.not_shown.add(what)
            raise CannotShow(503, TOO_SLOW)
        raise CannotShow(500, "These results cannot be shown.")

    async def page_of(request, job, offset: int, count: int, anchor_only: bool) -> dict:
        """One page of results as the interface shows them."""
        page = await shown(request, job, "page", offset, offset + count, offset=offset, anchor_only=anchor_only)
        cid = page["corpus"]
        for item in page["items"]:
            if manuscripts.has(cid, item["ref"]):
                item["ms"] = True
            ed = editions.link(cid, item["ref"])
            if ed:
                item["ed"] = ed
            if editions.has_text(cid, item["file"]):
                item["about"] = True
        return {"total": len(job.result), **page}

    def api_context(request):
        """The sentences of the trees around one tree, in the same text:
        {"before": [...], "after": [...]}, each [ref, words], up to CONTEXT
        trees with words on each side. Read in the web process: a lookup of
        a few rows by tree number (the trees table is ordered by it, and the
        trees of a text are numbered in order), well under a millisecond."""
        corpus = corpora.get(request.query_params.get("corpus", ""))
        # a result's context comes from the index its query ran on (on a
        # local server the corpus may have been rebuilt since: tree numbers
        # may have moved); the job keeps that index open
        job = jobs.get(request.query_params.get("job", "")) if request.query_params.get("job") else None
        if job is not None and job.corpus is not None and job.corpus_id == request.query_params.get("corpus"):
            corpus = job.corpus
        if corpus is None:
            return err("unknown corpus", 404)
        try:
            tid = int(request.query_params.get("tree", ""))
        except ValueError:
            return err("tree must be a number")
        reach = 3 * CONTEXT        # trees without words are skipped
        cur = corpus.con.cursor()
        try:
            rows = cur.execute(
                "SELECT tree_id, tree_ref, words, wordmask FROM trees "
                "WHERE tree_id BETWEEN ? AND ? AND text_no = "
                "(SELECT text_no FROM trees WHERE tree_id = ?) ORDER BY tree_id",
                [tid - reach, tid + reach, tid]).fetchall()
        finally:
            cur.close()
        if not any(r[0] == tid for r in rows):
            return err("unknown tree", 404)
        marker = corpus.info.get("split_word_marker") or "$"
        before, after = [], []
        for t, ref, words, mask in rows:
            if t == tid:
                continue
            text = sentence_text(words, mask, marker) if any(mask) else ""
            if text:
                (before if t < tid else after).append([ref, text])
        return JSONResponse({"before": before[-CONTEXT:], "after": after[:CONTEXT]})

    def api_text(request):
        """What is known about a text and its edition (editions/*-texts.toml)."""
        v = editions.text(request.query_params.get("corpus", ""), request.query_params.get("file", ""))
        if v is None:
            return err("nothing about this text", 404)
        return JSONResponse(v)

    def api_manuscript(request):
        """The manuscript pages that show one tree (web/manuscripts.py)."""
        v = manuscripts.view(request.query_params.get("corpus", ""), request.query_params.get("ref", ""))
        if v is None:
            return err("no manuscript for this tree", 404)
        return JSONResponse(v)

    def manuscript_image(request):
        f = manuscripts.image(request.path_params["name"], request.path_params["file"])
        if f is None:
            return Response(status_code=404)
        return FileResponse(f, media_type="image/webp",
                            headers={"Cache-Control": "public, max-age=604800"})

    async def api_results(request):
        job, e = _done(request)
        if e:
            return e
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            count = min(MAX_PAGE, max(1, int(request.query_params.get("count", 20))))
        except ValueError:
            return err("offset and count must be numbers")
        anchor_only = request.query_params.get("anchor_only", "1") != "0"
        try:
            return JSONResponse(await page_of(request, job, offset, count, anchor_only))
        except CannotShow as e:
            return err(e.args[1], e.args[0])

    async def api_places(request):
        """Where each result is, and nothing else: file, the tree's position
        in it, its ID, and the path to the matched node: child numbers (0 =
        first child) from the tree's top node as the index reads it, which
        is the outermost bracket without its ID node, or its one remaining
        constituent if there is just one (psd.normalize). For programs that
        open the trees themselves (Annotald); far quicker than /results for
        a large result set. A public server gives at most MAX_PLACES at a time."""
        job, e = _done(request)
        if e:
            return e
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            count = request.query_params.get("count")
            count = None if count is None else max(0, int(count))
        except ValueError:
            return err("offset and count must be numbers")
        if display_workers:
            count = MAX_PLACES if count is None else min(count, MAX_PLACES)
        # with=label,penn: the anchor's label as written, and its subtree
        # on one line (Annotald's tips)
        extra = [w for w in request.query_params.get("with", "").split(",") if w.strip()]
        bad = [w for w in extra if w not in ("label", "penn")]
        if bad:
            return err(f"'with' takes label and penn, not {', '.join(bad)}")
        columns = ["file", "position", "ref", "path"] + [w for w in ("label", "penn") if w in extra]
        try:
            places = await shown(request, job, "places", offset, None if count is None else offset + count,
                                 label="label" in extra, penn="penn" in extra)
        except CannotShow as ex:
            return err(ex.args[1], ex.args[0])
        out = {"total": len(job.result), "offset": offset, "corpus": job.corpus_id,
               "columns": columns, "places": places}
        return await run_in_threadpool(JSONResponse, out)

    async def api_summary(request):
        job, e = _done(request)
        if e:
            return e
        try:
            return JSONResponse(await shown(request, job, "summary",
                                            group_by=request.query_params.get("group_by") or None))
        except ValueError as ex:
            return err(str(ex))
        except CannotShow as ex:
            return err(ex.args[1], ex.args[0])

    downloads: dict[str, int] = {}          # downloads under way, by network

    @contextlib.contextmanager
    def downloading(network):
        downloads[network] = downloads.get(network, 0) + 1
        try:
            yield
        finally:
            downloads[network] -= 1
            if not downloads[network]:
                del downloads[network]

    def download_name(job, kind):
        name = f"{job.corpus_id}-{time.strftime('%Y%m%d-%H%M%S', time.localtime(job.finished))}.{kind}"
        return {"Content-Disposition": f'attachment; filename="{name}"'}

    BUSY = "Many downloads are under way from your network; please try again in a minute."

    async def api_tsv(request):
        job, e = _done(request)
        if e:
            return e
        headers = download_name(job, "tsv")
        media = "text/tab-separated-values; charset=utf-8"
        if not len(job.result):
            return Response("", media_type=media, headers=headers)
        network, total, size = network_of(request), len(job.result), job.result.CHUNK
        if display_workers and downloads.get(network, 0) >= MAX_DOWNLOADS:
            return err(BUSY, 429)
        try:
            first = await shown(request, job, "tsv", 0, size, first=True)
        except CannotShow as ex:
            return err(ex.args[1], ex.args[0])

        async def pieces():
            # sent piece by piece as it is read from the index
            with downloading(network):
                yield first
                for i in range(size, total, size):
                    yield await shown(request, job, "tsv", i, i + size, first=False)
        return StreamingResponse(pieces(), media_type=media, headers=headers)

    async def api_tsv_size(request):
        """About how large the TSV will be, for the page to say so before a
        very large one: {"results": n, "bytes": n, "text": "590 MB", "ask": true}."""
        job, e = _done(request)
        if e:
            return e
        total = len(job.result)
        some = output.spread(total)
        try:
            text = await shown(request, job, "tsv", only=some, first=False) if some else ""
        except CannotShow as ex:
            return err(ex.args[1], ex.args[0])
        size = len(text.encode("utf-8")) * total / max(len(some), 1)
        return JSONResponse({"results": total, "bytes": round(size), "text": output.size_text(size),
                             "ask": size >= output.ASK_FROM})

    async def api_xlsx(request):
        """The table with the trees, for Excel (xlsx.py). Sent when all of it
        is made: how many columns the trees take is known only then."""
        job, e = _done(request)
        if e:
            return e
        network, total = network_of(request), len(job.result)
        why = xlsx.too_many(total)
        if why:
            return err(why, 413)
        if display_workers and downloads.get(network, 0) >= MAX_DOWNLOADS:
            return err(BUSY, 429)
        q = request.query_params
        how = {"anchor_only": q.get("anchor_only", "1") != "0", "lemmas": q.get("lemmas", "1") != "0"}
        out = tempfile.TemporaryFile()
        try:
            with downloading(network), xlsx.Book(job.result.header(export=True)) as book:
                for i in range(0, total, xlsx.CHUNK):
                    if await request.is_disconnected():
                        out.close()
                        return Response(status_code=499)
                    book.add(await shown(request, job, "xlsx", i, i + xlsx.CHUNK, first=i, **how))
                await run_in_threadpool(book.finish, out, total)
        except CannotShow as ex:
            out.close()
            return err(ex.args[1], ex.args[0])
        except BaseException:
            out.close()
            raise
        size = out.tell()
        out.seek(0)

        def pieces():
            with out:
                while data := out.read(1 << 18):
                    yield data
        return StreamingResponse(pieces(), media_type=xlsx.MEDIA_TYPE,
                                 headers={**download_name(job, "xlsx"), "Content-Length": str(size)})

    routes = ([] if local is None else localmode.routes(local, corpora, lambda: jobs.health()["active_jobs"],
                                                       lambda force=False: refresh(force))) + [
        Route("/", index),
        Route("/health", health),
        Route("/robots.txt", robots),
        Route("/sitemap.xml", sitemap),
        Route("/stats", stats_page),
        Route("/docs", docs_page),
        Route("/docs/{page}", docs_page),
        Route("/api/corpora", api_corpora),
        Route("/api/examples", api_examples),
        Route("/api/read", api_read, methods=["POST"]),
        Route("/api/warm", api_warm, methods=["POST"]),
        Route("/api/jobs", api_submit, methods=["POST"]),
        Route("/api/jobs/{job_id}", api_status),
        Route("/api/jobs/{job_id}/cancel", api_cancel, methods=["POST"]),
        Route("/api/jobs/{job_id}/results", api_results),
        Route("/api/jobs/{job_id}/places", api_places),
        Route("/api/context", api_context),
        Route("/api/manuscript", api_manuscript),
        Route("/api/text", api_text),
        Route("/manuscripts/{name}/{file}", manuscript_image),
        Route("/api/jobs/{job_id}/summary", api_summary),
        Route("/api/jobs/{job_id}/tsv/size", api_tsv_size),
        Route("/api/jobs/{job_id}/tsv", api_tsv),
        Route("/api/jobs/{job_id}/xlsx", api_xlsx),
        Mount("/static", RevalidatedStatic(directory=STATIC), name="static"),
    ]
    # leftover temporary files (killed workers, interrupted builds): at
    # start and every 10 minutes, in a thread of its own (cleanup.py)
    stop_cleaning = threading.Event()

    def clean_loop():
        while True:
            cleanup.sweep(index_dir, spill_root(index_dir), log=lambda m: print(m, flush=True))
            if stop_cleaning.wait(CLEAN_EVERY):
                return
    threading.Thread(target=clean_loop, name="cleanup", daemon=True).start()

    # a public server's workers are kept awake (workers.py, "Kept awake"),
    # from the start; a local one has no such pauses in its memory
    stop_waking = threading.Event()

    def wake_loop():
        query = next(e["query"] for e in examples if e["id"] == WAKE_EXAMPLE)
        while True:
            corpus = corpora.get(DEFAULT_CORPUS)
            if corpus is not None:
                for pool in [jobs.workers] + ([show_turns.pool] if show_turns is not None else []):
                    pool.wake(str(corpus.path), query)
            if stop_waking.wait(WAKE_EVERY):
                return
    if public is not None:
        threading.Thread(target=wake_loop, name="wake", daemon=True).start()

    @contextlib.asynccontextmanager
    async def lifespan(app):
        yield
        stop_cleaning.set()
        stop_waking.set()
        jobs.shutdown()
        for turns in (show_turns, read_turns):
            if turns is not None:
                await run_in_threadpool(turns.shutdown)
        lookups.shutdown(wait=False)

    async def add_headers(request, call_next):
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if trust_proxy:         # reached over HTTPS only: browsers should not try without
            response.headers.setdefault("Strict-Transport-Security", "max-age=15552000")
        return response

    middleware = [Middleware(BaseHTTPMiddleware, dispatch=add_headers)]
    if local is not None:
        middleware.append(Middleware(BaseHTTPMiddleware, dispatch=localmode.middleware(local)))
        local.watch(lambda: jobs.health()["active_jobs"])
    app = Starlette(routes=routes, lifespan=lifespan, middleware=middleware)
    app.state.refresh = refresh
    app.state.corpora, app.state.jobs = corpora, jobs
    app.state.manuscripts = manuscripts
    return app
