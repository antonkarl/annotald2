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
written word-lemma); without it the checkbox is not shown. ``tips = ["icepahc-v2024.03"]``: the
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

import os
import tomllib
from pathlib import Path

KEYS = ("settings", "checks", "tbs", "manifest", "lemmas", "tips")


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


def load(psd: Path, user_config: Path | None = None) -> tuple[dict, dict]:
    """The settings for editing ``psd`` from the config files: (values,
    where each came from)."""
    out: dict = {}
    origin: dict = {}
    proj = find_project_file(psd)
    if proj:
        with open(proj, "rb") as f:
            _pick(tomllib.load(f), proj.parent, str(proj), out, origin)
    ucfg = user_config or user_config_path()
    if ucfg.is_file():
        with open(ucfg, "rb") as f:
            data = tomllib.load(f)
        best = None
        for p in data.get("project", []):
            folder = Path(str(p.get("folder", ""))).expanduser().resolve()
            if folder in [psd.parent, *psd.parent.parents]:
                if best is None or len(folder.parts) > len(best[0].parts):
                    best = (folder, p)
        if best:
            _pick(best[1], best[0], f"{ucfg} (project {best[0]})", out, origin)
        _pick({k: v for k, v in data.items() if k in KEYS}, ucfg.parent, str(ucfg), out, origin)
    return out, origin
