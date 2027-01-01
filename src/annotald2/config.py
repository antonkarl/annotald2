"""Where Annotald finds a project's settings, checks and Treebank Studio.

From strongest to weakest:

1. the command line (-s, --checks, --tbs, --manifest);
2. a project file ``annotald.toml`` in the .psd file's folder or a folder
   above it (paths in it are relative to it);
3. the user's ``~/.config/annotald2/config.toml``: a ``[[project]]`` whose
   ``folder`` contains the .psd file (the deepest one wins), then the
   top-level keys, which apply everywhere;
4. what Annotald looks for by itself (settings.js and checks/ next to the
   file, tbs on the PATH).

Keys, everywhere: ``settings``, ``checks``, ``tbs``, ``manifest``.
``settings`` may be a list: the files are read in order, and later ones
override earlier ones (a project's settings, then your own changes).
``lemmas = true`` shows the Lemmas checkbox (for corpora with lemmas,
written word-lemma); without it the checkbox is not shown.
``lemma_separator = "="``: words are written word=lemma ("" for no lemmas);
without it, the manifest says, or the words of the file show it.
``split_word_marker = "$"``: a word you split becomes mál$ $inu ("@": zu@ @m);
without it, as in the file's other split words.
``format_checks = ["indexes", "punctuation"]``: what is marked red in the trees
as you edit (the default; ``false`` for nothing). ``tips = ["icepahc-v2024.03"]``: the
Treebank Studio corpora that corpus tips come from (tips.py; by default
the corpus the file belongs to; ``tips = []`` turns them off). Example
user config::

    [[project]]
    folder = "~/corpora/mycorpus"
    settings = "settings.js"
    checks = "checks"
    manifest = "treebankstudio.toml"

In a ``[[project]]``, relative paths are relative to its ``folder``; at the
top level, to the config file's folder.
"""

from __future__ import annotations

import difflib
import os
import tomllib
from pathlib import Path

from .errors import InputError, read_input

KEYS = ("settings", "checks", "tbs", "manifest", "lemmas", "lemma_separator", "split_word_marker", "format_checks", "tips")

FORMAT_CHECKS = ("indexes", "punctuation")  # the live format checks
DEFAULT_FORMAT_CHECKS = FORMAT_CHECKS  # those that are on unless format_checks says otherwise


def user_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "annotald2" / "config.toml"


def _resolve(value: str, base: Path, key: str) -> str:
    p = Path(value).expanduser()
    if key == "tbs" and not p.is_absolute() and not (base / p).exists():
        return value  # a command, e.g. "tbs"
    return str(p if p.is_absolute() else (base / p).resolve())


def _pick(table: dict, base: Path, source: str, out: dict, origin: dict) -> None:
    for k in KEYS:
        if k in table and k not in out:
            v = table[k]
            if k == "lemmas":
                out[k] = bool(v)  # the Lemmas checkbox
            elif k in ("lemma_separator", "split_word_marker"):
                out[k] = str(v)
            elif k == "format_checks":
                out[k] = v  # names, or true or false (cli.format_checks_option)
            elif k == "tips":
                # Treebank Studio corpus ids, not paths
                out[k] = [str(x) for x in v] if isinstance(v, list) else [str(v)]
            elif k == "settings" and isinstance(v, list):
                # several settings files: later ones override earlier ones
                out[k] = [_resolve(str(x), base, k) for x in v]
            else:
                out[k] = _resolve(str(v), base, k)
            origin[k] = source


def find_project_file(psd: Path) -> Path | None:
    for d in [psd.parent, *psd.parent.parents]:
        cand = d / "annotald.toml"
        if cand.is_file():
            return cand
    return None


def _read(path: Path) -> dict:
    try:
        return tomllib.loads(read_input(path, "the config file"))
    except tomllib.TOMLDecodeError as e:
        raise InputError(f"the config file {path} has an error: {e}") from None


def _check_keys(table: dict, known: tuple, source: str, warn) -> None:
    for k in table:
        if k not in known:
            near = difflib.get_close_matches(k, known, 1)
            warn(f"unknown key '{k}' in {source}" + (f"; did you mean '{near[0]}'?" if near else ""))


def load(psd: Path, user_config: Path | None = None, warn=lambda text: None) -> tuple[dict, dict]:
    """The settings for editing ``psd`` from the config files: (values,
    where each came from). ``warn`` is called with each thing in them that
    has no effect; InputError if one cannot be read."""
    out: dict = {}
    origin: dict = {}
    proj = find_project_file(psd)
    if proj:
        table = _read(proj)
        _check_keys(table, KEYS, str(proj), warn)
        _pick(table, proj.parent, str(proj), out, origin)
    ucfg = user_config or user_config_path()
    if ucfg.is_file():
        data = _read(ucfg)
        _check_keys(data, (*KEYS, "project"), str(ucfg), warn)
        projects = data.get("project", [])
        if isinstance(projects, dict):  # [project] for [[project]]
            projects = [projects]
        if not isinstance(projects, list) or not all(isinstance(p, dict) for p in projects):
            raise InputError(f"the config file {ucfg} has an error: 'project' must be a [[project]] section")
        best = None
        for p in projects:
            _check_keys(p, (*KEYS, "folder"), f"a [[project]] in {ucfg}", warn)
            if not p.get("folder"):
                warn(f"a [[project]] without a folder in {ucfg}; it is not used")
                continue
            folder = Path(str(p["folder"])).expanduser().resolve()
            if folder in [psd.parent, *psd.parent.parents]:
                if best is None or len(folder.parts) > len(best[0].parts):
                    best = (folder, p)
        if best:
            _pick(best[1], best[0], f"{ucfg} (project {best[0]})", out, origin)
        _pick({k: v for k, v in data.items() if k in KEYS}, ucfg.parent, str(ucfg), out, origin)
    return out, origin
