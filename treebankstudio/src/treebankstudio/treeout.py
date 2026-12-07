"""Results as trees, for `tbs query -f anchors` (the default) and `-f trees`.

The output is a .psd file: everything but the trees is in /* */ comments
(and the sentence in CorpusSearch's /~* *~/), so Annotald opens it and
Treebank Studio can index it. There is one entry per result, in the order
of the rows of `-f tsv`, so the two outputs line up: entry n is row n.

    /* header: version, format, time, corpus, index, query file, results */
    /* QUERY: the query as written */
    /~* the tree's text *~/
    /* result n; file, tree; anchor and its path; the other columns */
    ( (the anchor's subtree, or the whole tree)
      (ID ...))
    ...
    /* FOOTER: results, trees with results and trees, per file */
"""
from __future__ import annotations

import datetime
from pathlib import Path

from . import __version__, psd
from .pacql import FIXED_COLUMNS

FORMATS = ("anchors", "trees")
CHUNK = 2_000       # results at a time: their trees are parsed, so smaller than ResultSet.CHUNK


def _preterminal(node) -> bool:
    return isinstance(node, list) and len(node) == 2 and isinstance(node[1], str)


def _one_line(kids) -> bool:
    return all(isinstance(k, str) or (_preterminal(k) and not k[1].startswith("*")) for k in kids)


def penn(node, col: int = 0) -> str:
    """A tree laid out as in the corpus files: a node whose children are all
    preterminals, none of them an empty category ('*T*-1', '*con*'), on one
    line; otherwise each child on a line of its own, lined up under the
    first. ``col``: the column the node starts at. Spaces, not the tabs of
    the files, so that it looks the same anywhere. The same layout as the
    files for 99.7% (FarPaHC, the Yiddish corpus, a sample of PPCEME) to
    99.99% (IcePaHC) of trees; the rest were laid out by hand or by
    another tool."""
    if isinstance(node, str):
        return node
    label, kids = node[0], node[1:]
    if _one_line(kids):
        return psd.to_string(node)
    inner = col + len(label) + 2
    parts = [penn(k, inner) for k in kids]
    return f"({label} " + ("\n" + " " * inner).join(parts) + ")"


def entry_tree(node, tree_ref: str | None) -> str:
    """A tree (or subtree) wrapped as in a .psd file, with the tree's ID."""
    body = "( " + penn(node, 2)
    if tree_ref:
        body += f"\n  (ID {tree_ref})"
    return body + ")"


def _comment(text: str) -> str:
    # '*/' would end the comment early
    return text.replace("*/", "* /")


def header(rs, fmt: str, query_text: str, query_file: str | None, legacy: bool) -> str:
    info = rs.corpus.info
    name = info.get("name") or info.get("corpus_id") or "?"
    version = info.get("version")
    corpus = f"{name}{' ' + version if version and version not in name else ''} ({info.get('corpus_id')})"
    built = (info.get("built") or "?").replace("T", " ")
    now = datetime.datetime.now().astimezone()
    offset = now.strftime("%z")
    lines = [
        f"Treebank Studio {__version__}, tbs query -f {fmt}" + (" --legacy (the 2015 dialect)" if legacy else ""),
        f"run:     {now:%Y-%m-%d %H:%M:%S} {offset[:3]}:{offset[3:]}",
        f"corpus:  {corpus}",
        f"index:   built {built}, {info.get('files', '?'):,} files, {info.get('trees', '?'):,} trees",
        f"query:   {query_file or '(standard input)'}",
    ]
    for f in rs.query.define_files:
        lines.append(f"define:  {f}")
    lines.append(f"results: {len(rs):,} (one entry per result, in the same order as the rows of -f tsv)")
    out = "/*\n" + _comment("\n".join(lines)) + "\n*/\n\n"
    out += "/*\nQUERY:\n" + _comment(query_text.strip("\n")) + "\n*/\n"
    return out


def _columns(names: list[str], values: list[str], width: int = 78) -> list[str]:
    """'name: value' pairs, three spaces apart, wrapped at ``width``."""
    lines, line = [], ""
    for n, v in zip(names, values):
        item = f"{n}: {v}"
        if line and len(line) + 3 + len(item) > width:
            lines.append(line)
            line = item
        else:
            line = f"{line}   {item}" if line else item
    if line:
        lines.append(line)
    return lines


