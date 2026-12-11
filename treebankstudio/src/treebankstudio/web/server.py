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

from .. import cleanup, indexfiles
from ..citation import describe as describe_citation
from ..display import sentence_text, subtree, text_edges, text_tokens, tree_json
from ..engine import Corpus, query_notes
from . import docpages, localmode
from ..metadata import DEFAULT_DESCRIPTIONS
from ..pacql import BINARY, CANONICAL, DEFAULT, EXISTS, NEGATABLE, STRING, UNARY, PacqlError, lemma_relations
from ..reading import read_query
from ..summary import summarize
from .jobs import JobManager, LimitExceeded
from .editions import Editions
from .manuscripts import Manuscripts
from .stats import UsageLog, is_bot, referrer as stats_referrer, render_html, summarize as summarize_usage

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
CONTEXT = 3           # trees of context on each side of a result
CLEAN_EVERY = 600     # seconds between looks for leftover temporary files
REFRESH_EVERY = 2.0   # local server: seconds between looks for new or rebuilt indexes
BROWSER_KEY = re.compile(r"[0-9a-f]{32}")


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


def lemma_notice(query, corpus) -> str | None:
    """A query that matches lemmas, on a corpus with lemmas in some texts
    only (IPCHG: 98 of 145): say that the other texts can hardly match.
    None otherwise."""
    if corpus is None or not getattr(query, "main", None):
        return None
    ops = lemma_relations(query)
    if not ops or not corpus.has_lemmas:
        return None
    with_lemmas, texts = corpus.lemma_texts
    if with_lemmas >= texts:
        return None
    rest = texts - with_lemmas
    return (f"This query matches lemmas ({', '.join(ops)}), but only {with_lemmas:,} of the {texts:,} "
            f"texts in this corpus are lemmatized. In the other {rest:,} "
            f"{'text' if rest == 1 else 'texts'} almost no word has a lemma, so lemma lines "
            f"hardly ever match there.")


