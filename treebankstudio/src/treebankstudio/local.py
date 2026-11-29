"""Treebank Studio on one's own computer: where the
indexes and settings live, the list of the user's corpora, and adding,
reindexing and removing a corpus.

A corpus is a folder of .psd files. `add` writes two files next to them,
which the user may edit and keep with the corpus (e.g. in its git
repository): treebankstudio.toml (how to read the files) and texts.tsv
(one row per file: text id, year, genre ...; any columns). The index goes
to the user's data folder; the list of corpora (corpora.json) records
where each one's files are, so that `reindex` can rebuild it.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from . import guess as guessing
from . import indexfiles

CONFIG_NAME = "treebankstudio.toml"
TEXTS_NAME = "texts.tsv"

# corpora Treebank Studio recognizes by a file of theirs, with its own
# description of them (known/<id>.toml, written by tools/known_corpora.py):
# nothing is written into the user's folder
KNOWN_DIR = Path(__file__).parent / "known"
SIGNATURES = {
    "WORDCOUNT-PPCME2": "ppcme2-r4",
    "WORDCOUNT-PPCEME": "ppceme-r3",
    "WORDCOUNT-PPCMBE2": "ppcmbe2-r1",
}
# the release folders' own names, for a copy without the WORDCOUNT files
FOLDER_NAMES = {
    "PPCME2-RELEASE-4": "ppcme2-r4",
    "PPCEME-RELEASE-3": "ppceme-r3",
    "PPCMBE2-RELEASE-1": "ppcmbe2-r1",
}


def data_dir() -> Path:
    """Where indexes and the list of corpora live: $TBS_HOME, or the
    system's place for program data."""
    if os.environ.get("TBS_HOME"):
        d = Path(os.environ["TBS_HOME"])
    elif sys.platform == "win32":
        d = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "TreebankStudio"
    elif sys.platform == "darwin":
        d = Path.home() / "Library" / "Application Support" / "TreebankStudio"
    else:
        d = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "treebankstudio"
    return d


def index_dir() -> Path:
    return data_dir() / "indexes"


def _registry_path() -> Path:
    return data_dir() / "corpora.json"


def registry() -> dict[str, dict]:
    p = _registry_path()
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _save_registry(reg: dict):
    p = _registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(p)


class LocalError(Exception):
    pass


def folder_gone(corpus_id: str, folder: Path) -> "LocalError":
    """The error for a corpus whose folder is no longer there (moved,
    renamed or deleted), saying what to do."""
    return LocalError(
        f"the folder of corpus {corpus_id!r} is gone: {folder}\n"
        f"If it moved: treebankstudio corpus remove {corpus_id}, then "
        f"treebankstudio corpus add <its new folder>.\n"
        f"If you no longer want it: treebankstudio corpus remove {corpus_id}.")


# folder names that say nothing about the corpus (such as yiddish/finished):
# the id is then taken from the folder above
GENERIC_FOLDERS = {"finished", "final", "psd", "psds", "corpus", "corpora", "data", "files", "trees",
                   "parsed", "release", "done", "output", "out", "src", "source", "sources", "text", "texts"}


def folder_label(folder: Path) -> str:
    """A name for a corpus from its folder: the first folder name, going
    up, that is not a generic one."""
    for f in [folder, *folder.parents]:
        if f.name and f.name.lower() not in GENERIC_FOLDERS:
            return f.name
    return folder.name or "corpus"


def _slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.").lower()
    return s or "corpus"


def _toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)          # a TOML basic string is a JSON string


def _toml_list(xs) -> str:
    return "[" + ", ".join(_toml_str(x) for x in xs) + "]"


