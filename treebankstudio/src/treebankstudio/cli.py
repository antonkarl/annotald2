"""Command line interface (also as `treebankstudio`).

    treebankstudio                                     start (or find) the user's server, open the browser
    treebankstudio stop | status                       the user's server
    treebankstudio corpus add ~/corpora/mine           describe and index a folder of .psd files
    treebankstudio corpus reindex mine                 rebuild after the files changed
    tbs index manifests/icepahc-v2024.03.toml          build index/icepahc-v2024.03.duckdb
    tbs query -c icepahc-v2024.03 q.pacql > results.psd   each result's anchor as a tree
    tbs query -c ... -f trees q.pacql > results.psd        the whole trees
    tbs query -c ... -f tsv q.pacql > results.tsv          a table, the same results in the same order
    tbs query -c ... -f xlsx q.pacql -o results.xlsx       that table for Excel, with the trees
    tbs query -c ... q.pacql --format count
    tbs info index/icepahc-v2024.03.duckdb
    tbs serve --open                                   web interface on http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import os
import sys
import time
from pathlib import Path

from . import __version__
from .errors import BOM, IndexProblem, UserError, os_message, read_text, whole_number


# -- asking, and opening an index ------------------------------------------------

def _interactive() -> bool:
    """Whether there is someone to ask: not in a pipe or a script. What is
    asked goes to stderr; stdout is for results."""
    try:
        return sys.stdin.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):           # no stdin, or a closed one
        return False


def _ask(question: str) -> bool:
    """Yes is the default; the end of the input (Ctrl+D) is no."""
    print(f"{question} [Y/n] ", end="", file=sys.stderr, flush=True)
    answer = sys.stdin.readline()
    if not answer:
        print(file=sys.stderr)
        return False
    return answer.strip().lower() in ("", "y", "yes")


def _ask_no(question: str) -> bool:
    """No is the default: for a question whose yes undoes something."""
    print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _rebuild(cid: str):
    from . import local
    print(f"Rebuilding {cid} ...", file=sys.stderr)
    info = local.reindex(cid)
    print(f"{cid}: {info['files']} files, {info['trees']} trees, {info['seconds']} s", file=sys.stderr)


def _open_corpus(name: str, **settings):
    """The index of -c (a corpus id or an index file). One of the user's that
    has to be rebuilt first (an older version, a damaged file): asks whether to
    do it now."""
    from . import indexfiles, local
    from .engine import Corpus
    from .treeout import resolve_corpus
    try:
        path = resolve_corpus(name)
    except LookupError as e:
        raise UserError(str(e)) from None
    try:
        return Corpus(path, **settings)
    except IndexProblem as e:
        if not (e.rebuildable and _interactive()):
            raise
        cid = e.corpus_id
        print(_why(cid, e), file=sys.stderr)
        if not _ask("Rebuild it now?"):
            sys.exit(f"Not rebuilt. To do it later: treebankstudio corpus reindex {cid}")
    _rebuild(cid)
    return Corpus(indexfiles.current_of(local.index_dir(), cid), **settings)


WHY = {"old": "was built by an older version of Treebank Studio", "damaged": "is damaged",
       "newer": "was built by a newer version of Treebank Studio", "unreadable": "cannot be read (no permission)",
       "busy": "is being written by another program", "missing": "is missing"}


def _why(cid: str, e: IndexProblem) -> str:
    return f"The index of {cid} {WHY[e.kind]}, so it cannot be searched."


def _problems() -> dict:
    """The user's corpora that cannot be searched (local.index_problems); a
    damaged list of corpora is reported, and does not keep the program from starting."""
    from . import local
    try:
        return local.index_problems()
    except UserError as e:
        print(e, file=sys.stderr)
        return {}


def _rebuild_hint(problems: dict) -> str:
    """The command that rebuilds these corpora ('' if none can be)."""
    ids = [cid for cid, e in problems.items() if e.rebuildable]
    if not ids:
        return ""
    return f"To rebuild {'it' if len(ids) == 1 else 'them'}: " + (
        f"treebankstudio corpus reindex {ids[0]}" if len(ids) == 1 else "treebankstudio corpus reindex all")


def _index(args):
    from .indexer import build_index
    from .manifest import Manifest, ManifestError
    from .psd import PsdError
    try:
        m = Manifest.load(args.manifest)
        out = Path(args.output) if args.output else Path("index") / f"{m.id}.duckdb"
        info = build_index(m, out, progress=not args.quiet, processes=None)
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
    """Run a folder of checks (PaCQL queries) on files and folders; one line
    per problem. What can be said of a check from its query alone comes
    first, once (check.form_hints); what a check's patterns match nothing of
    in all the files, at the end, on a few thousand trees or more."""
    from . import filesearch
    from .check import check_text, form_hints, load_checks
    from .files import file_order

    checks = load_checks(args.checks)
    if not checks:
        sys.exit(f"no .pacql files in {args.checks}")
    if args.manifest:
        from .manifest import Manifest
        Manifest.load(args.manifest)           # a settings file that cannot be read: say so first
    # each argument on its own: one that is not there is reported and the
    # others are checked. Files in one order however they were given
    found: dict[Path, Path] = {}
    folders: list[Path] = []
    not_read: list[Path] = []
    unread = 0
    for arg in args.files:
        try:
            paths, dirs = filesearch.gather([arg], args.recursive, not_read)
        except filesearch.FileSearchError as e:
            print(f"{arg}: not checked: {e}", file=sys.stderr)
            unread += 1
            continue
        if not paths:
            print(f"{arg}: not checked: no files with trees", file=sys.stderr)
            unread += 1
        for f in paths:
            found.setdefault(f.resolve(), f)
        folders += dirs
    files = [found[k] for k in sorted(found, key=file_order)]
    if not files:
        sys.exit("no files to check")
    if not_read and not args.quiet:
        print(f"note: {filesearch.not_read_note(not_read)}", file=sys.stderr)
    settings = _files_settings(args, files, folders)
    manifest = filesearch.manifest_of(settings)

    broken, notes = form_hints([(n, q) for n, _, q in checks], args.checks)
    for name, err in broken.items():
        print(f"check {name} failed: {err}", file=sys.stderr)
    if not args.quiet:
        for name, said in notes.items():
            for note in said:
                print(f"note: check {name}: {note}", file=sys.stderr)
    run = [(n, q) for n, _, q in checks if n not in broken]
    desc = {n: d for n, d, _ in checks}

    total = trees = bad_files = 0
    failed: dict[tuple[str, str], int] = {}
    nothing: dict[str, list[str]] = {}            # check -> what matches nothing in every file so far
    for f in files:
        try:
            text = read_text(f)
            res = check_text(text, run, manifest, base=args.checks, content=True) if run else None
        except UserError as e:                 # the other files are checked all the same
            print(f"{f}: not checked: {str(e).removeprefix('<string>: ')}", file=sys.stderr)
            unread += 1
            bad_files += 1
            continue
        if res is None:
            continue
        trees += res["trees"]
        for name, err in res["errors"].items():
            if (name, err) not in failed:
                print(f"{f}: check {name} failed: {err}", file=sys.stderr)
            failed[(name, err)] = failed.get((name, err), 0) + 1
        for name, said in res["content"].items():
            nothing[name] = [n for n in nothing.get(name, said) if n in said]
        ids = _tree_ids(text, manifest.id_label) if res["hits"] else []
        for h in res["hits"]:
            # always five columns, the ID's empty for a tree without one
            tid = ids[h["tree"]] if h["tree"] < len(ids) else ""
            print(f"{f}\ttree {h['tree'] + 1}\t{tid}\t{h['check']}\t{desc[h['check']]}")
        total += len(res["hits"])
    for (name, _), n in failed.items():
        if n > 1:
            print(f"check {name} failed the same way in {n - 1} more files", file=sys.stderr)
    if not args.quiet and trees >= CONTENT_FROM:
        # on a few files, a label they lack is no mistake in a check
        for name, said in nothing.items():
            for note in said:
                print(f"note: check {name}: {note}", file=sys.stderr)
    print(f"{total} problems in {len(files) - bad_files} files"
          + (f"; {unread} not checked (see above)" if unread else "")
          + (f"; {len(broken) + len({n for n, _ in failed})} checks failed (see above)" if broken or failed else ""),
          file=sys.stderr)
    sys.exit(1 if total or unread or broken or failed else 0)


# the notes about patterns that match nothing in the files checked come from
# this many trees: about one longer text
CONTENT_FROM = 1000


def _tree_ids(text: str, id_label: str) -> list[str]:
    """The ID of each tree of a text ("" for one without), as in the tree
    numbers of check_text."""
    from .psd import parse_trees

    def tree_id(raw):
        for child in raw[1:]:
            if isinstance(child, list) and child[0] == id_label and len(child) == 2 and isinstance(child[1], str):
                return child[1]
        return ""
    return [tree_id(raw) for raw in parse_trees(text)]


def _check_server(args):
    from .check import serve_stdio
    from .manifest import Manifest

    serve_stdio(Manifest.load(args.manifest) if args.manifest else None)


def _query(args):
    import duckdb

    from .pacql import DEFAULT, LEGACY, local_definitions
    if args.corpus and args.files:
        raise UserError("give either a corpus (-c) or files to search, not both")
    if not args.corpus and not args.files:
        raise UserError("say what to search: a corpus with -c CORPUS, or files, folders or patterns after the "
                        "query file (tbs query QUERY FILE ...)")
    if args.corpus and (args.like or args.manifest or args.recursive):
        raise UserError("--like, -m and --recursive are for searching files, not a corpus (-c)")
    if args.like and args.manifest:
        raise UserError("give either --like or -m, not both")
    if args.format == "xlsx" and not args.out:
        raise UserError("-f xlsx writes an Excel file: say which with -o, e.g. -o results.xlsx")
    if args.by and args.format != "summary":
        raise UserError("--by is for -f summary: the attribute to count by")
    if args.sample and args.format in ("count", "summary"):
        raise UserError(f"--sample draws results to look at; -f {args.format} counts them all")
    stdin = args.query in (None, "-")
    # a query file is read before the index is opened, and perhaps rebuilt;
    # standard input after it, since a question may come first
    text = None if stdin else read_text(args.query)
    # define: FILE is read relative to the query file (stdin: the current folder)
    files = local_definitions(Path.cwd() if stdin else Path(args.query).resolve().parent)
    dialect = LEGACY if args.legacy else DEFAULT
    # as given, with '/', or only its name: no folders of this computer in the output
    args.query_file = None if stdin else (Path(args.query).name if Path(args.query).is_absolute()
                                          else Path(args.query).as_posix())
    try:
        if args.files:
            paths, folders = _search_files(args)
            if stdin:
                text = _read_stdin()
            args.query_text = text
            _query_files(args, text, paths, folders, dialect, files)
            return
        with _open_corpus(args.corpus, threads=args.threads, memory_limit=args.memory_limit) as corpus:
            if stdin:
                text = _read_stdin()
            args.query_text = text
            _check_out(args, [])
            _run_query(args, text, corpus, dialect, files)
    except duckdb.OutOfMemoryException:
        sys.exit("The query needs more memory or disk space than it may use. Try narrowing the labels in the "
                 "query" + (f", or raise --memory-limit (now {args.memory_limit})." if args.memory_limit else "."))


def _search_files(args):
    """The files after the query, and the folders among them."""
    from .filesearch import gather, not_read_note
    not_read: list[Path] = []
    paths, folders = gather(args.files, args.recursive, not_read)
    if not paths:
        raise UserError("no files to search")
    if not_read and not args.quiet:
        print(f"note: {not_read_note(not_read)}", file=sys.stderr)
    _check_out(args, paths, folders)
    return paths, folders


def _check_out(args, paths, folders=()):
    """-o must not be one of the files searched; in a folder searched, it is
    searched next time too."""
    if not args.out:
        return
    out = Path(args.out).expanduser().resolve()
    if out.is_dir():
        raise UserError(f"-o {args.out} is a folder; give a file name")
    if any(out == p.resolve() for p in paths):
        raise UserError(f"-o {args.out} is one of the files searched; give another file name")
    if not args.quiet and any(out.parent == f or (args.recursive and f in out.parents) for f in folders) \
            and out.suffix in (".psd", ".txt"):
        print(f"note: {args.out} is in a folder searched here, so searching that folder again searches it too",
              file=sys.stderr)


def _files_settings(args, paths, folders):
    """How to read files that have no index (tbs query FILES, tbs check):
    as -m or --like says, else the folder's treebankstudio.toml, else a
    file's header, else as the files look. Says which unless -q."""
    from . import filesearch
    how = None
    if args.manifest:
        from .manifest import Manifest
        settings = filesearch.of_manifest(Manifest.load(args.manifest))
    elif args.like:
        from .engine import Corpus
        from .treeout import resolve_corpus
        try:
            index = resolve_corpus(args.like)
        except LookupError as e:
            raise UserError(f"--like: {e}") from None
        with Corpus(index) as c:
            settings = filesearch.of_index(c.info)
    else:
        # the same as the check server's settings_for (Annotald)
        found = filesearch.reading_settings(paths, folders, getattr(args, "recursive", False))
        settings, how = found["settings"], found["how"]
        if found["kind"] == "guessed":
            how += "; to set it, give --like CORPUS or -m CORPUS.toml"
    if how and not args.quiet:
        print(f"note: reading the files with {filesearch.describe(settings)} ({how})", file=sys.stderr)
    return settings