def query_notice(query, corpus, legacy: bool = False) -> str:
    """What the page shows under the query box when a query is done:
    engine.query_notes (patterns that match nothing, CorpusSearch's '*',
    names), then the lemma notice. One per line; "" if none."""
    parts = []
    if corpus is not None and getattr(query, "main", None) and not legacy:
        try:
            parts += query_notes(corpus, query, DEFAULT)
        except Exception:        # a notice must never break a finished query
            pass
    note = lemma_notice(query, corpus)
    if note:
        parts.append(note)
    return "\n".join(parts)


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
               trust_proxy: bool = False, drafts: bool = False, local=None) -> Starlette:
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
                      max_heavy_queue=max_heavy_queue, usage=usage)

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
        return bool(owner_token) and hmac.compare_digest(request.cookies.get(OWNER_COOKIE, ""), owner_token)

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
        allowed = (hmac.compare_digest(key, stats_key) if stats_key
                   else client_of(request) in ("127.0.0.1", "::1", "localhost", "testclient"))
        if not allowed or not log_dir:
            return Response("Not found", status_code=404)
        days = min(366, max(1, int(request.query_params.get("days", 30) or 30)))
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
        try:
            body = await request.json()
        except Exception:
            return err("expected a JSON body")
        query = body.get("query")
        if not isinstance(query, str) or not query.strip():
            return JSONResponse({"empty": True})
        if len(query) > jobs.max_query_chars:
            return err(f"query longer than {jobs.max_query_chars} characters")
        c = corpora.get(str(body.get("corpus")))
        attrs = c.text_attributes if c is not None else ()
        key = (c.info.get("text_key") or None) if c is not None else None
        try:
            return JSONResponse(await run_in_threadpool(read_query, query, attrs, key))
        except PacqlError as e:
            return JSONResponse({"error": str(e), "error_line": e.line})

    async def api_warm(request: Request):
        """The page shows a corpus: have the workers prepare it, so that the
        first query runs at full speed (workers.py, "Warm workers"). Asking
        again, or for a corpus already prepared, does nothing."""
        try:
            body = await request.json()
            jobs.warm(str(body.get("corpus")))
        except KeyError:
            return err("unknown corpus", 404)
        except Exception:
            return err("expected a JSON body")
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
        try:
            body = await request.json()
        except Exception:
            return err("expected a JSON body")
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
        return await answer(job, body.get("wait"), body.get("count"), body.get("anchor_only", 1))

    async def answer(job, wait, count, anchor_only):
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
                job.notice = await run_in_threadpool(
                    query_notice, job.result.query, job.corpus or jobs.corpora.get(job.corpus_id), job.legacy)
            if job.notice:
                status["notice"] = job.notice
        if count and job.state == "done":
            status["page"] = await run_in_threadpool(
                results_page, job.result, 0, count, str(anchor_only) != "0")
        return JSONResponse(status)

    async def api_status(request):
        job = job_or_404(request)
        if not job:
            return err("no such job (it may have expired)", 404)
        q = request.query_params
        return await answer(job, q.get("wait"), q.get("count"), q.get("anchor_only", "1"))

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

    # The three handlers below read from the index and can take a while for a
    # large result set. They are plain functions, which Starlette runs in a
    # thread pool, so the server keeps answering everyone else meanwhile
    # (each call has its own database cursor).

    lookups = ThreadPoolExecutor(max_workers=4, thread_name_prefix="lookup")

    def results_page(rs, offset: int, count: int, anchor_only: bool) -> dict:
        """One page of results as the interface shows them."""
        page = rs.results[offset:offset + count]
        header = rs.header()
        ids = sorted({r.tree_id for r in page})

        def penn_of():      # penn strings for the page's trees
            if not ids:
                return {}
            cur = rs.corpus.con.cursor()
            try:
                return dict(cur.execute(
                    f"SELECT tree_id, penn FROM trees WHERE tree_id IN ({','.join(map(str, ids))})").fetchall())
            finally:
                cur.close()

        # three lookups in the index, at the same time (each has its own
        # cursor, and the database works outside Python's lock)
        f_matched = lookups.submit(rs.matched_nodes, page)
        f_penn = lookups.submit(penn_of)
        # labels, words and texts of this page only
        details = rs.details(page, words=True)
        nodes, trees, _ = details
        rows = rs.rows(page, details)
        matched, penn = f_matched.result(), f_penn.result()
        sep = rs.corpus.info.get("lemma_separator") or None
        marker = rs.corpus.info.get("split_word_marker") or "$"
        items = []
        cid = rs.corpus.info["corpus_id"]
        for k, r in enumerate(page):
            text_no, ordinal, ref, _text, _tw, words, mask, position = trees[r.tree_id]
            lid, pos, _nw, ls, le = nodes[(r.tree_id, r.anchor_pre)][:5]
            tree = tree_json(penn[r.tree_id], sep)
            shown = subtree(tree, r.anchor_pre) if anchor_only else tree
            named = matched.get((r.tree_id, r.anchor_pre), {"": r.anchor_pre})
            index: list = []
            tokens = text_tokens(words, mask, (ls, le), marker, index)
            items.append({
                "n": offset + k + 1, "tid": r.tree_id,
                "file": rs.corpus.texts[text_no]["file"], "tree": ordinal, "ref": ref,
                # the tree's place in the file, counting every tree (also
                # CODE-only trees a manifest leaves out, which "tree" does not)
                "position": position,
                "meta": dict(zip(header[:-1], rows[k][:-1])),
                "tokens": tokens,
                # labels at the left edges of matched nodes in the text
                "edges": text_edges(tree, index, mask, set(named.values()), r.anchor_pre),
                "anchor": r.anchor_pre,
                "matched": sorted(set(named.values())),
                "parse": shown,
            })
            if manuscripts.has(cid, ref):
                items[-1]["ms"] = True
            ed = editions.link(cid, ref)
            if ed:
                items[-1]["ed"] = ed
            if editions.has_text(cid, items[-1]["file"]):
                items[-1]["about"] = True
        return {"total": len(rs), "offset": offset, "columns": header[:-1], "items": items,
                "corpus": rs.corpus.info["corpus_id"]}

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

    def api_results(request):
        job, e = _done(request)
        if e:
            return e
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            count = min(MAX_PAGE, max(1, int(request.query_params.get("count", 20))))
        except ValueError:
            return err("offset and count must be numbers")
        anchor_only = request.query_params.get("anchor_only", "1") != "0"
        page = results_page(job.result, offset, count, anchor_only)
        return JSONResponse(page)

    def api_places(request):
        """Where each result is, and nothing else: file, the tree's position
        in it, its ID, and the path to the matched node: child numbers (0 =
        first child) from the tree's top node as the index reads it, which
        is the outermost bracket without its ID node, or its one remaining
        constituent if there is just one (psd.normalize). For programs that
        open the trees themselves (Annotald); far quicker than /results for
        a large result set."""
        job, e = _done(request)
        if e:
            return e
        try:
            offset = max(0, int(request.query_params.get("offset", 0)))
            count = request.query_params.get("count")
            count = None if count is None else max(0, int(count))
        except ValueError:
            return err("offset and count must be numbers")
        # with=label,penn: the anchor's label as written, and its subtree
        # on one line (Annotald's tips)
        extra = [w for w in request.query_params.get("with", "").split(",") if w.strip()]
        bad = [w for w in extra if w not in ("label", "penn")]
        if bad:
            return err(f"'with' takes label and penn, not {', '.join(bad)}")
        columns = ["file", "position", "ref", "path"] + [w for w in ("label", "penn") if w in extra]
        out = {"total": len(job.result), "offset": offset, "corpus": job.corpus_id,
               "columns": columns,
               "places": job.result.places(offset, count, "label" in extra, "penn" in extra)}
        return JSONResponse(out)

    def api_summary(request):
        job, e = _done(request)
        if e:
            return e
        try:
            return JSONResponse(summarize(job.result, request.query_params.get("group_by") or None))
        except ValueError as ex:
            return err(str(ex))

    def api_tsv(request):
        job, e = _done(request)
        if e:
            return e
        name = f"{job.corpus_id}-{time.strftime('%Y%m%d-%H%M%S', time.localtime(job.finished))}.tsv"
        headers = {"Content-Disposition": f'attachment; filename="{name}"'}
        media = "text/tab-separated-values; charset=utf-8"
        if not len(job.result):
            return Response("", media_type=media, headers=headers)
        # sent piece by piece as it is read from the index
        return StreamingResponse(job.result.iter_tsv(), media_type=media, headers=headers)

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
        Route("/api/jobs/{job_id}/tsv", api_tsv),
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

    @contextlib.asynccontextmanager
    async def lifespan(app):
        yield
        stop_cleaning.set()
        jobs.shutdown()
        lookups.shutdown(wait=False)

    async def add_headers(request, call_next):
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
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