def write_config(folder: Path, corpus_id: str, name: str, files_glob: str, g) -> Path:
    lines = [
        "# How Treebank Studio reads this corpus. Written by 'treebankstudio corpus add'",
        f"# ({datetime.now():%Y-%m-%d}) from what it found in the files; edit as needed and",
        "# run 'treebankstudio corpus reindex " + corpus_id + "' afterwards.",
        "",
        "[corpus]",
        f"id = {_toml_str(corpus_id)}",
        f"name = {_toml_str(name)}",
        'version = ""',
        'license = ""',
        f"files = {_toml_str(files_glob)}",
        "",
        "[format]",
        f"id_label = {_toml_str(g.id_label)}",
        "# terminals under these labels are not words (word counts, strings)",
        f"punctuation_labels = {_toml_list(g.punctuation_labels)}",
        f"code_labels = {_toml_list(g.code_labels)}",
    ]
    if g.skip_root_labels:
        lines += ["# trees that consist only of one of these are bookkeeping, not sentences",
                  f"skip_root_labels = {_toml_list(g.skip_root_labels)}"]
    if g.lemma_separator:
        lines += ["# words are written word-lemma", f"lemma_separator = {_toml_str(g.lemma_separator)}"]
    lines += [
        "",
        "[metadata]",
        "# the text attributes come from texts.tsv: one row per file, first column the",
        "# file name; every other column is an attribute (where: and meta: in queries).",
        "# Files with the same textid are one text.",
        'text_key = "textid"',
        "",
        "[[metadata.tables]]",
        f"file = {_toml_str(TEXTS_NAME)}",
        'key_column = "file"',
        'key = "{_file}"',
        "",
    ]
    p = folder / CONFIG_NAME
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def known_corpus(folder: Path) -> str | None:
    """The id of a corpus Treebank Studio recognizes in `folder`, if any."""
    for sig, cid in SIGNATURES.items():
        if (folder / sig).is_file() and (KNOWN_DIR / f"{cid}.toml").is_file():
            return cid
    cid = FOLDER_NAMES.get(folder.name)
    if cid and (folder / "corpus" / "psd").is_dir() and (KNOWN_DIR / f"{cid}.toml").is_file():
        return cid
    return None


def known_corpora_in(folder: Path) -> list[tuple[Path, str]]:
    """(folder, id) of the recognized corpora: the folder itself, or the
    folders in it (the folder ppche4 of the PPCHE release, say)."""
    cid = known_corpus(folder)
    if cid:
        return [(folder, cid)]
    return [(sub, c) for sub in sorted(p for p in folder.iterdir() if p.is_dir())
            if (c := known_corpus(sub))]


def _known_config(folder: Path, cid: str) -> Path:
    """Treebank Studio's description of a recognized corpus with the paths
    made absolute, kept in the data folder (configs/<id>.toml)."""
    text = (KNOWN_DIR / f"{cid}.toml").read_text(encoding="utf-8")

    def absolute(m):
        return f'{m.group(1)}{_toml_str((folder / json.loads(m.group(2))).as_posix())}'
    text = re.sub(r'^(files = )("[^"]*")', absolute, text, flags=re.M)
    p = data_dir() / "configs" / f"{cid}.toml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def add_any(folder: str | Path, name: str | None = None, corpus_id: str | None = None,
            quiet: bool = False, out=sys.stderr) -> list[tuple[str, dict]]:
    """Add the corpus in `folder`, or each recognized corpus in it (known
    releases such as the PPCHE ones are added with Treebank Studio's own
    description; any other folder of .psd files with add())."""
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise LocalError(f"no such folder: {folder}")
    known = [] if (folder / CONFIG_NAME).exists() else known_corpora_in(folder)
    if not known:
        return [add(folder, name=name, corpus_id=corpus_id, quiet=quiet, out=out)]
    done = []
    reg = registry()
    for sub, cid in known:
        if cid in reg and Path(reg[cid]["folder"]) != sub:
            raise LocalError(f"{cid} is already added from {reg[cid]['folder']}; "
                             f"remove it first: treebankstudio corpus remove {cid}")
        print(f"{sub.name}: recognized as {cid}", file=out)
        config = _known_config(sub, cid)
        info = _build(cid, config, quiet=quiet)
        with file_lock("registry"):
            reg = registry()
            reg[cid] = {"folder": str(sub), "config": str(config), "known": True,
                        "added": reg.get(cid, {}).get("added") or f"{datetime.now():%Y-%m-%d %H:%M}",
                        "indexed": f"{datetime.now():%Y-%m-%d %H:%M}"}
            _save_registry(reg)
        done.append((cid, info))
    return done


def _psd_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.glob("*.psd") if p.is_file())