def _query_files(args, text, paths, folders, dialect, define_files):
    """tbs query QUERY FILE ...: a search of files that have no index."""
    from . import filesearch
    from .pacql import PacqlError
    started = time.perf_counter()        # the time reported is the whole search's
    settings = _files_settings(args, paths, folders)
    try:
        search = filesearch.Search(paths, settings, text, dialect, define_files, threads=args.threads,
                                   memory_limit=args.memory_limit, quiet=args.quiet,
                                   all_trees=args.format == "summary")       # it counts the trees searched
    except PacqlError as e:
        sys.exit(f"query error: {e}")
    with search:
        for note in search.notes:
            print(f"note: {note}", file=sys.stderr)
        source = {"files": len(paths), "trees": search.total, "totals": search.totals, "format": settings}
        _run_query(args, text, search.corpus, dialect, define_files, source=source,
                   contents=not search.filtered, started=started)


def _read_stdin() -> str:
    try:
        text = sys.stdin.read()
        text.encode("utf-8")               # bytes that were no UTF-8 can come through as surrogates
    except UnicodeError:
        raise UserError("the query on standard input is not in UTF-8") from None
    return text.removeprefix(BOM)


LONG_SEARCH = 60       # seconds from which a search is announced as a long one


def _run_query(args, text, corpus, dialect, define_files=None, source=None, contents=True, started=None):
    """``source``: for a search of files, what the output says about them
    (treeout.write). ``contents``: whether notes about what the index holds
    (a pattern that matches nothing) hold of the files; not if only some of
    their trees are in it. ``started``: when the search began, if before
    this (reading the files), for the time reported."""
    from .engine import QueryCancelled, TooBroad, TooManyResults, about, about_time, advice
    from .pacql import PacqlError
    from .web import limits
    from . import output
    show = sys.stderr.isatty() and not args.quiet
    fmt = args.format
    searching = output.Progress(100, show, "searching ")
    t = started or time.perf_counter()
    try:
        q = corpus.parse(text, dialect, define_files)
        if not args.quiet:
            # the notices the web page shows under the query box: a
            # definition given twice, patterns that match nothing, ...
            from .engine import query_notes
            for note in query_notes(corpus, q, dialect, limit=20, contents=contents):
                print(f"note: {note}", file=sys.stderr)
        said = []

        def on_estimate(guess):
            """Of a long search, after a trial on a small part of the corpus, and as it goes on."""
            if not said and not args.quiet and guess.left >= LONG_SEARCH:
                searching.end()
                print(f"note: a long search: about {about_time(guess.left)}, with about {about(guess.results)} results "
                      f"(estimated from a small part of the corpus). Ctrl+C stops it. {advice(q)}", file=sys.stderr)
            said.append(guess)
            searching.more = f", about {about(guess.results)} results"
        # as many results as the memory can hold: more would stop the program, or the computer
        rs = corpus.run(q, dialect, timeout=args.timeout, on_progress=searching if show else None,
                        max_results=limits.most_results(), on_estimate=on_estimate)
    except PacqlError as e:
        sys.exit(f"query error: {e}")
    except (TooBroad, TooManyResults) as e:
        searching.end()
        text = str(e)
        sys.exit(f"{text[:1].upper()}{text[1:]}{'' if text.endswith('.') else '.'}"
                 + (" The number of results is limited by this computer's memory." if "results" in text else ""))
    except QueryCancelled as e:
        sys.exit(f"\n{e}. Try narrowing the labels in the query, or raise --timeout.")
    finally:
        searching.end()

    path, found = getattr(args, "out", None), len(rs)
    if args.sample:
        rs = output.sample(rs, args.sample)

    def report():
        if not args.quiet:
            drawn = f"{len(rs)} of {found} results, drawn at random," if len(rs) < found else f"{found} results"
            print(f"{drawn} in {time.perf_counter() - t:.2f} s", file=sys.stderr)
    if fmt == "xlsx":
        from . import xlsx
        if why := xlsx.too_many(len(rs)):
            sys.exit(why + " A random sample: --sample 1000.")
        with output.whole_file(path) as name:
            xlsx.save(rs, name)
        report()
        return
    asked = time.perf_counter()
    if not output.go_ahead(rs, fmt, path, yes=args.yes, quiet=args.quiet, source=source):
        sys.exit("Nothing was written.")
    t += time.perf_counter() - asked                 # the time reported is the search's and the writing's
    # always UTF-8 with \n, the same on every computer (on Windows, a file
    # or pipe otherwise gets the system's encoding and \r\n); -o is opened
    # only now that there are results to write
    screen = not path and sys.stdout.isatty()
    if not path and not screen and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    with (output.whole_file(path) if path else contextlib.nullcontext()) as name, \
            (open(name, "w", encoding="utf-8", newline="\n") if path else contextlib.nullcontext(sys.stdout)) as out:
        if fmt == "count":
            print(len(rs), file=out)
        elif fmt == "summary":
            by, header, rows, total = output.summary_lines(rs, args.by)
            out.write(output.summary_text(header, rows, total, aligned=screen))
            if not args.quiet and not args.by:
                print(f"note: counted by {by}; another attribute: --by (tbs info lists them)" if by else
                      "note: counted together; by an attribute: --by (tbs info lists them)", file=sys.stderr)
        else:
            output.write(rs, fmt, out, show=show and not screen, query_text=getattr(args, "query_text", text),
                         query_file=getattr(args, "query_file", None), legacy=bool(args.legacy), source=source,
                         drawn_from=found if len(rs) < found else None)
    report()


