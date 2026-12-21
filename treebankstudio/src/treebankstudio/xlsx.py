"""Results as an Excel file (.xlsx): the table of the TSV export, and the
tree of each result drawn as on the web page, with its indents and colors, so
that whoever codes the results by hand sees the analysis beside them.

    save(rs, path)                                    all of it (tbs query -f xlsx -o FILE)
    rows_piece(rs, first), then Book.add and .finish  piece by piece (the web server)

Excel sets the form of the trees:

- A row is at most 409 points high, about 33 lines of a small font, and what is
  below that is not shown; many trees are longer. So a tree goes on in the
  next column: "tree", "tree (part 2)", ... It stays one row per result.
- A cell's text can have several colors but not several backgrounds: matched
  nodes are bold and colored, the anchor is underlined as well.

The file is written as text here rather than with a library: it needs one sheet,
five styles, and rows that are never all in memory.
"""
from __future__ import annotations

import re
import tempfile
import zipfile
import zlib
from pathlib import Path
from xml.sax.saxutils import escape

from .display import subtree, tree_json

MAX_RESULTS = 50_000        # Excel takes 13 s to open this many, and is slow to work with beyond
CHUNK = 2_000               # results at a time: their trees are parsed
LINES = 33                  # lines of a tree in one column
WIDTH = 78                  # characters of a tree's line that fit in the column
TREE_COLUMN, TEXT_COLUMN = 75, 50       # widths, in characters of the normal font
MAX_WIDTH = 30              # of the other columns, else as wide as their text
MAX_CELL = 32_767           # characters
MAX_HEIGHT = 409            # points

EMPTY = re.compile(r"[*0{<]")           # an empty category or a comment, not a word (as in app.js)
NUMBER = re.compile(r"0|-?[1-9]\d{0,14}")       # 15 digits: more are rounded
ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
ESCAPE = re.compile(r"_(?=x[0-9A-Fa-f]{4}_)")   # Excel reads _x0041_ as A

# the light colors of style.css
STYLES = {
    "plain": '<color rgb="FF52514E"/>',
    "label": '<color rgb="FF0B0B0B"/>',
    "muted": '<color rgb="FF6F6E69"/>',
    "match": '<b/><color rgb="FFB4460F"/>',
    "anchor": '<b/><u/><color rgb="FFB4460F"/>',
}
RUN = {k: f'<r><rPr>{v}<sz val="9"/><rFont val="Consolas"/></rPr><t xml:space="preserve">' for k, v in STYLES.items()}

# cell formats (cellXfs in STYLESHEET)
TOP, HEAD, TEXT, TREE = 1, 2, 3, 4


def clean(s: str) -> str:
    return escape(ESCAPE.sub("_x005F_", ILLEGAL.sub("", s[:MAX_CELL])))


def tree_runs(node: dict, matched: set, anchor: int, lemmas: bool = True) -> list[tuple[str, str]]:
    """A tree (display.tree_json) as [(style, text)], line breaks included:
    the layout of renderTree in app.js."""
    out: list[tuple[str, str]] = []

    def leaves(n):
        return bool(n["c"]) and all("w" in c for c in n["c"])

    def draw(n, depth):
        out.append(("plain", "("))
        out.append(("anchor" if n["p"] == anchor else "match" if n["p"] in matched else "label", n["l"] or ""))
        for c in n["c"]:
            if "w" in c:
                out.append(("plain", " "))
                out.append(("muted" if EMPTY.match(c["w"]) else "plain", c["w"]))
                if lemmas and c["m"]:
                    out.append(("muted", "-" + c["m"]))
                continue
            out.append(("plain", " " if leaves(c) and leaves(n) else "\n" + "  " * (depth + 1)))
            draw(c, depth + 1)
        out.append(("plain", ")"))
    draw(node, 0)
    return out


