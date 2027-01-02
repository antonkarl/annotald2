"""Command line entry point: ``annotald2 [-s settings.js] file.psd``."""

from __future__ import annotations

import argparse
import glob
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import tomllib
import webbrowser
from pathlib import Path

from . import __version__
from .psd import MARKERS, PsdError
from . import config, errors, formatcheck, reformat, wordcount
from .checks import (Checker, TbsWorker, checks_problem, find_checks_dir, manifest_problem, tbs_command,
                     tbs_env)
from .config import DEFAULT_FORMAT_CHECKS, FORMAT_CHECKS
from .errors import InputError, read_input, reason, similar
from .files import expand
from .formatsession import FormatSession
from .query import QueryError, QuerySession, has_trees, own_files, psd_files, word_format
from .save import save, settings_folder
from .server import Document, serve, settings_js


def on_wsl() -> bool:
    # os.uname() does not exist on Windows itself (only under WSL)
    return sys.platform == "linux" and "microsoft" in platform.uname().release.lower()


def windows_curl() -> str | None:
    for cand in ("/mnt/c/Windows/System32/curl.exe", shutil.which("curl.exe")):
        if cand and os.path.exists(cand):
            return cand
    return None


def wait_until_reachable(url: str, timeout: float = 8.0) -> None:
    """Under WSL, a Windows browser can reach a new server only once WSL
    forwards its port, about half a second after it starts listening; a
    browser opened before that shows "This
    site can't be reached". So ask Windows itself (its curl.exe) until it
    gets through."""
    curl = windows_curl() if on_wsl() else None
    if curl is None:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = subprocess.run([curl, "-s", "-o", "NUL", "-m", "2", url + "ping"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            return
        time.sleep(0.1)


def open_browser(url: str) -> None:
    # Under WSL the Python webbrowser module finds no browser; hand the URL
    # to Windows instead.
    try:
        wait_until_reachable(url)
        if on_wsl() and shutil.which("wslview"):
            subprocess.Popen(["wslview", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif on_wsl() and shutil.which("explorer.exe"):
            subprocess.Popen(["explorer.exe", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            webbrowser.open(url)
    except (OSError, webbrowser.Error) as e:
        print(f"Could not open a browser ({e}); open {url} yourself", flush=True)


def find_settings(psd: Path, given) -> list[Path]:
    """The settings files: as given (one or several), else settings.js next
    to the file or in the current directory; [] for the built-in ones."""
    if given:
        return [Path(g).expanduser() for g in ([given] if isinstance(given, (str, Path)) else given)]
    for cand in (psd.parent / "settings.js", Path.cwd() / "settings.js"):
        if cand.is_file():
            return [cand]
    return []


QUERY_FILES = (".pacql", ".q")


def is_file(p: Path) -> bool:
    try:
        return p.is_file()
    except (OSError, ValueError):  # a long query is no file name
        return False


def there(p: Path) -> bool:
    try:
        return p.exists()
    except OSError:  # Windows: *.psd is no file name
        return False


def with_suffix(p: Path, *suffixes: str) -> Path:
    """The file, or if there is none, the one with a suffix added
    ('sample' for sample.psd)."""
    longer = [Path(str(p) + s) for s in suffixes]
    return next((x for x in longer if is_file(x)), p) if not there(p) else p


def quoted(query: str) -> str:
    q = '"' if os.name == "nt" else "'"
    return q + query + q


def read_query(arg: str, paths: list[str] | None = None) -> tuple[str, str, Path]:
    """(name, text, folder) of --query: a .pacql file, or the query itself.
    The folder is where 'define: FILE' in it is read from: the file's own
    folder, else the current one. ``paths`` are the other arguments, which
    show whether the query was left without quotes."""
    p = Path(arg).expanduser()
    # every query has spaces in it ('A relation B'); one word is a file name
    one_word = len(arg.replace("\\n", "\n").split()) == 1
    names_file = one_word or (p.suffix.lower() in QUERY_FILES and "\n" not in arg.replace("\\n", "\n")
                              and not arg.lstrip().startswith("define"))
    if names_file:
        p = with_suffix(p, ".pacql")
    if is_file(p):
        if p.suffix.lower() == ".psd" or (p.suffix.lower() == ".txt" and has_trees(p)):
            raise InputError(f"{arg} is a file of trees, not a query: give --query the query first, then the files to search")
    elif names_file:
        if p.is_dir():
            raise InputError(f"{arg} is a folder, not a query: give --query a .pacql file, or the query itself in quotes")
        words = [arg]
        for x in paths or []:
            if there(Path(x).expanduser()):
                break
            words.append(x)
        if len(words) > 1 and p.suffix.lower() not in QUERY_FILES:
            files = (paths or [])[len(words) - 1:]
            rest = " ".join(files) if 0 < len(files) <= 3 else "FILES"
            query = " ".join(words).strip("'\"")
            raise InputError(f"put quotes around the query: --query {quoted(query)} {rest}")
        raise InputError(f"no such query file: {arg}{similar(p, QUERY_FILES)}")
    if is_file(p):
        return p.stem, read_input(p, "the query file"), p.resolve().parent
    return "query", arg.replace("\\n", "\n"), Path.cwd()


def find_file(arg: str, query: bool) -> Path:
    """The .psd file an argument names (with --query, also a folder)."""
    given = Path(arg).expanduser()
    p = with_suffix(given, ".psd", ".txt").resolve()
    if not there(p):
        if glob.has_magic(arg):
            raise InputError(f"no files match {arg}")
        raise InputError(f"no such file{' or folder' if query else ''}: {p}{similar(p, ('.psd', '.txt'))}")
    if query:
        return p
    if p.is_dir():
        try:
            inside = list(p.iterdir())
        except OSError as e:
            raise InputError(f"cannot read the folder {p}: {reason(e)}") from None
        files = [x.name for x in own_files(p)]
        lines = [f"{p} is a folder: give one of its files, or search it with --query"]
        if files:
            lines += ["  " + str(given / x) for x in files[:10]]
            lines += [f"  ... and {len(files) - 10} more"] if len(files) > 10 else []
        else:
            lines = [f"{p} is a folder without .psd files, or .txt files with trees" + (" (its subfolders may have some)" if any(
                x.is_dir() for x in inside) else "")]
        raise InputError("\n".join(lines))
    if not p.is_file():
        raise InputError(f"not a file: {p}")
    if p.suffix.lower() in QUERY_FILES:
        raise InputError(f"{arg} is a query, not a .psd file: to search with it, use --query {arg} FILES")
    return p


# when checks run without a manifest: what that means, and where a known
# corpus's settings are (Treebank Studio keeps them out of the corpus folder)
MANIFEST_HINT = ("  (no manifest: in the checks, punctuation counts as words. For a corpus Treebank Studio has "
                 "indexed, 'tbs info CORPUS' shows its settings file, to give as manifest in annotald.toml or with --manifest)")


def lemma_option(given: str | None, manifest: str | None) -> str | None:
    """The lemma separator as configured: the option (or the config file's
    key), else the manifest's; None to go by the words of the file."""
    if given is not None:
        if len(given) > 1 or given in "()" and given or given.isspace():
            raise InputError(f"lemma_separator is {given!r}: give one character, such as '=' or '-', or '' for no lemmas")
        return given
    if manifest and manifest_problem(manifest) is None:
        fmt = tomllib.loads(Path(manifest).read_text(encoding="utf-8-sig")).get("format")
        sep = fmt.get("lemma_separator") if isinstance(fmt, dict) else None
        if isinstance(sep, str) and len(sep) == 1:
            return sep
    return None


def marker_option(given: str | None) -> str | None:
    if given is not None and given not in MARKERS:
        raise InputError(f"split_word_marker is {given!r}: give '@' (zu@ @m) or '$' (mál$ $inu)")
    return given


def format_checks_option(given) -> list[str]:
    """What to mark in the trees, as configured (``format_checks``): a list
    of names, or true for all or false for none."""
    if given is None:
        return list(DEFAULT_FORMAT_CHECKS)
    if given is True:
        return list(FORMAT_CHECKS)
    names = [] if given is False else [given] if isinstance(given, str) else given
    if not isinstance(names, list) or any(n not in FORMAT_CHECKS for n in names):
        raise InputError(f"format_checks is {given!r}: give true, false, or a list of names from "
                         + ", ".join(f'"{n}"' for n in FORMAT_CHECKS))
    return names


def punctuation_labels(reading: dict | None, manifest: str | None) -> list[str]:
    """The labels that the corpus's reading settings say are punctuation."""
    fmt = reading["settings"] if reading else None
    if manifest and manifest_problem(manifest) is None:
        fmt = tomllib.loads(Path(manifest).read_text(encoding="utf-8-sig")).get("format")
    labels = fmt.get("punctuation_labels") if isinstance(fmt, dict) else None
    return [x for x in labels if isinstance(x, str)] if isinstance(labels, list) else []


def port_number(text: str) -> int:
    try:
        n = int(text)
    except ValueError:
        n = -1
    if not 0 <= n <= 65535:
        raise argparse.ArgumentTypeError(f"{text!r} is not a port: give a number from 0 to 65535")
    return n


class _Version(argparse.Action):
    """--version: Annotald's version, and the Treebank Studio it would use."""

    def __call__(self, parser, namespace, values, option_string=None):
        line = f"annotald2 {__version__}"
        cmd = tbs_command(None)
        if cmd:
            try:
                r = subprocess.run(cmd + ["--version"], capture_output=True, text=True, timeout=30,
                                   encoding="utf-8", errors="replace", env=tbs_env())
                v = (r.stdout.strip() or r.stderr.strip()).splitlines()
                if r.returncode == 0 and v:
                    line += f" (Treebank Studio {v[-1].split()[-1]})"
            except (OSError, subprocess.TimeoutExpired):
                pass
        print(line)
        parser.exit()


def main(argv: list[str] | None = None) -> int:
    errors.debug = "--debug" in (sys.argv[1:] if argv is None else argv)
    try:
        return run(argv)
    except InputError as e:
        print(f"annotald2: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # while reading or searching
        print()
        return 130
    except Exception as e:
        print(f"annotald2: {errors.unexpected(e)}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    """The command line; the manual's list of options is written from it
    (tools/manual_options.py)."""
    ap = argparse.ArgumentParser(
        prog="annotald2", description="Annotate Penn-style treebank (.psd) files in the browser.",
        epilog="With --query, give any number of .psd files and folders: Annotald opens only the trees "
               "the query finds, and saving writes each back into its own file.")
    ap.add_argument("paths", nargs="+", metavar="FILE", help="the .psd file to edit (with --query, --format-check, --reformat or --wordcount: files and folders)")
    ap.add_argument("-q", "--query", help="edit only the trees this PaCQL query finds: a .pacql file, or the query itself (\\n for new lines)")
    ap.add_argument("-s", "--settings", action="append", help="settings.js file; give it again for more (later ones override earlier ones). Default: settings.js next to the file or in the current directory")
    ap.add_argument("-p", "--port", type=port_number, default=8484, help="port to listen on (default 8484; another free one is picked if taken)")
    ap.add_argument("--no-renumber", action="store_true", help="do not renumber coindices (1, 2, 3, ... per tree) when saving")
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    ap.add_argument("--checks", help="folder of .pacql checks (default: a checks/ folder next to the settings or the file)")
    ap.add_argument("--tbs", help="Treebank Studio, to run checks and queries: its folder (a checkout) or a command (default: $ANNOTALD_TBS, or tbs on the PATH)")
    ap.add_argument("--save", action="store_true",
                    help="keep with the files what this start found or was given: how Treebank Studio reads them "
                         "(treebankstudio.toml, when it was guessed) and --checks (annotald.toml); nothing is overwritten")
    ap.add_argument("--manifest", help="the corpus's Treebank Studio manifest, for its format settings (punctuation, CODE, lemmas)")
    ap.add_argument("--lemmas", action="store_true", default=None, help="show the Lemmas checkbox (or lemmas = true in a config file)")
    ap.add_argument("--lemma-separator", metavar="SEP", help="how lemmas are written: '=' for word=lemma, '-' for word-lemma, '' for none (default: as the manifest says, or as found in the file)")
    ap.add_argument("--split-word-marker", metavar="MARK", help="what marks the parts of a word you split: '@' (zu@ @m) or '$' (default: as in the file, or '@')")
    ap.add_argument("--recursive", action="store_true", help="with --query, --format-check, --reformat or --wordcount: search every subfolder of a folder, however deep (by default not below a folder with trees)")
    ap.add_argument("--format-check", action="store_true", help="check the format of files and folders, not the analysis (brackets, IDs, indexes, low punctuation, lemmas), and edit the trees with problems")
    ap.add_argument("--list", action="store_true", help="with --format-check: only list the problems in the terminal, at most 10 of a kind if there are many, and count them")
    ap.add_argument("--all", action="store_true", help="with --format-check: list every problem")
    ap.add_argument("-o", "--output", metavar="FILE", help="with --format-check: write every problem to FILE, a table with tabs between the columns; only the counts are shown")
    ap.add_argument("--only", action="append", metavar="KINDS", help="with --format-check: only these kinds of problems, such as low-punctuation,no-id")
    ap.add_argument("--escape-dash", action="store_true", help="with --format-check: also report hyphens in words and lemmas that are not written <dash/>, in files with word-lemma")
    ap.add_argument("--reformat", metavar="WHAT", help="correct one thing in all the files and folders, without the browser: 'punctuation' attaches low punctuation as high as it goes, 'reid' gives every tree a new ID (after joining files, for example). Each file that changes is kept as FILE.bak")
    ap.add_argument("--dry-run", action="store_true", help="with --reformat: only say what would change")
    ap.add_argument("--wordcount", action="store_true", help="count the words and punctuation marks in files and folders, without the browser")
    ap.add_argument("--plain", action="store_true", help="with --wordcount: print only the total, as one number")
    ap.add_argument("--debug", action="store_true", help="show the Python traceback of an unexpected error (it is always in the log file)")
    # corpus tips are experimental: off unless asked for, and not in --help
    ap.add_argument("--tips", action="append", metavar="CORPUS", help=argparse.SUPPRESS)
    ap.add_argument("--no-tips", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--inject-js", help=argparse.SUPPRESS)  # for the browser tests
    ap.add_argument("--version", action=_Version, nargs=0, help="show the versions of Annotald and Treebank Studio")
    ap.set_defaults(format_checks=None)  # only in config files
    return ap


def files_to_check(args) -> tuple[list[Path], list[Path], dict, str | None, list[str]]:
    """For --format-check and --reformat: (the files and folders given, all
    the files in them, the config, the manifest of the command line, the
    labels of punctuation)."""
    paths = [find_file(p, True) for p in args.paths]
    first = paths[0] if paths[0].is_file() else paths[0] / "x.psd"
    cfg, _ = config.load(first, warn=lambda text: print(f"annotald2: warning: {text}", file=sys.stderr))
    manifest = args.manifest and str(Path(args.manifest).expanduser())
    if problem := manifest_problem(manifest):
        raise InputError(problem)
    labels = punctuation_labels(None, manifest or cfg.get("manifest"))
    return paths, files_in(paths, args.recursive), cfg, manifest, labels


def files_in(paths: list[Path], recursive: bool, quiet: bool = False) -> list[Path]:
    """All the files in the files and folders given."""
    try:
        files = psd_files(paths, lambda text: quiet or print(f"Note: {text}", file=sys.stderr), recursive)
    except QueryError as e:
        raise InputError(str(e)) from None
    if not files:
        raise InputError("no .psd files, or .txt files with trees, in " + ", ".join(map(str, paths)))
    return files


def reformat_files(args) -> int:
    """annotald2 --reformat WHAT: correct one thing in all the files."""
    if args.query or args.format_check:
        raise InputError(f"--reformat and {'--query' if args.query else '--format-check'} are different things to do: give one of them")
    if args.reformat not in reformat.WHAT:
        names = ", ".join(reformat.WHAT)
        raise InputError(f"--reformat: there is no {args.reformat!r}. Say what to correct before the files: {names}")
    _, files, _, _, labels = files_to_check(args)
    return reformat.run(args.reformat, files, set(labels), args.dry_run)


def format_check(args) -> int:
    """annotald2 --format-check: list the problems, or open the trees that
    have them. No Treebank Studio, and not the corpus's own checks."""
    if args.query:
        raise InputError("--format-check and --query are different ways to start: give one of them")
    if args.output and args.all:
        raise InputError("give --all (every problem here) or --output (every problem in a file), not both")
    only = formatcheck.kinds_option(args.only)
    output = Path(args.output).expanduser() if args.output else None
    if output:
        formatcheck.check_output(output)
    paths, files, cfg, manifest, labels = files_to_check(args)
    first = paths[0] if paths[0].is_file() else paths[0] / "x.psd"
    marker = marker_option(args.split_word_marker or cfg.get("split_word_marker"))
    lemmas = lemma_option(args.lemma_separator if args.lemma_separator is not None else cfg.get("lemma_separator"),
                          manifest or cfg.get("manifest"))
    escape_dash = args.escape_dash or bool(only and "unescaped-dash" in only)
    listing = bool(args.list or args.all or args.output)
    if not listing:  # before the files are read, which may take a while
        settings = settings_files(first, args.settings or cfg.get("settings"))
    report = formatcheck.check_files(files, labels, marker, only, lemmas, escape_dash)
    if output:
        report.write(output)
    if not listing:
        name = paths[0].name if len(paths) == 1 else f"{len(files)} files"
        doc = FormatSession(name, report, settings, set(labels), only, escape_dash, renumber=not args.no_renumber,
                            lemma_given=lemmas, show_lemmas=bool(args.lemmas or cfg.get("lemmas")), marker_given=marker)
        if doc.groups:
            report.show_counts()
            for text in doc.warnings():
                print(f"Warning: {text}")
            n = len(doc.groups)
            print(f"\nEditing the {n:,} tree{'s' * (n != 1)} with problems (--list lists the problems instead)")
            doc.punctuation = labels
            if args.inject_js:
                doc.inject_js = Path(args.inject_js).read_text(encoding="utf-8")
            print(f"Settings: {', '.join(map(str, settings)) or 'built-in defaults'}")
            run_server(serve(doc, "127.0.0.1", args.port), args.no_browser)
            return 0
        if report.problems:
            print("There are no trees to open for these problems:\n")
    try:
        # cut short only where a person would have to scroll through it
        report.show(full=args.all or not sys.stdout.isatty(), output=output)
        sys.stdout.flush()
    except BrokenPipeError:  # annotald2 ... | head
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 1 if report.found else 0


def settings_files(first: Path, given) -> list[Path]:
    """The settings files, which must be there and readable."""
    settings = find_settings(first, given)
    for f in settings:
        if not f.is_file():
            raise InputError(f"no such settings file: {f}{similar(f, ('.js',))}")
    settings = [f.resolve() for f in settings]
    settings_js(settings)
    return settings


def run_server(httpd, no_browser: bool) -> None:
    """Until Ctrl-C."""
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"Open {url}  —  press Ctrl-C to stop", flush=True)
    if not no_browser:
        # once the server below is running (and, under WSL, reachable)
        threading.Thread(target=open_browser, args=(url,), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        httpd.server_close()


def run(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    # a Windows console may not be UTF-8: a file name it cannot show must
    # not stop Annotald
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    args.paths = expand(args.paths)
    if args.query is not None and not args.query.strip():
        raise InputError("the query is empty (give --query a .pacql file, or the query itself in quotes)")
    if args.recursive and not (args.query or args.format_check or args.reformat is not None or args.wordcount):
        raise InputError("--recursive is for folders, with --query, --format-check, --reformat or --wordcount")
    if args.plain and not args.wordcount:
        raise InputError("--plain is for --wordcount")
    if args.wordcount and (args.query or args.format_check or args.reformat is not None):
        raise InputError("--wordcount only counts: give it without --query, --format-check or --reformat")
    if args.dry_run and args.reformat is None:
        raise InputError("--dry-run is for --reformat")
    if args.format_check and args.reformat is None:
        return format_check(args)
    for option in ("list", "all", "output", "only", "escape-dash"):
        if getattr(args, option.replace("-", "_")):
            raise InputError(f"--{option} is for --format-check")
    if args.reformat is not None:
        return reformat_files(args)
    if args.wordcount:
        return wordcount.run(files_in([find_file(p, True) for p in args.paths], args.recursive, args.plain), args.plain)
    if not args.query and len(args.paths) != 1:
        raise InputError("give one .psd file (or use --query to search several files)")
    if args.query:
        name, text, base = read_query(args.query, args.paths)
    paths = [find_file(p, bool(args.query)) for p in args.paths]
    # the config and settings are those of the first file (or folder)
    first = paths[0] if paths[0].is_file() else paths[0] / "x.psd"
    cfg, origin = config.load(first, warn=lambda text: print(f"annotald2: warning: {text}", file=sys.stderr))
    for key in config.KEYS:
        if getattr(args, key) is None and key in cfg:
            setattr(args, key, cfg[key])
        else:
            origin.pop(key, None)
    settings = settings_files(first, args.settings)
    # what the command line names must be there; what a config file names is
    # reported, and the file can still be edited without it
    if args.manifest and "manifest" not in origin:
        args.manifest = str(Path(args.manifest).expanduser())
        if problem := manifest_problem(args.manifest):
            raise InputError(problem)
    # a manifest that a config file names but that is not there: the checks
    # run without it rather than not at all (one that is there but cannot be
    # read still turns them off, to be fixed)
    missing_manifest = None
    if args.manifest and not Path(args.manifest).exists():
        missing_manifest, args.manifest = args.manifest, None
    checks_dir = find_checks_dir(args.checks, first, settings)
    if args.checks and "checks" not in origin and (problem := checks_problem(checks_dir)):
        raise InputError(f"--checks: {problem}")
    lemma_given = lemma_option(args.lemma_separator, args.manifest)
    marker_given = marker_option(args.split_word_marker)
    format_checks = format_checks_option(args.format_checks)
    worker = TbsWorker(tbs_command(args.tbs), args.manifest)
    # what the command line or a config file says goes over what Treebank
    # Studio finds in the files
    if lemma_given is not None:
        worker.overrides["lemma_separator"] = lemma_given or None
    if marker_given is not None:
        worker.overrides["split_word_marker"] = marker_given
    # the folder the reading settings are for, asked about first
    home = settings_folder(paths)
    worker.settings_folder = home
    if not args.query:
        worker.settings_file = paths[0]
    if args.query:
        try:
            doc = QuerySession(name, text, paths, settings, worker, renumber=not args.no_renumber, base=base,
                               lemma_given=lemma_given, show_lemmas=bool(args.lemmas), marker_given=marker_given,
                               recursive=args.recursive)
        except QueryError as e:
            worker.close()
            raise InputError(str(e)) from None
        if not doc.groups:
            print(f"No trees match ({doc.ntrees} trees in {len(doc.docs)} files searched, {doc.seconds:.1f} s).")
            for note in doc.notes:
                print(f"Note: {note}")
            worker.close()
            return 0
        print(f"Found {len(doc.groups)} trees in {doc.seconds:.1f} s")
        for note in doc.notes:
            print(f"Note: {note}")
    else:
        try:
            doc = Document(paths[0], settings, renumber=not args.no_renumber)
        except PsdError as e:
            raise InputError(f"cannot read {paths[0]}: {e}") from None
        except OSError as e:
            raise InputError(f"cannot read {paths[0]}: {reason(e)}") from None

    # corpus tips (tips.py) are experimental and wait for a way to search
    # the corpus indexes Treebank Studio already has
    if args.tips and not args.no_tips:
        print("Tips: not available in this version", flush=True)

    if checks_dir:
        doc.checker = Checker(checks_dir, tbs_command(args.tbs), args.manifest, worker)
    # how Treebank Studio reads the files (asked only if it is used)
    reading = worker.reading_settings() if (doc.checker and not doc.checker.status) or args.query or args.save \
        else None
    if not args.query:
        doc.show_lemmas = bool(args.lemmas)
        doc.lemma_given = lemma_given
        doc.marker_given = marker_given
        worker.word_format = word_format(doc)
    doc.format_checks = format_checks
    doc.punctuation = punctuation_labels(reading, args.manifest)
    if args.inject_js:
        doc.inject_js = Path(args.inject_js).read_text(encoding="utf-8")
    httpd = serve(doc, "127.0.0.1", args.port)
    if args.query:
        print(f"Editing the trees {doc.name!r} finds in {len(doc.docs)} files")
    else:
        print(f"Editing {paths[0]} ({len(doc.trees)} trees)")
    if doc.word_note:
        print(doc.word_note)
    print(f"Settings: {', '.join(map(str, settings)) or 'built-in defaults'}")
    if doc.checker:
        shown = checks_dir.resolve() if checks_dir else checks_dir
        if doc.checker.status:
            print(f"Checks: {shown} (off: {doc.checker.status})")
        else:
            print(f"Checks: {shown}{doc.checker.summary()}")
    if args.manifest:
        print(f"Manifest: {args.manifest}" + (" (cannot be read: see above)" if manifest_problem(args.manifest) else ""))
    elif missing_manifest:
        print(f"Manifest: {missing_manifest} (not found: "
              + ("not used)" if reading or not (doc.checker and not doc.checker.status)
                 else "the checks run without it, so punctuation counts as words in them)"))
    if reading:
        print(f"Reading: {reading['describe']} ({reading['how']})")
    elif doc.checker and not doc.checker.status and not args.manifest:
        print(MANIFEST_HINT)
    for key, where in sorted(origin.items()):
        print(f"  ({key} from {where})")
    if args.save:
        missing_in = origin.get("manifest") if missing_manifest else None
        missing_in = Path(missing_in) if missing_in and Path(missing_in).name == "annotald.toml" else None
        for line in save(home, reading, checks_dir, bool(args.checks) and "checks" not in origin, missing_in):
            print(line)
    elif reading:
        # only what would otherwise be found again or lost: a guess, and
        # --checks; a recognized corpus's settings are found every time
        # (--save gives an editable copy of them when asked)
        keep = []
        if reading.get("toml") and reading.get("kind") in ("guessed", "header"):
            keep.append(f"these settings in {Path(reading.get('folder') or home) / 'treebankstudio.toml'}")
        if args.checks and "checks" not in origin:
            where = config.find_project_file(home / "x.psd") or home / "annotald.toml"
            keep.append(f"the checks folder in {where}")
        if keep:
            print(f"  To keep {' and '.join(keep)}, add --save to the same command")
    try:
        run_server(httpd, args.no_browser)
    finally:
        worker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