def _stats(args):
    from .web.stats import render_text, summarize
    if not Path(args.log_dir).is_dir():
        sys.exit(f"no log directory {args.log_dir}")
    print(render_text(summarize(args.log_dir, args.days)), end="")


def license_line(info: dict) -> str:
    """The license of an indexed corpus in one line: its name, where its terms
    are and where its text is, as the corpus description gives them."""
    name, url, text = info.get("license"), info.get("license_url"), info.get("license_file")
    if not name and not url and not text:
        return "license: none given"
    where = "; ".join(x for x in (url, f"text: {text}" if text else "") if x)
    return f"license: {name or 'not named'}" + (f" ({where})" if where else "")


def _info(args):
    with _open_corpus(args.corpus) as c:
        i = c.info
        print(f"{i['name']} {i['version']} ({i['corpus_id']})\n{license_line(i)}\n"
              f"{i['files']} files, {i['trees']} trees, {i['nodes']} nodes; built {i['built']}\n"
              f"text attributes: {', '.join(a for a in c.text_attributes if a not in c.tree_attributes)}")
        if c.tree_attributes:
            print(f"tree attributes: {', '.join(c.tree_attributes)}")
        if settings := _settings_file(args.corpus):
            print(f"settings: {settings}")
        _print_checks(c.checks, sys.stdout, examples=5)


