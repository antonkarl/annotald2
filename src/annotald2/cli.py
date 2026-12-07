"""Command line entry point: ``annotald2 [-s settings.js] file.psd``."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import threading
import time
import sys
import webbrowser
from pathlib import Path

from . import __version__
from .psd import PsdError
from . import config, errors
from .checks import (Checker, TbsWorker, checks_problem, find_checks_dir, manifest_problem, tbs_command,
                     tbs_env)
from .errors import InputError, read_input, reason
from .query import QueryError, QuerySession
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


def read_query(arg: str) -> tuple[str, str, Path]:
    """(name, text, folder) of --query: a .pacql file, or the query itself.
    The folder is where 'define: FILE' in it is read from: the file's own
    folder, else the current one."""
    p = Path(arg).expanduser()
    if p.is_file():
        return p.stem, read_input(p, "the query file"), p.resolve().parent
    return "query", arg.replace("\\n", "\n"), Path.cwd()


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


def run(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="annotald2", description="Annotate Penn-style treebank (.psd) files in the browser.",
        epilog="With --query, give any number of .psd files and folders: Annotald opens only the trees "
               "the query finds, and saving writes each back into its own file.")
    ap.add_argument("paths", nargs="+", metavar="FILE", help="the .psd file to edit (with --query: files and folders to search)")
    ap.add_argument("-q", "--query", help="edit only the trees this PaCQL query finds: a .pacql file, or the query itself (\\n for new lines)")
    ap.add_argument("-s", "--settings", action="append", help="settings.js file; give it again for more (later ones override earlier ones). Default: settings.js next to the file or in the current directory")
    ap.add_argument("-p", "--port", type=port_number, default=8484, help="port to listen on (default 8484; another free one is picked if taken)")
    ap.add_argument("--no-renumber", action="store_true", help="do not renumber coindices (1, 2, 3, ... per tree) when saving")
    ap.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    ap.add_argument("--checks", help="folder of .pacql checks (default: a checks/ folder next to the settings or the file)")
    ap.add_argument("--tbs", help="Treebank Studio, to run checks and queries: its folder (a checkout) or a command (default: $ANNOTALD_TBS, or tbs on the PATH)")
    ap.add_argument("--manifest", help="the corpus's Treebank Studio manifest, for its format settings (punctuation, CODE, lemmas)")
    ap.add_argument("--lemmas", action="store_true", default=None, help="show the Lemmas checkbox (or lemmas = true in a config file)")
    ap.add_argument("--debug", action="store_true", help="show the Python traceback of an unexpected error (it is always in the log file)")
    # corpus tips are experimental: off unless asked for, and not in --help
    ap.add_argument("--tips", action="append", metavar="CORPUS", help=argparse.SUPPRESS)
    ap.add_argument("--no-tips", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--inject-js", help=argparse.SUPPRESS)  # for the browser tests
    ap.add_argument("--version", action=_Version, nargs=0, help="show the versions of Annotald and Treebank Studio")
    args = ap.parse_args(argv)
    # a Windows console may not be UTF-8: a file name it cannot show must
    # not stop Annotald
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    paths = [Path(p).expanduser().resolve() for p in args.paths]
    if args.query is not None and not args.query.strip():
        raise InputError("the query is empty (give --query a .pacql file, or the query itself in quotes)")
    if not args.query and len(paths) != 1:
        ap.error("give one .psd file (or use --query to search several files)")
    for p in paths:
        if not p.exists() or (not args.query and not p.is_file()):
            ap.error(f"no such file: {p}")
    # the config and settings are those of the first file (or folder)
    first = paths[0] if paths[0].is_file() else paths[0] / "x.psd"
    cfg, origin = config.load(first, warn=lambda text: print(f"annotald2: warning: {text}", file=sys.stderr))
    for key in config.KEYS:
        if getattr(args, key) is None and key in cfg:
            setattr(args, key, cfg[key])
        else:
            origin.pop(key, None)
    settings = find_settings(first, args.settings)
    for f in settings:
        if not f.is_file():
            ap.error(f"no such settings file: {f}")
    settings = [f.resolve() for f in settings]
    settings_js(settings)  # can they be read?
    # what the command line names must be there; what a config file names is
    # reported, and the file can still be edited without it
    if args.manifest and "manifest" not in origin:
        args.manifest = str(Path(args.manifest).expanduser())
        if problem := manifest_problem(args.manifest):
            raise InputError(problem)
    checks_dir = find_checks_dir(args.checks, first, settings)
    if args.checks and "checks" not in origin and (problem := checks_problem(checks_dir)):
        raise InputError(f"--checks: {problem}")
    worker = TbsWorker(tbs_command(args.tbs), args.manifest)
    if args.query:
        name, text, base = read_query(args.query)
        try:
            doc = QuerySession(name, text, paths, settings, worker, renumber=not args.no_renumber, base=base)
        except QueryError as e:
            worker.close()
            raise InputError(str(e)) from None
        if not doc.groups:
            print(f"No trees match ({doc.ntrees} trees in {len(doc.docs)} files searched, {doc.seconds:.1f} s).")
            worker.close()
            return 0
        print(f"Found {len(doc.groups)} trees in {doc.seconds:.1f} s")
    else:
        try:
            doc = Document(paths[0], settings, renumber=not args.no_renumber)
        except PsdError as e:
            print(f"annotald2: cannot read {paths[0]}: {e}", file=sys.stderr)
            return 1
        except UnicodeDecodeError as e:
            print(f"annotald2: {paths[0]} is not valid UTF-8: {e}", file=sys.stderr)
            return 1
        except OSError as e:
            raise InputError(f"cannot read {paths[0]}: {reason(e)}") from None

    # corpus tips (tips.py) are experimental and wait for a way to search
    # the corpus indexes Treebank Studio already has
    if args.tips and not args.no_tips:
        print("Tips: not available in this version", flush=True)

    if checks_dir:
        doc.checker = Checker(checks_dir, tbs_command(args.tbs), args.manifest, worker)
    doc.show_lemmas = bool(args.lemmas)
    if args.inject_js:
        doc.inject_js = Path(args.inject_js).read_text(encoding="utf-8")
    httpd = serve(doc, "127.0.0.1", args.port)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    if args.query:
        print(f"Editing the trees {doc.name!r} finds in {len(doc.docs)} files")
    else:
        print(f"Editing {paths[0]} ({len(doc.trees)} trees)")
    print(f"Settings: {', '.join(map(str, settings)) or 'built-in defaults'}")
    if doc.checker:
        print(f"Checks: {checks_dir}" + (f" (off: {doc.checker.status})" if doc.checker.status else ""))
    for key, where in sorted(origin.items()):
        print(f"  ({key} from {where})")
    print(f"Open {url}  —  press Ctrl-C to stop", flush=True)
    if not args.no_browser:
        # once the server below is running (and, under WSL, reachable)
        threading.Thread(target=open_browser, args=(url,), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        httpd.server_close()
        worker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
