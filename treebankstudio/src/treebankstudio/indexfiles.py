"""Index files of a corpus and their generations.

A rebuilt index cannot simply be put in place of the old file while a
process has the old one open: DuckDB keeps serving the database it has open
for a path, to every new connection to that path in the same process, even
after the file was replaced (checked: a second connection, and one through
'./', both saw the old corpus). And Windows does not let an open file be
replaced at all. So on a local server every rebuild writes a new file, a
new *generation*, and the newest one is the corpus's index:

    indexes/intsayt.duckdb        generation 0 (the first build, as before)
    indexes/intsayt~1.duckdb      the next one, and so on

Older generations are deleted once a newer one is in place (on Windows,
when nothing has them open any more). Files being written end in
'.tmp.duckdb' and are never read.
"""
from __future__ import annotations

import re
from pathlib import Path

NAME = re.compile(r"^(?P<id>.+?)(?:~(?P<n>\d+))?\.duckdb$")


def parse(name: str) -> tuple[str, int] | None:
    """(corpus id, generation) of an index file name, or None."""
    if name.endswith(".tmp.duckdb"):
        return None
    m = NAME.match(name)
    if not m:
        return None
    return m.group("id"), int(m.group("n") or 0)


def generations(index_dir: str | Path, corpus_id: str | None = None) -> dict[str, list[Path]]:
    """Every index file per corpus id (as named), oldest first."""
    out: dict[str, list[tuple[int, Path]]] = {}
    d = Path(index_dir)
    if not d.is_dir():
        return {}
    for p in d.glob("*.duckdb"):
        g = parse(p.name)
        if g and (corpus_id is None or g[0] == corpus_id):
            out.setdefault(g[0], []).append((g[1], p))
    return {cid: [p for _, p in sorted(v)] for cid, v in out.items()}


def current(index_dir: str | Path) -> dict[str, Path]:
    """The newest index file of each corpus."""
    return {cid: ps[-1] for cid, ps in generations(index_dir).items()}


def current_of(index_dir: str | Path, corpus_id: str) -> Path | None:
    return current(index_dir).get(corpus_id)


def next_path(index_dir: str | Path, corpus_id: str) -> Path:
    """Where the next build of a corpus goes."""
    ps = generations(index_dir, corpus_id).get(corpus_id)
    if not ps:
        return Path(index_dir) / f"{corpus_id}.duckdb"
    n = parse(ps[-1].name)[1] + 1
    return Path(index_dir) / f"{corpus_id}~{n}.duckdb"


def prune(index_dir: str | Path, corpus_id: str) -> list[Path]:
    """Delete the older generations of a corpus (those that can be deleted:
    on Windows, one a server still has open stays until a later prune).
    Returns what was deleted."""
    ps = generations(index_dir, corpus_id).get(corpus_id, [])
    gone = []
    for p in ps[:-1]:
        try:
            p.unlink()
            Path(str(p) + ".wal").unlink(missing_ok=True)
            gone.append(p)
        except OSError:
            pass
    return gone


def all_files(index_dir: str | Path, corpus_id: str) -> list[Path]:
    """Every file of a corpus's indexes (to delete it): generations, their
    write-ahead logs, half-built ones, DuckDB's spill folders beside them."""
    own = re.compile(re.escape(corpus_id) + r"(~\d+)?(\.tmp)?\.duckdb(\.wal|\.tmp)?$")
    return sorted(p for p in Path(index_dir).glob(f"{corpus_id}*") if own.fullmatch(p.name))