@contextlib.contextmanager
def file_lock(name: str, out=sys.stderr):
    """A lock between processes (a corpus being rebuilt, the list of
    corpora being written): two commands, or a command and the local
    server, never rebuild one index at the same time.
    Released when the process ends, however it ends."""
    d = data_dir() / "locks"
    d.mkdir(parents=True, exist_ok=True)
    f = open(d / f"{name}.lock", "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.2)
        else:
            import fcntl
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                if name != "registry":
                    print(f"Waiting for another rebuild of {name} to finish ...", file=out)
                fcntl.flock(f, fcntl.LOCK_EX)
        yield
    finally:
        f.close()


def _build(corpus_id: str, config: Path, quiet: bool = False) -> dict:
    from .indexer import build_index
    from .manifest import Manifest
    m = Manifest.load(config)
    if m.id != corpus_id:
        raise LocalError(f"{config} names the corpus {m.id!r}, not {corpus_id!r}")
    index_dir().mkdir(parents=True, exist_ok=True)
    # each build is a new generation of the index (indexfiles.py): a running
    # server goes on searching the old one until the new one is there, and
    # then picks it up by itself (web/server.py, refresh)
    with file_lock(corpus_id):
        out = indexfiles.next_path(index_dir(), corpus_id)
        info = build_index(m, out, progress=not quiet)
        indexfiles.prune(index_dir(), corpus_id)
        return info


def add(folder: str | Path, name: str | None = None, corpus_id: str | None = None,
        quiet: bool = False, out=sys.stderr) -> tuple[str, dict]:
    """Add the corpus in `folder` (its .psd files): write treebankstudio.toml
    and texts.tsv there if they are not there yet, build the index, and
    remember the corpus. Returns (corpus id, index info)."""
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise LocalError(f"no such folder: {folder}")
    config = folder / CONFIG_NAME
    reg = registry()
    if config.exists():
        from .manifest import Manifest
        corpus_id = Manifest.load(config).id
        print(f"Using the existing {config}", file=out)
    else:
        files = _psd_files(folder)
        if not files:
            raise LocalError(f"no .psd files in {folder}")
        corpus_id = _slug(corpus_id or name or folder_label(folder))
        base, k = corpus_id, 2
        while corpus_id in reg and Path(reg[corpus_id]["folder"]) != folder:
            corpus_id, k = f"{base}-{k}", k + 1
        print(f"Looking at {len(files)} files ...", file=out)
        g = guessing.guess(files)
        for n in g.notes:
            print(f"  note: {n}", file=out)
        write_config(folder, corpus_id, name or folder_label(folder), "*.psd", g)
        texts = folder / TEXTS_NAME
        keep = guessing.read_texts(texts) if texts.exists() else {}
        guessing.write_texts(texts, files, keep)
        print(f"Wrote {config.name} (ID label {g.id_label}; punctuation "
              f"{', '.join(g.punctuation_labels) or 'none'}; codes {', '.join(g.code_labels)}; "
              f"{'lemmas' if g.lemma_separator else 'no lemmas'})", file=out)
        print(f"Wrote {texts.name} ({len(files)} files; edit it to correct or add text attributes)",
              file=out)
    if corpus_id in reg and Path(reg[corpus_id]["folder"]) != folder:
        raise LocalError(f"a corpus {corpus_id!r} is already added from {reg[corpus_id]['folder']}; "
                         "change the id in " + str(config))
    info = _build(corpus_id, config, quiet=quiet)
    with file_lock("registry"):
        reg = registry()
        reg[corpus_id] = {"folder": str(folder), "config": str(config),
                          "added": reg.get(corpus_id, {}).get("added") or f"{datetime.now():%Y-%m-%d %H:%M}",
                          "indexed": f"{datetime.now():%Y-%m-%d %H:%M}"}
        _save_registry(reg)
    return corpus_id, info


REMOVED_NAME = "texts.removed.tsv"


def sync_texts(folder: Path, files: list[Path], out=sys.stderr) -> tuple[list[str], list[str]]:
    """Bring texts.tsv in line with the files there are now: a guessed row
    for each new file; the rows of files that are gone (parts merged into
    one file, a renamed file) moved to texts.removed.tsv, never dropped
    unseen, so values typed into them can be copied to their successor.
    Rows of files still there stay as they are. Returns (new, gone) file
    names (a corpus's team may merge the parts of a text, say)."""
    texts = folder / TEXTS_NAME
    if not texts.exists():
        return [], []
    rows = guessing.read_texts(texts)
    names = {f.name for f in files}
    new = [f.name for f in files if f.name not in rows]
    gone = [n for n in rows if n not in names]
    if not new and not gone:
        return [], []
    if gone:
        removed = folder / REMOVED_NAME
        old = guessing.read_texts(removed) if removed.exists() else {}
        old.update({n: rows[n] for n in gone})
        guessing.write_texts(removed, [folder / n for n in old], old, keep_columns=True)
    guessing.write_texts(texts, files, {n: r for n, r in rows.items() if n in names})
    if new:
        print(f"{len(new)} new file(s): rows guessed from the name in {TEXTS_NAME} (check them): "
              + ", ".join(new), file=out)
    if gone:
        print(f"{len(gone)} file(s) no longer there: their rows moved to {REMOVED_NAME}: "
              + ", ".join(gone), file=out)
    return new, gone


def reindex(corpus_id: str, quiet: bool = False, out=sys.stderr) -> dict:
    """Rebuild the index from the corpus's files as they are now (files may
    have been added, renamed, merged or removed since the last time), after
    bringing texts.tsv in line with them (sync_texts)."""
    reg = registry()
    if corpus_id not in reg:
        raise LocalError(f"no corpus {corpus_id!r}; added: {', '.join(sorted(reg)) or 'none'}")
    folder = Path(reg[corpus_id]["folder"])
    config = Path(reg[corpus_id]["config"])
    if not folder.is_dir():
        raise folder_gone(corpus_id, folder)
    if not config.exists():
        raise LocalError(f"{config} is gone; add the corpus again: treebankstudio corpus add {folder}")
    from .manifest import Manifest, ManifestError
    try:
        files = Manifest.load(config).files()
    except ManifestError as e:
        raise LocalError(str(e)) from None
    sync_texts(folder, files, out=out)
    info = _build(corpus_id, config, quiet=quiet)
    with file_lock("registry"):
        reg = registry()
        if corpus_id in reg:
            reg[corpus_id]["indexed"] = f"{datetime.now():%Y-%m-%d %H:%M}"
            _save_registry(reg)
    return info


def remove(corpus_id: str) -> Path:
    """Forget a corpus and delete its index; its files are not touched."""
    with file_lock(corpus_id), file_lock("registry"):
        reg = registry()
        if corpus_id not in reg:
            raise LocalError(f"no corpus {corpus_id!r}; added: {', '.join(sorted(reg)) or 'none'}")
        entry = reg.pop(corpus_id)
        for p in indexfiles.all_files(index_dir(), corpus_id):
            if p.is_dir():
                import shutil
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
        if entry.get("known"):                 # our own copy of its description
            Path(entry["config"]).unlink(missing_ok=True)
        _save_registry(reg)
    return Path(entry["folder"])


def listing() -> list[tuple[str, dict, bool]]:
    """(id, entry, index present) for each added corpus."""
    have = indexfiles.current(index_dir())
    return [(cid, e, cid in have) for cid, e in sorted(registry().items())]


def free_port(start: int = 8765, tries: int = 50) -> int:
    import socket
    for port in range(start, start + tries):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise LocalError(f"no free port between {start} and {start + tries - 1}")


# -- the per-user local server --
#
# One Treebank Studio server per user serves all of the user's corpora.
# Anyone may start it (the command `treebankstudio`, Annotald); it stops by
# itself after IDLE_MINUTES unused, or with `treebankstudio stop`. While it
# runs, <data dir>/server.json (readable by the user only) says where it is:
# {"pid", "port", "version", "token", "started"}. Commands such as `corpus
# add` and `query` do not need it: they work on the files, and the server
# picks up rebuilt indexes by itself.

IDLE_MINUTES = 30


def server_file() -> Path:
    return data_dir() / "server.json"


def log_file() -> Path:
    return data_dir() / "logs" / "server.log"


def write_server_file(info: dict) -> None:
    """Written by the server once it listens; readable by its owner only."""
    p = server_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(info, f)
    os.replace(tmp, p)


def remove_server_file(pid: int) -> None:
    """Removed by the server when it stops, if it is still its own."""
    p = server_file()
    try:
        if json.loads(p.read_text(encoding="utf-8")).get("pid") == pid:
            p.unlink()
    except (OSError, ValueError):
        pass


def last_stop_file() -> Path:
    return data_dir() / "last-stop.json"


def write_last_stop(info: dict) -> None:
    """Written by the server as it stops: when, why, version, pid."""
    try:
        last_stop_file().write_text(json.dumps(info), encoding="utf-8")
    except OSError:
        pass


def read_last_stop() -> dict | None:
    try:
        return json.loads(last_stop_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def not_running_message() -> str:
    """'Not running', with when and why it last stopped, if known."""
    msg = "Treebank Studio is not running."
    last = read_last_stop()
    if last and last.get("stopped"):
        when = last["stopped"].replace("T", " ")
        msg += f" It stopped at {when}" + (f" ({last['why']})" if last.get("why") else "") + "."
    return msg + " It starts by itself when needed, or with: treebankstudio start"


def stuck_server() -> dict | None:
    """server.json of a server whose process is alive but does not answer
    (busy or hung), so that stop can still end it."""
    info = read_server_file()
    if info and info.get("pid") and _alive(int(info["pid"])) and ping(info) is None:
        return info
    return None


def read_server_file() -> dict | None:
    try:
        return json.loads(server_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _request(info: dict, method: str, path: str, body: dict | None = None, timeout: float = 3.0):
    import urllib.request
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(f"http://127.0.0.1:{info['port']}{path}", data=data, method=method,
                                 headers={"X-TBS-Token": info["token"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def ping(info: dict | None, timeout: float = 3.0) -> dict | None:
    """The server's /api/local/hello, or None if it does not answer."""
    if not info:
        return None
    try:
        h = _request(info, "GET", "/api/local/hello", timeout=timeout)
        return h if h.get("app") == "treebankstudio" else None
    except Exception:
        return None


def _version_key(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def running_server() -> dict | None:
    """server.json of a server that answers, with its hello as "hello"."""
    info = read_server_file()
    h = ping(info)
    if h is None:
        return None
    return {**info, "hello": h}


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import subprocess
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        return str(pid) in r.stdout
    try:            # a server this process started and that has ended: reap it
        if os.waitpid(pid, os.WNOHANG)[0] == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stop_server(info: dict | None = None, wait: float = 15.0, why: str = "asked") -> bool:
    """Ask the server to stop and wait until it has; False if none ran."""
    info = info or running_server()
    if not info:
        return False
    try:
        _request(info, "POST", "/api/local/stop", {"why": why})
    except Exception:
        pass
    deadline = time.time() + wait
    while time.time() < deadline and _alive(info["pid"]):
        time.sleep(0.1)
    if _alive(info["pid"]):
        import signal
        os.kill(info["pid"], signal.SIGTERM)
    remove_server_file(info["pid"])
    return True


START_MARK = "TBS_SERVER_START"       # environment: the mark start_server waits for


def start_server(wait: float = 30.0, port: int = 0, idle_minutes: float = IDLE_MINUTES) -> dict:
    """Start a server, detached from this process and its terminal, and
    wait until it answers. Its output goes to logs/server.log."""
    import subprocess
    log = log_file()
    log.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "treebankstudio", "serve", "--local", "--port", str(port),
           "--idle", str(idle_minutes)]
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    # the new server is known by this mark in its server.json, not by the
    # pid: on Windows a venv's python.exe is a launcher that runs the real
    # Python as a child, so the server's pid is not proc.pid (found running
    # the tests on Windows)
    import secrets
    mark = secrets.token_hex(8)
    with open(log, "a", encoding="utf-8") as out:
        out.write(f"\n== {datetime.now():%Y-%m-%d %H:%M:%S} starting: {' '.join(cmd)}\n")
        out.flush()
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                env={**os.environ, "PYTHONUNBUFFERED": "1", START_MARK: mark}, **kw)
    deadline = time.time() + wait
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        info = read_server_file()
        if info and (info.get("start") == mark or info.get("pid") == proc.pid) \
                and ping(info, timeout=1.0):
            return running_server() or info
        time.sleep(0.1)
    tail = "".join(log.read_text(encoding="utf-8", errors="replace").splitlines(True)[-15:])
    raise LocalError(f"Treebank Studio did not start (see {log}):\n{tail}")


def code_stamp() -> str:
    """A stamp of the program's Python files (names, sizes, times), so that
    a server started from older code is noticed although the version is the
    same: an editable install (`uv tool install --editable`) runs the
    repository's code, which changes without a new version. The web pages
    are read from disk on each request and need no restart, so only .py
    files count."""
    import hashlib
    root = Path(__file__).resolve().parent
    h = hashlib.sha1()
    for f in sorted(root.rglob("*.py")):
        try:
            st = f.stat()
        except OSError:
            continue
        h.update(f"{f.relative_to(root)}:{st.st_size}:{st.st_mtime_ns}\n".encode())
    return h.hexdigest()[:16]


def ensure_server(port: int = 0, idle_minutes: float = IDLE_MINUTES) -> dict:
    """The running server, or a new one: one that answers with this version
    is used; an older one is stopped and replaced; a newer one is used as it is. One with this
    version but started from older code (an editable install whose files
    changed) is replaced too, unless queries are running in it. A lock keeps
    two callers from starting two servers."""
    from . import __version__
    with file_lock("server"):
        info = running_server()
        if info:
            theirs = info["hello"].get("version", "0")
            if _version_key(theirs) > _version_key(__version__):
                return info
            if _version_key(theirs) == _version_key(__version__):
                # no stamp: started by code from before stamps, so older code too
                if info.get("code") == code_stamp() or info["hello"].get("active_jobs"):
                    return info
                print("Restarting Treebank Studio: its code has changed since it started ...", file=sys.stderr)
                stop_server(info, why="its code changed (replaced by a new start)")
            else:
                print(f"Stopping Treebank Studio {theirs} to start {__version__} ...", file=sys.stderr)
                stop_server(info, why=f"replaced by version {__version__}")
        return start_server(port=port, idle_minutes=idle_minutes)