def _settings_file(name: str) -> str:
    """Where the settings file of one of the user's corpora is (to give with
    -m or to Annotald), with the home folder as ~; "" for an index file."""
    from . import local
    entry = local.registry().get(name)
    if not entry or not entry.get("config"):
        return ""
    path = Path(entry["config"])
    try:
        return "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(path)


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
    from .web import limits
    from .web.localmode import LocalSession
    from .web.server import create_app, spill_root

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
    limits.fill(args, limits.local(spill_root(idx)))
    app = create_app(idx, max_running=args.workers, timeout=args.timeout or None,
                     worker_memory=args.worker_memory,
                     worker_spill=args.worker_spill, heavy_workers=args.heavy_workers,
                     heavy_memory=args.heavy_memory, heavy_spill=args.heavy_spill,
                     max_results=args.max_results, per_minute=1000, per_client=8,
                     show_timeout=300.0, log_dir=None, local=session)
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

    from .web import limits
    from .web.server import create_app
    import errno
    import os
    import socket
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((args.host, args.port))
        except OSError as e:
            if e.errno != errno.EADDRINUSE and getattr(e, "winerror", None) != 10048:
                sys.exit(f"cannot listen on {args.host}, port {args.port}: {e.strerror or e}")
            sys.exit(f"http://{args.host}:{args.port}/ is already in use: Treebank Studio is probably "
                     "still running (a server suspended with Ctrl+Z also keeps its address).\n"
                     "Stop it with ./stop.sh in the program's folder, or start this one on another "
                     "port: --port 8766")
    public = None
    if args.public:
        from .public import read_list
        public = read_list(args.public)
    elif args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"note: every index in {args.index_dir} is offered to the network; to offer only the "
              "corpora that may be published: --public FILE", file=sys.stderr)
    if args.include_licensed:
        print("note: --include-licensed is no longer needed: every index in the folder is offered "
              "unless --public names a list", file=sys.stderr)
    limits.fill(args, limits.PUBLIC)
    app = create_app(Path(args.index_dir), max_running=args.workers,
                     timeout=args.timeout or None, memory_limit=args.memory_limit,
                     public=public, worker_memory=args.worker_memory,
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
                     trust_proxy=args.behind_proxy, drafts=args.drafts,
                     display_workers=args.display_workers)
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
        sys.exit("Treebank Studio has no corpora yet. Add a folder of .psd files (or .txt files with trees):\n"
                 f"  {prog} corpus add /path/to/folder\n"
                 f"then start it again with: {prog}")
    problems = _problems()
    if problems:
        _offer_rebuild(problems, ask=not args.json and _interactive())
    info = local.ensure_server(port=args.port or 0)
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