def tree_columns(runs) -> list[tuple[int, list[list[str]]]]:
    """The runs cut into columns of at most LINES lines: [(lines, runs)].
    A line wider than the column is counted as the lines Excel makes of it."""
    lines: list[list] = [[]]
    for style, text in runs:
        for i, part in enumerate(text.split("\n")):
            if i:
                lines.append([])
            if part:
                lines[-1].append((style, part))
    columns: list = []
    for line in lines:
        width = sum(len(t) for _s, t in line)
        height = 1 if width <= WIDTH else -(-width // (WIDTH - 10))
        if not columns or columns[-1][0] + height > LINES:
            columns.append([0, []])
        elif line:
            line = [(line[0][0], "\n" + line[0][1])] + line[1:]
        columns[-1][0] += height
        for style, text in line:
            have = columns[-1][1]
            if have and have[-1][0] == style:
                have[-1][1] += text
            else:
                have.append([style, text])
    return [(n, r) for n, r in columns]


def letters(n: int) -> str:
    """The name of column ``n`` (1: A, 27: AA)."""
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def _cell(ref: str, value: str, style: int) -> str:
    if NUMBER.fullmatch(value):
        return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
    if not value:
        return f'<c r="{ref}" s="{style}"/>'
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{clean(value)}</t></is></c>'


def rows_piece(rs, first: int, anchor_only: bool = True, lemmas: bool = True) -> tuple[bytes, int, list[int]]:
    """The rows of all results of ``rs``, the first of which is number
    ``first`` (from 0) of the query's, compressed; how many columns their
    trees take; and the longest text in each column of the table. ``anchor_only``: the anchor of each result, not its whole tree."""
    page = rs.results[:]
    ids = sorted({r.tree_id for r in page})
    sep = rs.corpus.info.get("lemma_separator") or None
    cur = rs.corpus.con.cursor()
    try:
        trees = {tid: tree_json(penn, sep) for tid, penn in cur.execute(
            f"SELECT tree_id, penn FROM trees WHERE tree_id IN ({','.join(map(str, ids))})").fetchall()}
    finally:
        cur.close()
    matched = rs.matched_nodes(page)
    rows = rs.rows(page, export=True)
    out, widest = [], 0
    for k, (r, row) in enumerate(zip(page, rows)):
        tree = trees[r.tree_id]
        nodes = set(matched.get((r.tree_id, r.anchor_pre), {}).values())
        columns = tree_columns(tree_runs(subtree(tree, r.anchor_pre) if anchor_only else tree,
                                         nodes, r.anchor_pre, lemmas))
        widest = max(widest, len(columns))
        n, last = first + k + 2, len(row)
        height = max(12 * max(lines for lines, _ in columns) + 4, 15 * -(-len(row[-1]) // (TEXT_COLUMN - 2)) + 2)
        out.append(f'<row r="{n}" ht="{min(MAX_HEIGHT, height)}" customHeight="1">')
        # the sentence, the table's last column, runs over several lines
        out += [_cell(f"{letters(i)}{n}", v, TEXT if i == last else TOP) for i, v in enumerate(row, 1)]
        for i, (_lines, runs) in enumerate(columns, last + 1):
            out.append(f'<c r="{letters(i)}{n}" s="{TREE}" t="inlineStr"><is>')
            out += [f"{RUN[style]}{clean(text)}</t></r>" for style, text in runs]
            out.append("</is></c>")
        out.append("</row>")
    return zlib.compress("".join(out).encode("utf-8"), 1), widest, [max(map(len, column)) for column in zip(*rows)]


XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml"
MEDIA_TYPE = f"{_TYPE}.sheet"
STYLESHEET = (
    f'{XML}<styleSheet xmlns="{_MAIN}">'
    '<fonts count="3"><font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font>'
    '<font><sz val="9"/><name val="Consolas"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
    '</fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="5"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top"/></xf>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1">'
    '<alignment vertical="top" wrapText="1"/></xf>'
    # readingOrder 1: a tree is read from the left also when its words are not
    '<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1" applyAlignment="1">'
    '<alignment horizontal="left" vertical="top" wrapText="1" readingOrder="1"/></xf></cellXfs></styleSheet>')
PARTS = {
    "[Content_Types].xml":
        f'{XML}<Types xmlns="{_PACKAGE}/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{_TYPE}.sheet.main+xml"/>'
        f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{_TYPE}.worksheet+xml"/>'
        f'<Override PartName="/xl/styles.xml" ContentType="{_TYPE}.styles+xml"/></Types>',
    "_rels/.rels":
        f'{XML}<Relationships xmlns="{_PACKAGE}/relationships">'
        f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
    "xl/workbook.xml":
        f'{XML}<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
        '<sheet name="Results" sheetId="1" r:id="rId1"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels":
        f'{XML}<Relationships xmlns="{_PACKAGE}/relationships">'
        f'<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{_REL}/styles" Target="styles.xml"/></Relationships>',
    "xl/styles.xml": STYLESHEET,
}


class Book:
    """The pieces of a table (``rows_piece``), kept in a temporary file until
    the number of columns is known, which the first row needs."""

    def __init__(self, header: list[str]):
        self.header, self.sizes, self.trees = header, [], 1
        self.lengths = [len(name) + 3 for name in header]       # 3: the filter's arrow
        self.rows = tempfile.TemporaryFile()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.rows.close()

    def add(self, piece: tuple[bytes, int, list[int]]) -> None:
        data, trees, lengths = piece
        self.rows.write(data)
        self.sizes.append(len(data))
        self.trees = max(self.trees, trees)
        self.lengths = [max(pair) for pair in zip(self.lengths, lengths)] if lengths else self.lengths

    def finish(self, out, results: int) -> None:
        """Write the file to ``out`` (a path or a binary file)."""
        n = len(self.header)
        names = self.header + ["tree"] + [f"tree (part {i})" for i in range(2, self.trees + 1)]
        widths = [min(MAX_WIDTH, n + 2) for n in self.lengths[:-1]] + [TEXT_COLUMN]
        cols = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths, 1))
        cols += f'<col min="{n + 1}" max="{n + self.trees}" width="{TREE_COLUMN}" customWidth="1"/>'
        head = "".join(f'<c r="{letters(i)}1" s="{HEAD}" t="inlineStr"><is><t xml:space="preserve">{clean(name)}'
                       "</t></is></c>" for i, name in enumerate(names, 1))
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, text in PARTS.items():
                z.writestr(name, text)
            with z.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as f:
                f.write((f'{XML}<worksheet xmlns="{_MAIN}"><sheetViews><sheetView workbookViewId="0">'
                         '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView>'
                         f'</sheetViews><cols>{cols}</cols><sheetData><row r="1">{head}</row>').encode("utf-8"))
                self.rows.seek(0)
                for size in self.sizes:
                    f.write(zlib.decompress(self.rows.read(size)))
                f.write(f'</sheetData><autoFilter ref="A1:{letters(n)}{results + 1}"/></worksheet>'.encode())


def too_many(results: int) -> str | None:
    """Why a query's results do not go into an Excel file, if so."""
    if results <= MAX_RESULTS:
        return None
    return (f"This query has {results:,} results; an Excel file can have at most {MAX_RESULTS:,}, "
            "since Excel gets very slow with more. The TSV has all of them, without the trees.")


def save(rs, path: str | Path) -> None:
    with Book(rs.header(export=True)) as book:
        for i in range(0, len(rs.results), CHUNK):
            part = type(rs)(rs.corpus, rs.query, rs.plans, rs.results.select(range(i, min(i + CHUNK, len(rs.results)))),
                            rs.dialect, None)
            book.add(rows_piece(part, i))
        book.finish(path, len(rs.results))