def entries(rs, fmt: str):
    """The entries, piece by piece (a chunk of results at a time), and at
    the end the footer."""
    head = rs.header()
    keep = [i for i, h in enumerate(head) if h not in FIXED_COLUMNS]
    text_at = len(head) - len(FIXED_COLUMNS) + list(FIXED_COLUMNS).index("text")
    per_file: dict[str, list] = {}           # file -> [results, set of trees]
    n = 0
    for chunk_start in range(0, len(rs), CHUNK):
        chunk = rs.results[chunk_start:chunk_start + CHUNK]
        rows = rs.rows(chunk)
        places = rs.places(chunk_start, len(chunk), label=True, penn=False)
        trees = _trees(rs, chunk)
        pieces = []
        for row, place, r in zip(rows, places, chunk):
            n += 1
            file, position, ref, path, label = place
            seen = per_file.setdefault(file, [0, set()])
            seen[0] += 1
            seen[1].add(position)
            root = trees[r.tree_id]
            node = root
            for k in path:
                node = node[1 + k]
            where = ".".join(map(str, path)) if path else "the top node"
            lines = [f"result {n:,}",
                     f"file:   {file}, tree {position}",
                     f"anchor: {label} at {where}"]
            lines += _columns([head[i] for i in keep], [row[i] for i in keep])
            pieces.append(f"\n/~* {_comment(row[text_at])} *~/\n/*\n" + _comment("\n".join(lines)) + "\n*/\n\n"
                          + entry_tree(node if fmt == "anchors" else root, ref) + "\n")
        yield "".join(pieces)
    yield footer(rs, per_file)


def _trees(rs, chunk) -> dict:
    """The parsed trees (as indexed: no ID node) of a chunk of results."""
    ids = sorted({r.tree_id for r in chunk})
    cur = rs.corpus.con.cursor()
    try:
        out = {}
        for i in range(0, len(ids), 5000):
            part = ids[i:i + 5000]
            q = f"SELECT tree_id, penn FROM trees WHERE tree_id IN ({','.join('?' * len(part))})"
            for tid, text in cur.execute(q, part).fetchall():
                out[tid] = next(psd.parse_trees(text))
        return out
    finally:
        cur.close()


def footer(rs, per_file: dict) -> str:
    """Per file of the corpus (those without results too): results, trees
    with results, trees; then the totals."""
    corpus = rs.corpus
    totals = dict(corpus.con.execute("SELECT text_no, count(*) FROM trees GROUP BY text_no").fetchall())
    rows = []
    for text_no in sorted(corpus.texts):
        file = corpus.texts[text_no]["file"]
        got = per_file.get(file, [0, set()])
        rows.append([file, got[0], len(got[1]), totals.get(text_no, 0)])
    rows.append(["total", sum(r[1] for r in rows), sum(r[2] for r in rows), sum(r[3] for r in rows)])
    names = ["results", "trees", "total"]
    width = max(len("file"), *(len(r[0]) for r in rows))
    nums = [max(len(h), *(len(f"{r[i + 1]:,}") for r in rows)) for i, h in enumerate(names)]
    def line(cells):
        return (cells[0].ljust(width) + "".join("   " + str(c).rjust(w) for c, w in zip(cells[1:], nums))).rstrip()
    out = ["FOOTER",
           "results: results in the file (the entries above)",
           "trees:   trees in the file with at least one result",
           "total:   trees in the file",
           "",
           line(["file"] + names)]
    out += [line([r[0]] + [f"{v:,}" for v in r[1:]]) for r in rows]
    return "\n/*\n" + _comment("\n".join(out)) + "\n*/\n"


def write(rs, out, fmt: str, query_text: str, query_file: str | None = None, legacy: bool = False):
    out.write(header(rs, fmt, query_text, query_file, legacy))
    for piece in entries(rs, fmt):
        out.write(piece)


def resolve_corpus(name: str) -> Path:
    """-c: an index file, or the id of a corpus: one of the user's
    (tbs corpus add), else an index in ./index. Raises LookupError with the
    ids there are."""
    p = Path(name).expanduser()
    if p.suffix == ".duckdb":
        if not p.exists():
            raise LookupError(f"no such index file: {p}")
        return p
    from . import indexfiles, local
    mine = {}
    try:
        mine = indexfiles.current(local.index_dir())
    except Exception:
        pass
    if name in mine:
        return mine[name]
    here = Path("index") / f"{name}.duckdb"
    if here.exists():
        return here
    # ids come first: a folder beside the user may have the corpus's name
    if p.is_file():
        return p
    if p.is_dir():
        raise LookupError(f"{p} is a folder, not an index or a corpus id; to search its .psd files, add it "
                          f"first: treebankstudio corpus add {name}")
    ids = sorted(set(mine) | {q.stem for q in Path("index").glob("*.duckdb")})
    raise LookupError(f"no index file or corpus id '{name}'"
                      + (f"; corpus ids: {', '.join(ids)}" if ids else "; no corpora added yet (tbs corpus add)"))
