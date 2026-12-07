"""Checks: PaCQL queries run on a handful of trees, for annotation tools.

A check is a named PaCQL query that finds something the annotation
guidelines rule out (a clause with two subjects, a CP without C, ...).
Annotald sends the trees being edited, unsaved, after every edit; this
module indexes them in a temporary index (a file of a few hundred trees
takes 0.1-0.4 s) and runs every check on it (about 10 ms each), so a check
means exactly what the same query means in a search.

A hit is reported as the tree's position among the trees given (0-based)
and the path to the anchor node (the query's node 1) in that tree as
written, wrapper included: child indices from the outermost bracket, as in
``( (IP-MAT (NP-SBJ ...)) (ID ...))`` where [0, 0] is the NP-SBJ. ID nodes
count as children, as they are in the text.

Used by ``tbs check`` (files, from the command line) and ``tbs
check-server`` (JSON lines on stdin/stdout, for Annotald).
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

from . import cleanup
from .engine import Corpus
from .errors import read_text
from .indexer import build_index
from .manifest import Manifest
from .pacql import local_definitions
from .psd import parse_trees


def load_checks(folder: str | Path) -> list[tuple[str, str, str]]:
    """The checks in a folder: one ``.pacql`` file each, name = file name
    without the extension, description = its first ``# `` comment line
    (else the name). Sorted by file name."""
    out = []
    for p in sorted(Path(folder).glob("*.pacql")):
        text = read_text(p)
        desc = next((line[1:].strip() for line in text.splitlines() if line.startswith("#")), p.stem)
        out.append((p.stem, desc, text))
    return out


def _format_manifest(base: Manifest | None, folder: Path) -> Manifest:
    """A manifest for the temporary index: the project's format settings
    (punctuation, code and ignored labels, lemmas, split words) if given."""
    m = Manifest(path=folder / "check.toml", id="check", name="check", version="",
                 license="", files_glob=str(folder / "trees.psd"))
    if base is not None:
        m = replace(base, path=folder / "check.toml", id="check", name="check",
                    files_glob=str(folder / "trees.psd"), files_exclude=[], trees_only=False,
                    # every tree, so that positions match what was sent
                    skip_root_labels=[], filename_pattern=None, text_key=None,
                    raw={k: v for k, v in base.raw.items() if k != "metadata"})
    return m


def _raw_path(raw: list, pos: str, id_label: str) -> list[int]:
    """Map an index position (psd.normalize: ID taken out, a wrapper with
    one child unwrapped) to child indices in the tree as written."""
    steps = [int(x) for x in pos.split(".")] if pos else []
    if raw[0] != "":
        return steps
    kept = [i for i, c in enumerate(raw[1:]) if not (isinstance(c, list) and c[0] == id_label)]
    if len(kept) == 1 and isinstance(raw[1 + kept[0]], list):
        return [kept[0]] + steps          # unwrapped: the index's root is this child
    if not steps:
        return []
    return [kept[steps[0]]] + steps[1:]


def check_text(psd_text: str, checks: list[tuple], manifest: Manifest | None = None,
               timeout: float = 10.0, base: str | Path | None = None) -> dict:
    """Run ``checks`` ((name, query) pairs, or (name, query, folder)) on the
    trees in ``psd_text``. 'define: FILE' in a query is read relative to the
    check's folder, else ``base``, else the current folder.

    Returns {"hits": [{"check", "tree", "path"}], "errors": {name: message},
    "trees": n, "seconds": s}."""
    t0 = time.perf_counter()
    raws = list(parse_trees(psd_text))
    out: dict = {"hits": [], "errors": {}, "trees": len(raws)}
    if not raws or not checks:
        out["seconds"] = round(time.perf_counter() - t0, 3)
        return out
    with cleanup.scratch_dir() as tmp:
        folder = Path(tmp)
        (folder / "trees.psd").write_text(psd_text, encoding="utf-8")
        m = _format_manifest(manifest, folder)
        build_index(m, folder / "check.duckdb", progress=False)
        with Corpus(folder / "check.duckdb", threads=2) as corpus:
            # a pattern that matches no label among these few trees is no
            # error here: the check just finds nothing
            corpus.HINTS = False
            found: list[tuple[str, int, int]] = []
            for name, query, *where in checks:
                folder = where[0] if where and where[0] else (base or Path.cwd())
                try:
                    rs = corpus.run(query, timeout=timeout, define_files=local_definitions(folder))
                except Exception as e:                  # a bad query: report, go on
                    out["errors"][name] = str(e)
                    continue
                r = rs.results
                found.extend((name, r.t[i], r.a[i]) for i in range(len(r)))
            if found:
                pairs = sorted({(t, a) for _, t, a in found})
                rows = corpus.con.execute(
                    "SELECT tree_id, pre, pos FROM nodes WHERE (tree_id, pre) IN "
                    "(SELECT * FROM (VALUES " + ",".join(f"({t},{a})" for t, a in pairs) + "))"
                ).fetchall()
                pos = {(t, a): p for t, a, p in rows}
                for name, t, a in found:
                    out["hits"].append({"check": name, "tree": t - 1,
                                        "path": _raw_path(raws[t - 1], pos[(t, a)], m.id_label)})
    out["seconds"] = round(time.perf_counter() - t0, 3)
    return out


def serve_stdio(manifest: Manifest | None = None) -> None:
    """Answer requests, one JSON object per line on stdin:
    {"psd": "...", "checks": [[name, query], ...]} -> check_text's result
    (plus "error" if the request failed), one JSON object per line. A check
    may be [name, query, folder], and the request may have "base": the
    folder that 'define: FILE' is read from."""
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            res = check_text(req["psd"], [tuple(c) for c in req["checks"]], manifest, base=req.get("base"))
        except Exception as e:
            res = {"error": f"{type(e).__name__}: {e}"}
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
        sys.stdout.flush()
