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
import tempfile
import threading
import tomllib
from pathlib import Path

from .errors import InputError, read_input
from .files import file_order


def find_checks_dir(given: str | None, psd: Path, settings=None) -> Path | None:
    """--checks, else a checks/ folder next to the (first) settings file, the
    .psd file, or in the current directory."""
    if given:
        return Path(given).expanduser()
    if isinstance(settings, list):
        settings = settings[0] if settings else None
    for base in ([Path(settings).parent] if settings else []) + [psd.parent, Path.cwd()]:
        cand = base / "checks"
        if cand.is_dir() and any(cand.glob("*.pacql")):
            return cand
    return None


def checks_problem(folder: Path) -> str | None:
    """Why there are no checks in the folder, or None."""
    if not folder.exists():
        return f"no such folder: {folder}"
    if not folder.is_dir():
        return f"not a folder: {folder}"
    if not any(folder.glob("*.pacql")):
        return f"no .pacql files in {folder}"
    return None


def manifest_problem(manifest: str | None) -> str | None:
    """Why Treebank Studio could not read the manifest, or None."""
    if not manifest:
        return None
    if not Path(manifest).is_file():
        return f"no such manifest file: {manifest}"
    try:
        tomllib.loads(Path(manifest).read_text(encoding="utf-8-sig"))
    except OSError as e:
        return f"cannot read the manifest {manifest}: {e.strerror or e}"
    except ValueError as e:  # not TOML, or not UTF-8
        return f"the manifest {manifest} has an error: {e}"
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
        if p.is_file():
            return [str(p)]
        try:
            return shlex.split(given)
        except ValueError as e:
            raise InputError(f"cannot read the Treebank Studio command {given!r}: {str(e).lower()}") from None
    found = shutil.which("tbs")
    return [found] if found else None


def load_checks(folder: Path, errors: dict[str, str] | None = None) -> list[dict]:
    """The folder's checks; one that cannot be read is left out, and why goes
    into ``errors`` under its name."""
    out = []
    for p in sorted(folder.glob("*.pacql"), key=file_order):
        try:
            text = read_input(p, "the check")
        except InputError as e:
            if errors is not None:
                errors[p.stem] = str(e)
            continue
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
        self.word_format: dict[str, str] = {}  # without a manifest: how the files write words
        # without a manifest: how Treebank Studio reads the file being
        # edited (or the first file searched), found as `tbs check` finds it;
        # asked for once (reading_settings)
        self.settings_file: Path | None = None
        # the folder the settings belong to (the one the command names, or
        # the project's): asked about first, as `tbs check FOLDER` reads it
        self.settings_folder: Path | None = None
        self.reading: dict | None = None
        self.asked = False
        # what the command line or a config file says about the words, which
        # goes over what Treebank Studio found
        self.overrides: dict = {}
        self.tmp: tempfile.TemporaryDirectory | None = None
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def _manifest(self) -> str | None:
        """The manifest for Treebank Studio. Without one, its defaults, apart
        from how the files write lemmas and split words."""
        if not self.manifest and (self.reading or (self.settings_file or self.settings_folder) and not self.asked):
            return None  # the settings go with each request ("format")
        if self.manifest:
            text = Path(self.manifest).read_bytes()
            if not text.startswith(b"\xef\xbb\xbf"):
                return self.manifest
            text = text[3:]  # a byte order mark stops older versions
        elif self.word_format:
            text = "\n".join(['[corpus]', 'id = "annotald"', 'files = "*.psd"', '[format]', 'ignore_labels = []',
                              *(f"{k} = {json.dumps(v)}" for k, v in self.word_format.items()), ""]).encode("utf-8")
        else:
            return None
        self.tmp = self.tmp or tempfile.TemporaryDirectory(prefix="annotald2-")
        path = Path(self.tmp.name) / "treebankstudio.toml"
        path.write_bytes(text)
        return str(path)

    def _start(self) -> None:
        manifest = self._manifest()
        cmd = self.command + ["check-server"] + (["-m", manifest] if manifest else [])
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
                                     env=tbs_env())

    def request(self, psd_text: str, queries: list[tuple[str, str]], base: str | Path | None = None,
                hints: bool | str = False) -> dict:
        """Run named queries on the trees in psd_text: {"hits": [{"check",
        "tree", "path"}], "errors": {name: message}, ...}. TbsError if
        Treebank Studio cannot be run. `hints`: judge the queries' patterns by
        the labels of all these trees, as a search does (a whole corpus, not
        a file being edited); a Treebank Studio that can do so answers with
        "notes": {name: [note, ...]} too. `hints="form"`: notes about the
        queries alone, with no trees."""
        if self.command is None:
            raise TbsError("Treebank Studio not found (give its folder with --tbs)")
        problem = manifest_problem(self.manifest)
        if problem:
            raise TbsError(problem)
        req: dict = {"psd": psd_text, "checks": [list(q) for q in queries]}
        if base is not None:
            # where 'define: FILE' in a query is read from
            req["base"] = str(base)
        if hints:
            req["hints"] = hints
        if fmt := self.reading_format():
            req["format"] = fmt
        return self._send(req)

    def reading_settings(self) -> dict | None:
        """How Treebank Studio reads the files when no manifest is given, as
        `tbs check` would: {"settings", "how", "kind", "source", "describe",
        "toml"}. None with a manifest, without a file to ask about, or from a
        Treebank Studio too old to say (it then reads punctuation as words)."""
        if self.asked:
            return self.reading
        targets = [Path(t).resolve() for t in (self.settings_folder, self.settings_file) if t is not None]
        if self.manifest or not targets or self.command is None:
            return None
        self.reading = None
        # the folder first; a Treebank Studio that answers only for files is
        # asked about the file
        for target in targets:
            try:
                res = self._send({"settings_for": str(target)})
            except TbsError:
                continue
            if isinstance(res.get("settings"), dict):
                res = {"folder": str(target if target.is_dir() else target.parent), **res}
                self.reading = res
                break
        self.asked = True
        if self.reading is None and self.word_format:
            self._stop()  # started without the manifest that word_format needs
        return self.reading

    def reading_format(self) -> dict | None:
        """The settings to send with a request ("format"), or None."""
        reading = self.reading_settings()
        if not reading:
            return None
        return {**reading["settings"], **self.overrides}

    def _stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        self.proc = None

    def _send(self, req: dict) -> dict:
        with self.lock:
            for attempt in (1, 2):
                if self.proc is None or self.proc.poll() is not None:
                    try:
                        self._start()
                    except OSError as e:
                        raise TbsError(f"cannot start Treebank Studio: {e}") from None
                try:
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
        if self.tmp:
            self.tmp.cleanup()
            self.tmp = None


