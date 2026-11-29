"""Checks: the project's PaCQL queries for things the guidelines rule out,
run by Treebank Studio on the trees being edited.

A project keeps its checks as a folder of ``.pacql`` files, one check each
(the file name is the check's name; its first ``# `` line describes it).
Annotald starts ``tbs check-server`` once and sends it the unsaved trees
after each edit; Treebank Studio indexes them in a temporary index and runs
every check (a few hundred trees: well under a second), and the hits come
back as tree positions and paths to the flagged node.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import threading
from pathlib import Path


def find_checks_dir(given: str | None, psd: Path, settings=None) -> Path | None:
    """--checks, else a checks/ folder next to the (first) settings file, the
    .psd file, or in the current directory."""
    if given:
        return Path(given)
    if isinstance(settings, list):
        settings = settings[0] if settings else None
    for base in ([Path(settings).parent] if settings else []) + [psd.parent, Path.cwd()]:
        cand = base / "checks"
        if cand.is_dir() and any(cand.glob("*.pacql")):
            return cand
    return None


def tbs_command(given: str | None) -> list[str] | None:
    """How to run Treebank Studio's command line: a folder with a Treebank
    Studio checkout (run through uv), a command, $ANNOTALD_TBS, or `tbs` on
    the PATH."""
    given = given or os.environ.get("ANNOTALD_TBS")
    if given:
        p = Path(given).expanduser()
        if p.is_dir():
            return ["uv", "run", "--quiet", "--project", str(p), "tbs"]
        return shlex.split(given)
    found = shutil.which("tbs")
    return [found] if found else None


def load_checks(folder: Path) -> list[dict]:
    out = []
    for p in sorted(folder.glob("*.pacql")):
        text = p.read_text(encoding="utf-8")
        desc = next((line[1:].strip() for line in text.splitlines() if line.startswith("#")), p.stem)
        out.append({"name": p.stem, "description": desc, "query": text})
    return out


def tbs_env() -> dict:
    """The environment Treebank Studio runs in: Python's UTF-8 mode, so that
    on Windows the trees go through the pipes as UTF-8 (not the console's
    code page, which has no Hebrew letters and mangles others)."""
    return {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}


class TbsError(RuntimeError):
    pass


class TbsWorker:
    """One `tbs check-server` process, started when first needed and again
    if it stops. Shared by the checks and the query search."""

    def __init__(self, command: list[str] | None, manifest: str | None = None):
        self.command = command
        self.manifest = manifest
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _start(self) -> None:
        cmd = self.command + ["check-server"] + (["-m", self.manifest] if self.manifest else [])
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
                                     env=tbs_env())

    def request(self, psd_text: str, queries: list[tuple[str, str]], base: str | Path | None = None) -> dict:
        """Run named queries on the trees in psd_text: {"hits": [{"check",
        "tree", "path"}], "errors": {name: message}, ...}. TbsError if
        Treebank Studio cannot be run."""
        if self.command is None:
            raise TbsError("Treebank Studio not found (give its folder with --tbs)")
        with self.lock:
            for attempt in (1, 2):
                if self.proc is None or self.proc.poll() is not None:
                    try:
                        self._start()
                    except OSError as e:
                        raise TbsError(f"cannot start Treebank Studio: {e}") from None
                try:
                    req = {"psd": psd_text, "checks": [list(q) for q in queries]}
                    if base is not None:
                        # where 'define: FILE' in a query is read from
                        req["base"] = str(base)
                    self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                    self.proc.stdin.flush()
                    line = self.proc.stdout.readline()
                    if not line:
                        raise BrokenPipeError(self.proc.stderr.read()[-500:] if self.proc.poll() is not None else "")
                    res = json.loads(line)
                    if "error" in res:
                        raise TbsError(res["error"])
                    return res
                except (BrokenPipeError, OSError, ValueError) as e:
                    self.proc = None
                    if attempt == 2:
                        raise TbsError(f"Treebank Studio stopped: {e}".strip()) from None
        raise TbsError("unreachable")

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.proc:
            for pipe in (self.proc.stdout, self.proc.stderr):
                if pipe:
                    pipe.close()


class Checker:
    def __init__(self, folder: Path | None, command: list[str] | None, manifest: str | None = None,
                 worker: TbsWorker | None = None):
        self.folder = folder
        self.command = command
        self.worker = worker or TbsWorker(command, manifest)
        self.broken: str | None = None

    @property
    def proc(self):
        return self.worker.proc

    @property
    def status(self) -> str | None:
        """Why checks are off, or None if they are on."""
        if self.folder is None:
            return "no checks folder"
        if self.command is None:
            return "Treebank Studio not found (give its folder with --tbs)"
        return self.broken

    def run(self, psd_text: str) -> dict:
        checks = load_checks(self.folder)
        info = [{"name": c["name"], "description": c["description"]} for c in checks]
        try:
            res = self.worker.request(psd_text, [(c["name"], c["query"]) for c in checks], base=self.folder)
        except TbsError as e:
            self.broken = str(e)
            return {"disabled": self.broken}
        self.broken = None
        res["checks"] = info
        return res

    def close(self) -> None:
        self.worker.close()