def _offer_rebuild(problems: dict, ask: bool):
    """On start: the corpora that cannot be searched, and whether to rebuild
    them now. Without someone to ask, only how to do it."""
    for cid, e in problems.items():
        print(_why(cid, e), file=sys.stderr)
    ids = [cid for cid, e in problems.items() if e.rebuildable]
    if not ids:
        return
    if ask and _ask(f"Rebuild {'it' if len(ids) == 1 else 'them'} now?"):
        for cid in ids:
            try:
                _rebuild(cid)
            except (UserError, OSError) as e:       # the others can be searched all the same
                print(f"{cid}: not rebuilt: {os_message(e) if isinstance(e, OSError) else e}", file=sys.stderr)
    else:
        print(_rebuild_hint(problems), file=sys.stderr)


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
    problems = _problems()
    if args.json:
        out = {"running": bool(info), **({k: v for k, v in info.items() if k != "token"} if info else {})}
        if not info:
            out["last_stop"] = local.read_last_stop()
            stuck = local.stuck_server()
            if stuck:
                out["not_answering"] = {"pid": stuck["pid"], "port": stuck["port"]}
        out["index_problems"] = {cid: e.kind for cid, e in problems.items()}
        print(json.dumps(out))
        return
    _status_text(info)
    for cid, e in problems.items():
        print(_why(cid, e))
    if _rebuild_hint(problems):
        print(_rebuild_hint(problems))


def _status_text(info):
    from . import local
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
    if which != "all":
        do(which)
        return
    failed = []
    for cid in [c for c, _, _ in local.listing()]:
        try:
            do(cid)
        except (UserError, OSError) as e:
            print(f"{cid}: not done: {os_message(e) if isinstance(e, OSError) else e}", file=sys.stderr)
            failed.append(cid)
    if failed:
        sys.exit(f"Not done for {len(failed)} corpus{'' if len(failed) == 1 else 'es'}: {', '.join(failed)} "
                 "(see above)")


def _export(args):
    """corpus export ID [FILE]: the corpus as one file for other people."""
    from . import local, package
    from .manifest import Manifest
    reg = local.registry()
    if args.id not in reg:
        raise local.LocalError(f"no corpus {args.id!r}; added: {', '.join(sorted(reg)) or 'none'}")
    entry = reg[args.id]
    if not Path(entry["folder"]).is_dir():
        raise local.folder_gone(args.id, Path(entry["folder"]))
    m = Manifest.load(entry["config"])
    dest = Path(args.file).expanduser() if args.file else Path.cwd()
    info = package.export(m, dest)
    print(f"Wrote {info['path']}: {len(info['files'])} files, {info['bytes'] / 1e6:.1f} MB", file=sys.stderr)
    print("This is a file for other people: what you give them is the corpus itself.", file=sys.stderr)
    lic = license_line({"license": info["license"], "license_url": info["license_url"],
                        "license_file": info["license_file"] and f"{info['license_file']} (in the package)"})
    print(lic, file=sys.stderr)
    if not (info["license"] or info["license_url"] or info["license_file"]):
        print(f"  Those who get it will not know on what terms they may use it. To say: license, "
              f"license_url, license_file in {entry['config']} (see the guide, 'Add a corpus')",
              file=sys.stderr)
    print("  Whether the terms allow passing it on is for you to check.", file=sys.stderr)


