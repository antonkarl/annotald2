"""Command line interface (also as `treebankstudio`).

    treebankstudio                                     start (or find) the user's server, open the browser
    treebankstudio stop | status                       the user's server
    treebankstudio corpus add ~/corpora/mine           describe and index a folder of .psd files
    treebankstudio corpus reindex mine                 rebuild after the files changed
    tbs index manifests/icepahc-v2024.03.toml          build index/icepahc-v2024.03.duckdb
    tbs query -c icepahc-v2024.03 q.pacql > results.psd   each result's anchor as a tree
    tbs query -c ... -f trees q.pacql > results.psd        the whole trees
    tbs query -c ... -f tsv q.pacql > results.tsv          a table, the same results in the same order
    tbs query -c ... q.pacql --format count
    tbs info index/icepahc-v2024.03.duckdb
    tbs serve --open                                   web interface on http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import __version__


def _index(args):
    from .indexer import build_index
    from .manifest import Manifest, ManifestError
    from .psd import PsdError
    try:
        m = Manifest.load(args.manifest)
        out = Path(args.output) if args.output else Path("index") / f"{m.id}.duckdb"
        info = build_index(m, out, progress=not args.quiet)
    except (ManifestError, PsdError) as e:
        sys.exit(f"cannot index: {e}")
    print(f"{m.id}: {info['files']} files, {info['trees']} trees, {info['nodes']} nodes, "
          f"{info['bytes'] / 1e6:.0f} MB, {info['seconds']} s -> {out}", file=sys.stderr)
    _print_checks(info.get("checks", {}), sys.stderr)


def _print_checks(checks, out, examples=2):
    """Corpus checks found while indexing (see indexer.Checks)."""
    if not checks:
        print("checks: no problems found", file=out)
        return
    print("checks:", file=out)
    for kind, c in sorted(checks.items(), key=lambda kv: -kv[1]["count"]):
        print(f"  {c['count']:8,}  {c['description']}", file=out)
        for e in c["examples"][:examples]:
            print(f"            e.g. {e}", file=out)


def _check(args):
    """Run a folder of checks (PaCQL queries) on .psd files; one line per hit."""
    from .check import check_text, load_checks
    from .manifest import Manifest

    checks = load_checks(args.checks)
    if not checks:
        sys.exit(f"no .pacql files in {args.checks}")
    manifest = Manifest.load(args.manifest) if args.manifest else None
    total = 0
    for f in args.files:
        text = Path(f).read_text(encoding="utf-8")
        res = check_text(text, [(n, q) for n, _, q in checks], manifest, base=args.checks)
        for name, err in res["errors"].items():
            print(f"{f}: check {name} failed: {err}", file=sys.stderr)
        desc = {n: d for n, d, _ in checks}
        for h in res["hits"]:
            print(f"{f}\ttree {h['tree'] + 1}\t{h['check']}\t{desc[h['check']]}")
        total += len(res["hits"])
    print(f"{total} problems in {len(args.files)} files", file=sys.stderr)
    sys.exit(1 if total else 0)


def _check_server(args):
    from .check import serve_stdio
    from .manifest import Manifest

    serve_stdio(Manifest.load(args.manifest) if args.manifest else None)


def _query(args):
    from .engine import Corpus, QueryCancelled
    from .pacql import DEFAULT, LEGACY, PacqlError

    from .pacql import local_definitions
    stdin = args.query in (None, "-")
    text = sys.stdin.read() if stdin else Path(args.query).read_text(encoding="utf-8")
    # define: FILE is read relative to the query file (stdin: the current folder)
    files = local_definitions(Path.cwd() if stdin else Path(args.query).resolve().parent)
    from .treeout import resolve_corpus
    try:
        path = resolve_corpus(args.corpus)
    except LookupError as e:
        sys.exit(str(e))
    args.query_text, args.query_file = text, None if stdin else str(Path(args.query).resolve())
    with Corpus(path, threads=args.threads, memory_limit=args.memory_limit) as corpus:
        _run_query(args, text, corpus, LEGACY if args.legacy else DEFAULT, files)


def _run_query(args, text, corpus, dialect, define_files=None):
    from .engine import QueryCancelled, compile_query
    from .pacql import PacqlError
    show = sys.stderr.isatty() and not args.quiet

    def progress(p):
        print(f"\r{p:5.1f}%", end="", file=sys.stderr, flush=True)

    t = time.perf_counter()
    try:
        q = corpus.parse(text, dialect, define_files)
        if not args.quiet:
            # the notices the web page shows under the query box: a
            # definition given twice, patterns that match nothing, ...
            from .engine import query_notes
            for note in query_notes(corpus, q, dialect, limit=20):
                print(f"note: {note}", file=sys.stderr)
        if args.sql:
            print(compile_query(corpus, q, dialect)[0])
            return
        rs = corpus.run(q, dialect, timeout=args.timeout, on_progress=progress if show else None)
    except PacqlError as e:
        sys.exit(f"query error: {e}")
    except QueryCancelled as e:
        sys.exit(f"\n{e}. Try narrowing the labels in the query, or raise --timeout.")
    if show:
        print("\r", end="", file=sys.stderr)

    out = sys.stdout
    if args.format == "count":
        print(len(rs), file=out)
    elif args.format == "keys":
        header, rows = rs.keys()
        out.write("\n".join("\t".join(r) for r in [header] + rows) + "\n")
    elif args.format in ("anchors", "trees"):
        from .treeout import write
        write(rs, out, args.format, getattr(args, "query_text", text), getattr(args, "query_file", None),
              legacy=bool(args.legacy))
    else:
        if len(rs):
            for piece in rs.iter_tsv():
                out.write(piece)
    if not args.quiet:
        print(f"{len(rs)} results in {time.perf_counter() - t:.2f} s", file=sys.stderr)


def _stats(args):
    from .web.stats import render_text, summarize
    if not Path(args.log_dir).is_dir():
        sys.exit(f"no log directory {args.log_dir}")
    print(render_text(summarize(args.log_dir, args.days)), end="")


def _info(args):
    from .engine import Corpus
    with Corpus(args.corpus) as c:
        i = c.info
        print(f"{i['name']} {i['version']} ({i['corpus_id']})\nlicense: {i['license']}\n"
              f"{i['files']} files, {i['trees']} trees, {i['nodes']} nodes; built {i['built']}\n"
              f"text attributes: {', '.join(a for a in c.text_attributes if a not in c.tree_attributes)}")
        if c.tree_attributes:
            print(f"tree attributes: {', '.join(c.tree_attributes)}")
        _print_checks(c.checks, sys.stdout, examples=5)


def _serve_local(args):
    """The per-user local server: the user's
    corpora, a token, a free port, server.json while it runs, stopping when
    unused. Started detached by local.ensure_server, not by hand."""
    import os
    import secrets
    import signal
    import socket

    import uvicorn

    from . import __version__, local
    from .web.localmode import LocalSession
    from .web.server import create_app

    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", args.port))
    except OSError:
        sock.bind(("127.0.0.1", 0))           # the port asked for is taken: any free one
    sock.listen(128)
    port = sock.getsockname()[1]
    session = LocalSession(token=secrets.token_urlsafe(24), version=__version__,
                           idle=args.idle * 60, port=port)
    idx = local.index_dir()
    idx.mkdir(parents=True, exist_ok=True)
    app = create_app(idx, max_running=args.workers, timeout=args.timeout or None,
                     include_licensed=True, worker_memory=args.worker_memory,
                     worker_spill=args.worker_spill, heavy_workers=args.heavy_workers,
                     heavy_memory=args.heavy_memory, heavy_spill=args.heavy_spill,
                     max_results=args.max_results, per_minute=1000, per_client=8,
                     log_dir=None, local=session)
    config = uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3)
    server = uvicorn.Server(config)
    session.on_stop = lambda: setattr(server, "should_exit", True)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    local.write_server_file({"pid": os.getpid(), "port": port, "version": __version__,
                             "token": session.token, "started": started, "code": local.code_stamp(),
                             "start": os.environ.get(local.START_MARK)})
    n = len(app.state.corpora)
    print(f"Treebank Studio {__version__}: {n} {'corpus' if n == 1 else 'corpora'}, "
          f"http://127.0.0.1:{port}/ (pid {os.getpid()}); stops after {args.idle:g} minutes unused",
          flush=True)
    signal.signal(signal.SIGTERM, lambda *_: session.stop("ended by a signal (TERM)"))
    try:
        server.run(sockets=[sock])
    finally:
        local.remove_server_file(os.getpid())
        why = session.why or "Ctrl+C or an error"
        local.write_last_stop({"stopped": time.strftime("%Y-%m-%dT%H:%M:%S"), "why": why,
                               "version": __version__, "pid": os.getpid()})
        print(f"Stopped ({why}).", flush=True)


def _serve(args):
    if args.local:
        return _serve_local(args)
    import threading
    import webbrowser

    import uvicorn

    from .web.server import create_app
    import os
    import socket
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((args.host, args.port))
        except OSError:
            sys.exit(f"http://{args.host}:{args.port}/ is already in use: Treebank Studio is probably "
                     "still running (a server suspended with Ctrl+Z also keeps its address).\n"
                     "Stop it with ./stop.sh in the program's folder, or start this one on another "
                     "port: --port 8766")
    app = create_app(Path(args.index_dir), max_running=args.workers,
                     timeout=args.timeout or None, memory_limit=args.memory_limit,
                     include_licensed=args.include_licensed, worker_memory=args.worker_memory,
                     worker_spill=args.worker_spill, heavy_workers=args.heavy_workers,
                     heavy_memory=args.heavy_memory, heavy_spill=args.heavy_spill,
                     heavy_after=args.heavy_after, quick_max=args.quick_max,
                     max_heavy_queue=args.max_heavy_queue,
                     max_results=args.max_results, per_minute=args.per_minute,
                     per_client=args.per_client, max_queue=args.max_queue,
                     net_per_minute=args.net_per_minute, net_concurrent=args.net_concurrent,
                     net_heavy=args.net_heavy,
                     log_dir=Path(args.log_dir) if args.log_dir else None,
                     stats_key=os.environ.get("TBS_STATS_KEY") or None,
                     trust_proxy=args.behind_proxy, drafts=args.drafts)
    if not app.state.corpora:
        sys.exit(f"no indexes in {args.index_dir}; build one with 'tbs index <manifest>'")
    url = f"http://{args.host}:{args.port}/"
    n = len(app.state.corpora)
    print(f"Treebank Studio: {n} {'corpus' if n == 1 else 'corpora'}, {url}", file=sys.stderr)
    if args.open:
        t = threading.Timer(1.0, lambda: webbrowser.open(url))
        t.daemon = True
        t.start()
    # at most 3 s for requests still open (a page waiting for a query) when
    # Ctrl+C comes; then the workers are stopped (the app's lifespan)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", timeout_graceful_shutdown=3)
    # a second Ctrl+C while Python finishes would only print a traceback
    # ("Exception ignored in threading._shutdown: KeyboardInterrupt")
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    print("Stopped.", file=sys.stderr)


def _clean(args):
    from . import cleanup
    found = cleanup.leftovers(args.index_dir)
    sizes = {p: cleanup._size(p) for p in found}
    for p in found:
        print(f"{cleanup.human(sizes[p]):>9}  {p}")
    total = cleanup.human(sum(sizes.values()))
    if args.dry_run:
        print(f"{len(found)} leftovers, {total}; nothing deleted (--dry-run)")
    else:
        cleanup.remove(found)
        print(f"{len(found)} leftovers deleted, {total}" if found else "nothing to delete")


def _start(args, parser):
    """The user's own Treebank Studio: find the running server or start one
    in the background, then open the browser on it. Closing the browser does
    not stop the server; it stops by itself when unused, or with
    `treebankstudio stop`."""
    import json
    import webbrowser

    from . import local
    prog = parser.prog
    idx = local.index_dir()
    if not any(idx.glob("*.duckdb")) and not args.json:
        sys.exit("Treebank Studio has no corpora yet. Add a folder of .psd files:\n"
                 f"  {prog} corpus add /path/to/folder\n"
                 f"then start it again with: {prog}")
    try:
        info = local.ensure_server(port=args.port or 0)
    except local.LocalError as e:
        sys.exit(str(e))
    url = f"http://127.0.0.1:{info['port']}/"
    if args.json:              # for programs such as Annotald
        print(json.dumps({"url": url, "port": info["port"], "token": info["token"], "pid": info["pid"],
                          "version": info["hello"].get("version")}))
        return
    print(f"Treebank Studio is running at {url}\n"
          f"It stops by itself after {local.IDLE_MINUTES} minutes unused, or with: {prog} stop",
          file=sys.stderr)
    if not args.no_browser:
        webbrowser.open(f"{url}?token={info['token']}")


def _stop(args):
    from . import local
    info = local.running_server()
    if not info:
        stuck = local.stuck_server()
        if stuck:                  # running but not answering: ended by a signal
            local.stop_server(stuck, wait=0)
            print(f"Stopped Treebank Studio (pid {stuck['pid']}; it was not answering).", file=sys.stderr)
            return
        print(local.not_running_message(), file=sys.stderr)
        local.server_file().unlink(missing_ok=True)       # left by a crashed server
        return
    local.stop_server(info, why="treebankstudio stop")
    print(f"Stopped Treebank Studio (pid {info['pid']}).", file=sys.stderr)


def _status(args):
    import json

    from . import local
    info = local.running_server()
    if args.json:
        out = {"running": bool(info), **({k: v for k, v in info.items() if k != "token"} if info else {})}
        if not info:
            out["last_stop"] = local.read_last_stop()
            stuck = local.stuck_server()
            if stuck:
                out["not_answering"] = {"pid": stuck["pid"], "port": stuck["port"]}
        print(json.dumps(out))
        return
    if not info:
        stuck = local.stuck_server()
        if stuck:
            print(f"Treebank Studio (pid {stuck['pid']}) is running but not answering; "
                  f"'treebankstudio stop' ends it. Log: {local.log_file()}")
        else:
            print(local.not_running_message())
        return
    h = info["hello"]
    print(f"Treebank Studio {h['version']} is running at http://127.0.0.1:{info['port']}/ "
          f"(pid {info['pid']}, since {h['started'].replace('T', ' ')})")
    print(f"corpora: {', '.join(h['corpora']) or 'none'}")
    print(f"queries running: {h['active_jobs']}")
    print(f"stops after {h['idle_minutes']:g} minutes unused; log: {local.log_file()}")


def _each(which: str, do) -> None:
    """Do something for one corpus, or for each ('all'): one that fails is
    reported and the others go on; the failures are listed at the end, and
    the command ends with an error if there were any."""
    from . import local
    from .manifest import ManifestError
    from .psd import PsdError
    if which != "all":
        do(which)
        return
    failed = []
    for cid in [c for c, _, _ in local.listing()]:
        try:
            do(cid)
        except (local.LocalError, ManifestError, PsdError) as e:
            print(f"{cid}: not done: {e}", file=sys.stderr)
            failed.append(cid)
    if failed:
        sys.exit(f"Not done for {len(failed)} corpus{'' if len(failed) == 1 else 'es'}: {', '.join(failed)} "
                 "(see above)")


def _corpus(args):
    from . import local
    try:
        if args.action == "add":
            for cid, info in local.add_any(args.folder, name=args.name, corpus_id=args.id, quiet=args.quiet):
                print(f"{cid}: {info['files']} files, {info['trees']} trees -> {local.index_dir()}", file=sys.stderr)
                _print_checks(info.get("checks", {}), sys.stderr)
                print(f"Added as '{cid}': use this name to reindex or remove it "
                      f"(e.g. corpus reindex {cid}); corpus list shows all.", file=sys.stderr)
        elif args.action == "reindex":
            def one(cid):
                info = local.reindex(cid, quiet=args.quiet)
                print(f"{cid}: {info['files']} files, {info['trees']} trees, {info['seconds']} s", file=sys.stderr)
                _print_checks(info.get("checks", {}), sys.stderr)
            _each(args.id, one)
        elif args.action == "list":
            rows = local.listing()
            if not rows:
                print("No corpora yet. Add one with: treebankstudio corpus add /path/to/folder")
            for cid, e, ok in rows:
                print(f"{cid}\t{e['folder']}\tindexed {e.get('indexed', '?')}" + ("" if ok else "\t(index missing: reindex)"))
            print(f"(indexes in {local.index_dir()})", file=sys.stderr)
        elif args.action == "remove":
            folder = local.remove(args.id)
            print(f"Removed {args.id} (its files in {folder} are untouched)", file=sys.stderr)
    except local.LocalError as e:
        sys.exit(str(e))
    except Exception as e:          # a corpus that cannot be read: say so, without a traceback
        from .manifest import ManifestError
        from .psd import PsdError
        if isinstance(e, (ManifestError, PsdError)):
            sys.exit(f"cannot index: {e}")
        raise


def main(argv=None):
    import os
    prog = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else "tbs"
    if prog not in ("tbs", "treebankstudio"):
        prog = "tbs"
    p = argparse.ArgumentParser(prog=prog, description="Treebank Studio: search parsed corpora with PaCQL. "
                                f"Without a command: start it with your corpora ({prog} start).")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers()

    s = sub.add_parser("start", help="start Treebank Studio with your corpora (or find it running) "
                       "and open the browser")
    s.add_argument("--port", type=int, default=None, help="port to use if it starts (default: any free one)")
    s.add_argument("--no-browser", action="store_true", help="do not open a browser")
    s.add_argument("--json", action="store_true",
                   help="print where it runs as JSON (url, port, token, pid), for other programs")
    s.set_defaults(func=lambda a: _start(a, p))

    s = sub.add_parser("stop", help="stop your Treebank Studio")
    s.set_defaults(func=_stop)

    s = sub.add_parser("status", help="whether your Treebank Studio is running, where, and with what")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=_status)

    s = sub.add_parser("corpus", help="add, reindex, list or remove your corpora")
    cs = s.add_subparsers(dest="action", required=True)
    c = cs.add_parser("add", help="describe a folder of .psd files and index it (known corpora, "
                      "such as the PPCHE releases, are recognized; their parent folder adds them all)")
    c.add_argument("folder")
    c.add_argument("--name", help="a name to show (default: the folder's name)")
    c.add_argument("--id", help="short name used to reindex or remove it (default: from --name, "
                   "or from the folder's name, skipping names such as 'finished')")
    c.add_argument("-q", "--quiet", action="store_true")
    c = cs.add_parser("reindex", help="rebuild a corpus's index after its files changed ('all': every corpus)")
    c.add_argument("id")
    c.add_argument("-q", "--quiet", action="store_true")
    cs.add_parser("list", help="the corpora you have added")
    c = cs.add_parser("remove", help="forget a corpus and delete its index (not its files)")
    c.add_argument("id")
    s.set_defaults(func=_corpus)

    s = sub.add_parser("index", help="build a search index from a corpus manifest")
    s.add_argument("manifest")
    s.add_argument("-o", "--output", help="index file (default: index/<corpus id>.duckdb)")
    s.add_argument("-q", "--quiet", action="store_true")
    s.set_defaults(func=_index)

    s = sub.add_parser("query", help="run a PaCQL query, write the results (trees or TSV) to stdout")
    s.add_argument("query", nargs="?", help="query file ('-' or omitted: read stdin)")
    s.add_argument("-c", "--corpus", required=True,
                   help="a corpus id (tbs corpus list) or an index file (.duckdb)")
    s.add_argument("-f", "--format", choices=["anchors", "trees", "tsv", "count", "keys"], default="anchors",
                   help="anchors (default): each result's anchor as a tree, in a .psd file with "
                        "comments; trees: the same with each result's whole tree; tsv: a table, one "
                        "row per result in the same order; count: the number of results; keys: "
                        "file, tree and anchor of each result")
    s.add_argument("--legacy", action="store_true",
                   help="reproduce treebankstudio.org (2015) behavior, quirks included")
    s.add_argument("--timeout", type=float, default=None, help="stop after this many seconds")
    s.add_argument("--memory-limit", default=None, help="e.g. 4GB (larger queries spill to disk)")
    s.add_argument("--threads", type=int, default=None)
    s.add_argument("--sql", action="store_true", help="print the generated SQL instead of running")
    s.add_argument("-q", "--quiet", action="store_true")
    s.set_defaults(func=_query)

    s = sub.add_parser("check", help="run checks (a folder of .pacql files) on .psd files, list the problems")
    s.add_argument("files", nargs="+", help=".psd files")
    s.add_argument("--checks", required=True, help="folder of .pacql files, one check each")
    s.add_argument("-m", "--manifest", help="the corpus manifest, for its format settings (punctuation, CODE, lemmas)")
    s.set_defaults(func=_check)

    s = sub.add_parser("check-server", help="answer check requests from an annotation tool (JSON lines on stdin/stdout)")
    s.add_argument("-m", "--manifest", help="the corpus manifest, for its format settings")
    s.set_defaults(func=_check_server)

    s = sub.add_parser("serve", help="start the web interface")
    s.add_argument("--index-dir", default="index", help="directory with .duckdb indexes")
    s.add_argument("--host", default="127.0.0.1",
                   help="address to listen on (default: this computer only)")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--open", action="store_true", help="open a browser")
    s.add_argument("--workers", type=int, default=2, help="query workers in the quick lane")
    s.add_argument("--heavy-workers", type=int, default=1,
                   help="query workers for large queries (0: no heavy lane)")
    s.add_argument("--timeout", type=float, default=120, help="seconds per query (0: no limit)")
    s.add_argument("--heavy-after", type=float, default=2.0,
                   help="seconds after which a query counts as large and moves to the heavy lane")
    s.add_argument("--quick-max", type=float, default=10.0,
                   help="seconds a large query may go on in the quick lane while the heavy lane is full")
    s.add_argument("--max-heavy-queue", type=int, default=10, help="large queries waiting at most")
    s.add_argument("--memory-limit", default=None, help="for displaying results, per index, e.g. 4GB")
    s.add_argument("--worker-memory", default="2GB", help="memory per quick worker (DuckDB limit)")
    s.add_argument("--worker-spill", default="4GB", help="disk a quick worker's query may spill to")
    s.add_argument("--heavy-memory", default="2GB", help="memory per heavy worker (DuckDB limit)")
    s.add_argument("--heavy-spill", default="10GB", help="disk a large query may spill to")
    s.add_argument("--max-results", type=int, default=1_000_000, help="results per query")
    s.add_argument("--per-minute", type=int, default=30, help="queries per minute per visitor (browser)")
    s.add_argument("--per-client", type=int, default=2, help="queries at the same time per visitor (browser)")
    s.add_argument("--net-per-minute", type=int, default=600,
                   help="queries per minute from one network (address, or IPv6 /64)")
    s.add_argument("--net-concurrent", type=int, default=40,
                   help="queries at the same time from one network")
    s.add_argument("--net-heavy", type=int, default=3, help="large queries at the same time from one network")
    s.add_argument("--max-queue", type=int, default=200, help="quick-lane queries running or waiting in all")
    s.add_argument("--log-dir", default="logs",
                   help="usage log (page views, queries; no addresses); '' to disable. "
                        "The /stats page needs the key in TBS_STATS_KEY, or a visit from this computer")
    s.add_argument("--behind-proxy", action="store_true",
                   help="take visitor addresses from X-Forwarded-For (only behind a reverse proxy)")
    s.add_argument("--drafts", action="store_true",
                   help="also serve documentation pages marked as drafts, with the author's "
                        "memos (for writing the documentation; never on the public server)")
    s.add_argument("--include-licensed", action="store_true",
                   help="also offer licensed corpora (access = \"licensed\" in the manifest); "
                        "for use on your own computer only")
    s.add_argument("--local", action="store_true",
                   help="the per-user server with your own corpora (started by 'start'; "
                        "a token, stops when unused)")
    s.add_argument("--idle", type=float, default=30,
                   help="with --local: minutes unused before it stops (default 30)")
    s.set_defaults(func=_serve)

    s = sub.add_parser("stats", help="usage statistics from the server's log")
    s.add_argument("--log-dir", default="logs")
    s.add_argument("--days", type=int, default=30)
    s.set_defaults(func=_stats)

    s = sub.add_parser("clean", help="delete temporary files left by killed or interrupted runs")
    s.add_argument("--index-dir", default="index", help="directory with .duckdb indexes")
    s.add_argument("-n", "--dry-run", action="store_true", help="only list what would be deleted")
    s.set_defaults(func=_clean)

    s = sub.add_parser("info", help="describe an index")
    s.add_argument("corpus")
    s.set_defaults(func=_info)

    args = p.parse_args(argv)
    if not hasattr(args, "func"):           # no command: start
        args = p.parse_args(["start"])
    try:
        args.func(args)
    except BrokenPipeError:
        # output piped into e.g. `head`, which stopped reading: not an error
        import os
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(0)


if __name__ == "__main__":
    main()