class Checker:
    def __init__(self, folder: Path | None, command: list[str] | None, manifest: str | None = None,
                 worker: TbsWorker | None = None):
        self.folder = folder
        self.command = command
        self.worker = worker or TbsWorker(command, manifest)
        self.broken: str | None = None
        # notes about the checks' queries themselves, asked for when the
        # checks are read or change: (the checks, {name: [note, ...]})
        self.form: tuple[list, dict] = ([], {})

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
        return checks_problem(self.folder) or manifest_problem(self.worker.manifest) or self.broken

    def run(self, psd_text: str) -> dict:
        unreadable: dict[str, str] = {}
        checks = load_checks(self.folder, unreadable)
        info = [{"name": c["name"], "description": c["description"]} for c in checks]
        try:
            res = self.worker.request(psd_text, [(c["name"], c["query"]) for c in checks], base=self.folder)
        except TbsError as e:
            self.broken = str(e)
            return {"disabled": self.broken}
        self.broken = None
        res["checks"] = info
        res["errors"] = {**(res.get("errors") or {}), **unreadable}
        res["notes"] = self.form_notes([(c["name"], c["query"]) for c in checks])
        return res

    def summary(self) -> str:
        """For the start-up line: how many checks, and which cannot be run
        (the page says why), e.g. " (12 checks; 1 has an error: ld-wh)"."""
        unreadable: dict[str, str] = {}
        checks = load_checks(self.folder, unreadable)
        queries = [(c["name"], c["query"]) for c in checks]
        errors = dict(unreadable)
        notes: dict[str, list[str]] = {}
        try:
            res = self.worker.request("", queries, base=self.folder, hints="form")
            errors.update(res.get("errors") or {})
            notes = {k: [str(n) for n in v] for k, v in (res.get("notes") or {}).items() if v}
        except TbsError:
            pass
        self.form = (queries, notes)
        n = len(checks) + len(unreadable)
        out = f" ({n} check{'s' if n != 1 else ''}"
        if errors:
            names = sorted(errors)
            shown = ", ".join(names[:5]) + (", ..." if len(names) > 5 else "")
            out += (f"; {len(names)} {'has an error' if len(names) == 1 else 'have errors'}: {shown}; "
                    f"the page says why")
        return out + ")"

    def form_notes(self, queries: list[tuple[str, str]]) -> dict[str, list[str]]:
        """What Treebank Studio says about the checks' queries alone, true
        whatever the trees (a pattern written with CorpusSearch's *, say):
        {name: [note, ...]}, asked for again only when the checks change.
        A Treebank Studio that cannot judge queries alone gives none."""
        if queries == self.form[0]:
            return self.form[1]
        notes: dict[str, list[str]] = {}
        try:
            res = self.worker.request("", queries, base=self.folder, hints="form")
            notes = {k: [str(n) for n in v] for k, v in (res.get("notes") or {}).items() if v}
        except TbsError:
            pass
        self.form = (queries, notes)
        return notes

    def close(self) -> None:
        self.worker.close()