def _corpus(args):
    from . import local
    try:
        if args.action == "add":
            for cid, info in local.add_any(args.folder, name=args.name, corpus_id=args.id, quiet=args.quiet,
                                           recursive=args.recursive, fresh=args.fresh, replace=args.replace,
                                           confirm=_ask_no if _interactive() else None):
                print(f"{cid}: {info['files']} files, {info['trees']} trees -> {local.index_dir()}", file=sys.stderr)
                _print_checks(info.get("checks", {}), sys.stderr)
                # only if the corpus says it: adding a folder is not publishing it
                if info.get("license") or info.get("license_url") or info.get("license_file"):
                    print(license_line(info), file=sys.stderr)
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
            problems = local.index_problems()
            notes = {"old": "index from an older version: reindex", "damaged": "index damaged: reindex",
                     "newer": "index from a newer version", "unreadable": "no permission to read the index",
                     "busy": "index in use by another program"}
            for cid, e, ok in rows:
                note = "index missing: reindex" if not ok else notes.get(problems[cid].kind) if cid in problems else ""
                how = f"imported from {e['imported']}" if e.get("imported") else "added"
                print(f"{cid}\t{e['folder']}\t{how}\tindexed {e.get('indexed', '?')}"
                      + (f"\t({note})" if note else ""))
            print(f"(indexes in {local.index_dir()})", file=sys.stderr)
        elif args.action == "remove":
            entry = local.registry().get(args.id, {})
            files = False
            if entry.get("imported"):
                files = _interactive() and _ask_no(
                    f"{args.id} was imported: delete its files too ({entry['folder']})?")
            folder = local.remove(args.id, settings=args.settings, files=files)
            if files:
                print(f"Removed {args.id} and its files", file=sys.stderr)
            elif entry.get("imported"):
                print(f"Removed {args.id}; its files are kept in {folder} (delete the folder when you no longer "
                      "need them)", file=sys.stderr)
            else:
                print(f"Removed {args.id} (its files in {folder} are untouched)", file=sys.stderr)
        elif args.action == "export":
            _export(args)
        elif args.action == "import":
            from . import package
            cid, info, pkg = local.import_package(args.file, corpus_id=args.id, replace=args.replace,
                                                  confirm=_ask_no if _interactive() else None,
                                                  to=args.to, quiet=args.quiet, large=args.large)
            folder = Path(local.registry()[cid]["folder"])
            package.say_info(pkg, folder)
            print(f"{cid}: {info['files']} files, {info['trees']} trees, in {folder}", file=sys.stderr)
            _print_checks(info.get("checks", {}), sys.stderr)
            print(f"Imported as '{cid}' (corpus remove {cid} removes it, and can delete its files)",
                  file=sys.stderr)
    except local.LocalError as e:
        sys.exit(str(e))
    except Exception as e:          # a corpus that cannot be read: say so, without a traceback
        from .manifest import ManifestError
        from .psd import PsdError
        from .package import PackageError
        if isinstance(e, PackageError):
            sys.exit(str(e))
        if isinstance(e, (ManifestError, PsdError)):
            sys.exit(f"cannot index: {e}")
        raise


# -- options --------------------------------------------------------------------

def _port(s: str) -> int:
    if not s.isascii() or not s.isdigit() or int(s) > 65535:
        raise argparse.ArgumentTypeError(f"a port is a number from 0 to 65535, got {s!r}")
    return int(s)


def _count(text):
    if (n := whole_number(text)) is None or n < 1:
        raise argparse.ArgumentTypeError(f"a whole number from 1, not {text!r}")
    return n


def _threads(s: str) -> int:
    if not s.isascii() or not s.isdigit():
        raise argparse.ArgumentTypeError(f"a whole number, 1 or more, got {s!r}")
    return int(s)


def _seconds(s: str) -> float:
    try:
        x = float(s)
    except ValueError:
        x = -1.0
    if not 0 <= x < float("inf"):
        raise argparse.ArgumentTypeError(f"a number of seconds, got {s!r}")
    return x


def _size(s: str) -> str:
    import re
    if not re.fullmatch(r"\d+(\.\d+)?\s*[KMGT]i?B", s, re.I):
        raise argparse.ArgumentTypeError(f"a size such as 500MB or 4GB, got {s!r}")
    return s


# -- errors nobody foresaw --------------------------------------------------------

def _report(e: Exception, argv: list[str]) -> str:
    """The message for an exception that is a fault in the program; the
    traceback goes to a log file (or, if that cannot be written, into the
    message)."""
    import traceback

    from . import local
    text = "".join(traceback.format_exception(e))
    first = (str(e).strip().splitlines() or [""])[0]
    head = f"Unexpected error in Treebank Studio {__version__}: {type(e).__name__}" + (f": {first}" if first else "")
    log = local.data_dir() / "logs" / "errors.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        big = log.exists() and log.stat().st_size > 1_000_000
        with open(log, "w" if big else "a", encoding="utf-8", errors="backslashreplace") as f:
            f.write(f"== {time.strftime('%Y-%m-%d %H:%M:%S')} Treebank Studio {__version__}, Python "
                    f"{sys.version.split()[0]}, {sys.platform}: {' '.join(argv)}\n{text}\n")
    except OSError:
        return f"{head}\n{text}"
    return (f"{head}\nThis is probably a fault in the program. The details, for reporting it, are in {log}\n"
            "(or add --debug to the command to see them here).")


def build_parser(prog: str = "tbs") -> argparse.ArgumentParser:
    """The command line: every command and its options (also the source of
    the manual's list of options, tools/manual_options.py)."""
    p = argparse.ArgumentParser(prog=prog, description="Treebank Studio: search parsed corpora with PaCQL. "
                                f"Without a command: start it with your corpora ({prog} start).")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--debug", action="store_true",
                   help="on an error, show where in the program it happened (can stand anywhere in the command)")
    sub = p.add_subparsers()

    s = sub.add_parser("start", help="start Treebank Studio with your corpora (or find it running) "
                       "and open the browser")
    s.add_argument("--port", type=_port, default=None, help="port to use if it starts (default: any free one)")
    s.add_argument("--no-browser", action="store_true", help="do not open a browser")
    s.add_argument("--json", action="store_true",
                   help="print where it runs as JSON (url, port, token, pid), for other programs")
    s.set_defaults(func=lambda a: _start(a, p))

    s = sub.add_parser("stop", help="stop your Treebank Studio")
    s.set_defaults(func=_stop)

    s = sub.add_parser("status", help="whether your Treebank Studio is running, where, and with what")
    s.add_argument("--json", action="store_true", help="print it as JSON, for other programs")
    s.set_defaults(func=_status)

    s = sub.add_parser("corpus", help="add, reindex, list, remove, export or import your corpora")
    cs = s.add_subparsers(dest="action", required=True)
    c = cs.add_parser("add", help="describe a folder of .psd files (or .txt files with trees) and index it "
                      "(known corpora, such as the PPCHE releases, are recognized; their parent folder adds them all)")
    c.add_argument("folder", help="the folder with the files; if it has none itself, the first folders below it "
                                  "that do are read")
    c.add_argument("--recursive", action="store_true", help="read the files in all subfolders, however deep")
    c.add_argument("--fresh", action="store_true",
                   help="start from scratch: set the folder's treebankstudio.toml and texts.tsv aside (renamed "
                        "with today's date, not deleted) and guess them again; the id and name stay")
    c.add_argument("--replace", action="store_true",
                   help="if another folder's corpus has this id, replace it (without asking)")
    c.add_argument("--name", help="a name to show (default: the one it had if it was added before, "
                   "else the folder's name)")
    c.add_argument("--id", help="short name used to reindex or remove it (default: the one it had if it was "
                   "added before, else from --name, or from the folder's name, skipping names such as 'finished')")
    c.add_argument("-q", "--quiet", action="store_true", help="no progress while indexing")
    c = cs.add_parser("reindex", help="rebuild a corpus's index after its files changed ('all': every corpus)")
    c.add_argument("id", help="the corpus's id (corpus list), or 'all'")
    c.add_argument("-q", "--quiet", action="store_true", help="no progress while indexing")
    cs.add_parser("list", help="the corpora you have added")
    c = cs.add_parser("remove", help="forget a corpus and delete its index (not its files)")
    c.add_argument("id", help="the corpus's id (corpus list)")
    c.add_argument("--settings", action="store_true",
                   help="also set aside its treebankstudio.toml and texts.tsv (renamed with today's date, "
                        "not deleted), so that adding it again starts from scratch")
    c = cs.add_parser("export", help="write a corpus as one file (.corpus) to give to other Treebank Studio "
                      "users: its tree files, settings and license")
    c.add_argument("id", help="the corpus's id (corpus list)")
    c.add_argument("file", nargs="?", help="the file to write, or a folder (default: ID.corpus here)")
    c = cs.add_parser("import", help="install a corpus from a .corpus file and index it")
    c.add_argument("file", help="the .corpus file")
    c.add_argument("--id", help="another id for it (default: the one in the package)")
    c.add_argument("--replace", action="store_true",
                   help="if a corpus has this id, replace it (without asking)")
    c.add_argument("--to", metavar="FOLDER",
                   help="where to put its files (default: corpora/ID in Treebank Studio's data folder)")
    c.add_argument("--large", action="store_true",
                   help="do not ask if it is unusually large unpacked, or the disk may be too small for its index")
    c.add_argument("-q", "--quiet", action="store_true", help="no progress while indexing")
    s.set_defaults(func=_corpus)

    s = sub.add_parser("index", help="build a search index from a corpus manifest")
    s.add_argument("manifest")
    s.add_argument("-o", "--output", help="index file (default: index/<corpus id>.duckdb)")
    s.add_argument("-q", "--quiet", action="store_true")
    s.set_defaults(func=_index)

    s = sub.add_parser("query", help="run a PaCQL query on a corpus or on files, write the results (trees or TSV) "
                                     "to stdout",
                       usage="%(prog)s [options] QUERY -c CORPUS\n"
                             "       %(prog)s [options] QUERY FILE|FOLDER|PATTERN ...")
    s.add_argument("query", nargs="?", help="query file ('-' or omitted: read stdin)")
    s.add_argument("files", nargs="*", metavar="FILE",
                   help="files, folders or patterns (somefolder/*.psd) to search instead of an indexed corpus: "
                        "a folder is read as 'corpus add' reads one")
    s.add_argument("-c", "--corpus",
                   help="a corpus id (tbs corpus list) or an index file (.duckdb)")
    s.add_argument("-o", "--out", help="write the results to this file (UTF-8; xlsx: an Excel file) instead of stdout")
    s.add_argument("--recursive", action="store_true",
                   help="files: read the files in all subfolders of a folder, however deep")
    s.add_argument("--like", metavar="CORPUS",
                   help="files: read them as this indexed corpus is read (punctuation, CODE, lemmas); "
                        "default: as the folder's treebankstudio.toml or the header of a file written by "
                        "tbs query says, else as the files look")
    s.add_argument("-m", "--manifest", help="files: read them as this corpus description (.toml) says")
    s.add_argument("-f", "--format", choices=["anchors", "trees", "treematches", "tsv", "xlsx", "summary", "count", "keys"],
                   default="anchors",
                   help="anchors (default): each result's anchor as a tree, in a .psd file with "
                        "comments; trees: each tree with results once, whole, its results listed above "
                        "it (as CorpusSearch writes them); treematches: each result's whole tree, so a "
                        "tree with two results twice; tsv: a table, one row per result in the order "
                        "of anchors and treematches; xlsx: the same table for Excel, with each "
                        "result's anchor as a tree in color (needs -o); summary: how many results, trees and words, and "
                        "how many results with each coding value, per value of an attribute (--by); "
                        "count: the number of results; keys: file, tree "
                        "and anchor of each result")
    s.add_argument("--by", metavar="ATTRIBUTE",
                   help="with -f summary: the attribute to count by, e.g. year, genre, author (default: century, "
                        "period, decade or year, whichever the corpus has first)")
    s.add_argument("--sample", type=_count, metavar="N",
                   help="only N of the results, drawn at random: the same ones each time, and those of a "
                        "smaller sample are in a larger one")
    s.add_argument("-y", "--yes", action="store_true",
                   help="write a very large file (over 500 MB) without asking")
    s.add_argument("--legacy", action="store_true",
                   help="reproduce treebankstudio.org (2015) behavior, quirks included")
    s.add_argument("--timeout", type=_seconds, default=None, help="stop after this many seconds")
    s.add_argument("--memory-limit", type=_size, default=None, help="e.g. 4GB (larger queries spill to disk)")
    s.add_argument("--threads", type=_threads, default=None,
                   help="processor cores to use (default: all)")
    s.add_argument("-q", "--quiet", action="store_true",
                   help="no note and no 'N results in T s' on stderr")
    s.set_defaults(func=_query)

    s = sub.add_parser("check", help="run checks (a folder of .pacql files) on files, list the problems",
                       usage="%(prog)s [options] --checks FOLDER FILE|FOLDER|PATTERN ...")
    s.add_argument("files", nargs="+", metavar="FILE",
                   help="files, folders or patterns (somefolder/*.psd) to check: a folder is read as "
                        "'corpus add' reads one")
    s.add_argument("--checks", required=True, help="folder of .pacql files, one check each")
    s.add_argument("--recursive", action="store_true",
                   help="read the files in all subfolders of a folder, however deep")
    s.add_argument("--like", metavar="CORPUS",
                   help="read the files as this indexed corpus is read (punctuation, CODE, lemmas); "
                        "default: as the folder's treebankstudio.toml or the header of a file written by "
                        "tbs query says, else as the files look")
    s.add_argument("-m", "--manifest", help="read the files as this corpus description (.toml) says "
                                            "(tbs info CORPUS shows its settings file)")
    s.add_argument("-q", "--quiet", action="store_true",
                   help="leave out the notes (how the files are read, what the checks' patterns match)")
    s.set_defaults(func=_check)

    s = sub.add_parser("check-server", help="answer check requests from an annotation tool (JSON lines on stdin/stdout)")
    s.add_argument("-m", "--manifest", help="the corpus manifest, for its format settings")
    s.set_defaults(func=_check_server)

    s = sub.add_parser("serve", help="start the web interface")
    s.add_argument("--index-dir", default="index", help="directory with .duckdb indexes")
    s.add_argument("--host", default="127.0.0.1",
                   help="address to listen on (default: this computer only)")
    s.add_argument("--port", type=_port, default=8765)
    s.add_argument("--open", action="store_true", help="open a browser")
    s.add_argument("--workers", type=int, default=2, help="query workers in the quick lane")
    s.add_argument("--heavy-workers", type=int, default=1,
                   help="query workers for large queries (0: no heavy lane)")
    s.add_argument("--display-workers", type=int, default=2,
                   help="processes that prepare results for display (0: the web process does it, which a "
                        "very slow pattern can then stop; only for a server of your own)")
    s.add_argument("--timeout", type=_seconds, default=None,
                   help="seconds per query (0: no limit; default 120, with --local an hour)")
    s.add_argument("--heavy-after", type=float, default=2.0,
                   help="seconds after which a query counts as large and moves to the heavy lane")
    s.add_argument("--quick-max", type=float, default=10.0,
                   help="seconds a large query may go on in the quick lane while the heavy lane is full")
    s.add_argument("--max-heavy-queue", type=int, default=10, help="large queries waiting at most")
    s.add_argument("--memory-limit", type=_size, default=None, help="for displaying results, per index, e.g. 4GB")
    s.add_argument("--worker-memory", type=_size, default=None,
                   help="memory per quick worker (DuckDB limit; default 2GB, with --local 1-2GB, a sixteenth of the "
                        "computer's)")
    s.add_argument("--worker-spill", type=_size, default="4GB", help="disk a quick worker's query may spill to")
    s.add_argument("--heavy-memory", type=_size, default=None,
                   help="memory per heavy worker (DuckDB limit; default 2GB, with --local 40%% of the computer's)")
    s.add_argument("--heavy-spill", type=_size, default=None,
                   help="disk a large query may spill to (default 10GB, with --local half of what is free, at "
                        "most 100GB)")
    s.add_argument("--max-results", type=int, default=None,
                   help="results per query (default 1000000, with --local as the memory allows, at least 10000000)")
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
    s.add_argument("--public", metavar="FILE",
                   help="offer only the corpora in this list (one id per line): what may be published, "
                        "for a public server (default: every index in --index-dir)")
    s.add_argument("--include-licensed", action="store_true", help=argparse.SUPPRESS)   # no longer needed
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
    s.add_argument("corpus", help="a corpus id (tbs corpus list) or an index file (.duckdb)")
    s.set_defaults(func=_info)
    return p


def _interrupted(e: BaseException | None) -> bool:
    """Whether an error comes from Ctrl+C. During a query of the database
    DuckDB notices it first and raises an error of its own, and closing the
    query can raise another on top."""
    while e is not None:
        if isinstance(e, KeyboardInterrupt) or isinstance(e, RuntimeError) and str(e) == "Query interrupted":
            return True
        e = e.__context__
    return False


def main(argv=None):
    import errno
    import os
    prog = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else "tbs"
    if prog not in ("tbs", "treebankstudio"):
        prog = "tbs"
    p = build_parser(prog)

    argv = list(sys.argv[1:] if argv is None else argv)
    debug = "--debug" in argv
    argv = [a for a in argv if a != "--debug"]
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
    except KeyboardInterrupt:
        if debug:
            raise
        print("\nStopped.", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        if _interrupted(e) and not debug:
            print("\nStopped.", file=sys.stderr)
            sys.exit(130)
        # the user's own server runs in the background: its log gets the traceback
        if debug or getattr(args, "local", False):
            raise
        if isinstance(e, UserError):
            sys.exit(str(e))
        if isinstance(e, OSError) and (e.filename is not None or e.errno == errno.ENOSPC):     # no such file, full disk
            sys.exit(os_message(e))
        sys.exit(_report(e, argv))


if __name__ == "__main__":
    main()
