"""Text and tree metadata from the sources a manifest declares.

Text level (one value per file):
  - groups of the file name pattern            [metadata] filename_pattern
  - info pages: HTML tables (PPCHE) or         [metadata.info_pages]
    'Key: value' files (IcePaHC, FarPaHC)
  - rows of a CSV table, keyed by a template   [[metadata.tables]] level = "text"

Tree level (one value per tree; overrides the text's value):
  - a metadata node in the tree (PCEEC)        [metadata.tree_node]
  - CODE markers that stay in force until the  [[metadata.code_markers]]
    next one (HeliPaD fitt, line, page)
  - rows of a CSV table keyed by a tree        [[metadata.tables]] level = "tree"
    attribute (PCEEC letter)

Derived attributes ([[metadata.derived]]) are computed at whichever level
their source attribute lives.

Templates name attributes in braces with optional filters:
"{name|upper|nodash}-{period}". The attribute "_stem" is the file name
without its extension, "_file" the whole file name, "_path" the same
with its folder under the corpus folder (a
texts.tsv whose first column is the file name, as `tbs corpus add` writes).
"""
from __future__ import annotations

import csv
import glob
import html
import math
import re
from pathlib import Path

from .errors import BOM, os_message
from .files import file_order
from .manifest import ManifestError

MISSING = {"", "x", "xx", "xxx", "xxxx", "_", "n/a"}


# -- templates ----------------------------------------------------------------------

_FILTERS = {
    "upper": str.upper,
    "lower": str.lower,
    "nodash": lambda s: s.replace("-", ""),
    # drop a trailing year, part number or letter: charles-1670, cmancriw-1, hooker-a
    "base": lambda s: re.sub(r"-(\d{4}|\d|[a-z])$", "", s),
}


def fill(template: str, attrs: dict[str, str]) -> str:
    def one(m):
        name, *filters = m.group(1).split("|")
        value = attrs.get(name, "")
        for f in filters:
            if f not in _FILTERS:
                raise ManifestError(f"unknown template filter {f!r} in {template!r}")
            value = _FILTERS[f](value)
        return value
    return re.sub(r"\{([^{}]+)\}", one, template)


# -- derived attributes ------------------------------------------------------------------

YEAR = re.compile(r"(\d{4})")
YEARISH = re.compile(r"(?<!\d)(\d\d)([0-9x])([0-9x])(?![0-9x])")


# a file key in parentheses inside a date: "1530-1536 (stat-1530-e1), 1540-1545 (stat-1540-e1)"
FILE_KEY = re.compile(r"\(\s*[a-z0-9]+(?:-[a-z0-9]+)*-[a-z]\d+\s*\)")


def select_segment(raw: str, key: str) -> str:
    """The part of a date that belongs to one file, when an info page covers
    several: the text between the previous '(file-key)' and '(key)'."""
    m = re.search(r"\(\s*" + re.escape(key) + r"\s*\)", raw)
    if not m:
        return raw
    start = 0
    for k in FILE_KEY.finditer(raw, 0, m.start()):
        start = k.end()
    return raw[start:m.start()]


def derive(rule: dict, attrs: dict[str, str]) -> str:
    raw = attrs.get(rule["from"], "") or ""
    if rule.get("segment"):
        raw = select_segment(raw, fill(rule["segment"], attrs))
    kind = rule["rule"]
    if kind == "century":
        # first year-like token: 1400, c1400, 1699-1700, 180x, 19xx; 1xxx has none
        m = YEARISH.search(raw)
        return str(int(m.group(1)) + 1) if m else ""
    if kind == "year":
        m = YEAR.search(raw)
        return m.group(1) if m else ""
    if kind == "threshold":
        m = YEAR.search(raw)
        return ("1" if int(m.group(1)) >= rule["at"] else "0") if m else ""
    if kind == "regex":
        m = re.search(rule["pattern"], raw)
        if not m:
            return rule.get("default", "")
        return m.expand(rule.get("value", r"\1"))
    if kind == "map":
        return rule["values"].get(raw, rule.get("default", ""))
    raise ManifestError(f"unknown derived rule {kind!r}")


# -- info pages ------------------------------------------------------------------------

def _clean(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    return " ".join(html.unescape(s).split())


def read_info_page(path: Path) -> dict[str, str]:
    """Key/value pairs of one info page (lower-case keys)."""
    # a byte order mark can also be in the middle, where something was pasted
    text = path.read_text(encoding="utf-8", errors="replace").replace(BOM, "")
    pairs = re.findall(r"<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>", text, re.S | re.I)
    if pairs:
        return {_clean(k).lower(): _clean(v) for k, v in pairs}
    # 'Key:<tab>value' with indented continuation lines (IcePaHC/FarPaHC .info)
    out, key = {}, None
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z][\w ]*?):\s*(.*)$", line)
        if m and not line[:1].isspace():
            key = m.group(1).strip().lower()
            out[key] = m.group(2).strip()
        elif key and line.strip():
            out[key] = (out[key] + " " + line.strip()).strip()
    return out


class InfoPages:
    def __init__(self, spec: dict, base: Path):
        pattern = spec["files"]
        if not Path(pattern).is_absolute():
            pattern = f"{glob.escape(str(base))}/{pattern}"
        self.pages = {}
        for p in sorted(map(Path, glob.glob(pattern)), key=file_order):
            stem = p.name.split(".")[0] if spec.get("stem") == "first-dot" else p.stem
            self.pages[stem] = p
        key = spec.get("key", "{_stem}")
        self.keys = [key] if isinstance(key, str) else list(key)   # tried in order
        # fallback: the one page that starts with this prefix and whose period
        # code includes the text's period (eliz-e12 covers e1 and e2)
        self.prefix = spec.get("prefix")
        self.period = spec.get("period_attr")
        self.fields = spec["fields"]        # attr -> [page keys, first found wins]
        self.cache = {}

    def _find(self, attrs):
        for t in self.keys:
            k = fill(t, attrs)
            if k in self.pages:
                return k
        if self.prefix:
            pre = fill(self.prefix, attrs)
            cands = [k for k in self.pages if k.startswith(pre)]
            if self.period and len(cands) > 1:
                digit = re.sub(r"\D", "", attrs.get(self.period, ""))
                cands = [k for k in cands
                         if (m := re.search(r"-[a-z]+(\d+)$", k)) and digit and digit in m.group(1)]
            if len(cands) == 1:
                return cands[0]
        return None

    def lookup(self, attrs) -> dict[str, str] | None:
        key = self._find(attrs)
        if key is None:
            return None
        page = self.pages[key]
        if key not in self.cache:
            self.cache[key] = read_info_page(page)
        info = self.cache[key]
        out = {}
        for attr, keys in self.fields.items():
            for k in [keys] if isinstance(keys, str) else keys:
                if k.lower() in info:
                    out[attr] = info[k.lower()]
                    break
            else:
                out[attr] = ""
        return out


# -- tables ---------------------------------------------------------------------------

class Table:
    def __init__(self, spec: dict, base: Path):
        path = Path(spec["file"])
        if not path.is_absolute():
            path = base / path
        self.path = path
        self.level = spec.get("level", "text")
        self.key = spec["key"]                  # template over attributes
        missing = set(spec.get("missing", MISSING))
        delimiter = spec.get("delimiter", "\t" if path.suffix.lower() == ".tsv" else ",")
        try:
            encoding = spec.get("encoding", "utf-8")
            if encoding.lower() in ("utf-8", "utf8"):
                encoding = "utf-8-sig"             # skips a byte order mark if there is one
            f = open(path, encoding=encoding, errors="replace", newline="")
        except OSError as e:
            raise ManifestError(f"a table of texts cannot be read: {os_message(e)}") from None
        with f:
            reader = csv.DictReader(f, delimiter=delimiter)
            col = spec["key_column"]
            if col not in (reader.fieldnames or []):
                raise ManifestError(f"{path} has no column {col!r} in its first line")
            # attr -> column; without "fields", every column but the key, by
            # its own name
            self.fields = spec.get("fields") or {c: c for c in (reader.fieldnames or []) if c and c != col}
            # key -> the values in the order of `fields`, each different string
            # kept once: a table can have a row for each of 600,000 speeches
            self.rows: dict[str, tuple] = {}
            strings: dict[str, str] = {}
            for row in reader:
                values = ((row.get(c) or "").strip() for c in self.fields.values())
                self.rows[row[col]] = tuple(strings.setdefault(v, v) for v in
                                            ("" if v in missing else v for v in values))

    def lookup(self, attrs) -> dict[str, str] | None:
        row = self.rows.get(fill(self.key, attrs))
        return None if row is None else dict(zip(self.fields, row))


# -- tree level ---------------------------------------------------------------------------

class TreeNodeMeta:
    """Fields from a metadata node, e.g. PCEEC's
    (METADATA (AUTHOR NAME:SEX:REL:BIRTH:AGE) (RECIPIENT ...) (LETTER ...))."""

    def __init__(self, spec: dict):
        self.label = spec["label"]
        self.separator = spec.get("separator", ":")
        self.children = spec["children"]       # child label -> [attr names, "" to skip]

    def extract(self, raw_root) -> dict[str, str] | None:
        for c in raw_root[1:] if raw_root[0] == "" else []:
            if isinstance(c, list) and c[0] == self.label:
                out = {}
                for d in c[1:]:
                    if isinstance(d, list) and d[0] in self.children:
                        value = " ".join(x for x in d[1:] if isinstance(x, str))
                        parts = value.split(self.separator)
                        for name, v in zip(self.children[d[0]], parts):
                            if name:
                                out[name] = "" if v in MISSING else v
                return out
        return None


class CodeMarkers:
    """Values set by CODE markers, in force until the next marker of the same
    kind. A tree gets the values in force at its first word."""

    def __init__(self, specs: list[dict], code_labels):
        self.markers = [(s["name"], re.compile(s["pattern"])) for s in specs]
        self.code_labels = set(code_labels)
        self.state = {name: "" for name, _ in self.markers}

    def reset(self):
        self.state = {name: "" for name, _ in self.markers}

    def process(self, root) -> dict[str, str]:
        """Walk a tree in order; return the values in force at its first word."""
        at_start = None

        def walk(node):
            nonlocal at_start
            for child in node[1:]:
                if isinstance(child, list):
                    walk(child)
                elif node[0] in self.code_labels:
                    for name, rx in self.markers:
                        m = rx.match(child)
                        if m:
                            self.state[name] = m.group(1)
                elif at_start is None:
                    at_start = dict(self.state)
        walk(root)
        return at_start if at_start is not None else dict(self.state)


# -- everything for one manifest -----------------------------------------------------------

class MetadataSources:
    def __init__(self, manifest):
        meta = manifest.raw.get("metadata", {})
        fmt = manifest.raw.get("format", {})
        base = manifest.path.parent
        self.info = InfoPages(meta["info_pages"], base) if "info_pages" in meta else None
        self.tables = [Table(t, base) for t in meta.get("tables", [])]
        self.tree_node = TreeNodeMeta(meta["tree_node"]) if "tree_node" in meta else None
        self.code_markers = (CodeMarkers(meta["code_markers"], fmt.get("code_labels", ["CODE"]))
                             if meta.get("code_markers") else None)
        self.derived = meta.get("derived", [])
        # names of tree-level attributes
        tree_names = []
        if self.tree_node:
            for names in self.tree_node.children.values():
                tree_names += [n for n in names if n]
        if self.code_markers:
            tree_names += [n for n, _ in self.code_markers.markers]
        for t in self.tables:
            if t.level == "tree":
                tree_names += list(t.fields)
        for d in self.derived:
            if d["from"] in tree_names:
                tree_names.append(d["name"])
        self.tree_names = list(dict.fromkeys(tree_names))
        self.reset_missing()

    def reset_missing(self):
        self.missing = {"info": [], "table": [], "tree_table": 0, "tree_table_examples": [], "tree_node": []}

    @property
    def files(self) -> list[Path]:
        """The files the metadata comes from."""
        return [t.path for t in self.tables] + (list(self.info.pages.values()) if self.info else [])

    @property
    def has_tree_level(self):
        return bool(self.tree_names)

    def text_attrs(self, filename_attrs: dict[str, str], stem: str, label: str,
                   path: str | None = None) -> dict[str, str]:
        attrs = dict(filename_attrs)
        names = {"_stem": stem, "_file": label, "_path": path or label}
        ctx = {**attrs, **names}
        if self.info:
            got = self.info.lookup(ctx)
            if got is None:
                self.missing["info"].append(label)
                got = {k: "" for k in self.info.fields}
            attrs.update(got)
        for t in self.tables:
            if t.level == "text":
                got = t.lookup({**attrs, **names})
                if got is None:
                    self.missing["table"].append(label)
                    got = {k: "" for k in t.fields}
                attrs.update(got)
        for d in self.derived:
            if d["name"] not in self.tree_names:
                attrs[d["name"]] = derive(d, attrs)
        return attrs

    def tree_attrs(self, raw_root, norm_root, text_attrs, where: str) -> dict[str, str]:
        out = {}
        if self.tree_node:
            got = self.tree_node.extract(raw_root)
            if got is None:
                self.missing["tree_node"].append(where)
                got = {}
            for names in self.tree_node.children.values():
                for n in names:
                    if n:
                        out[n] = got.get(n, "")
        if self.code_markers:
            out.update(self.code_markers.process(norm_root))
        merged = {**text_attrs, **out}
        for t in self.tables:
            if t.level == "tree":
                got = t.lookup(merged)
                if got is None:
                    if fill(t.key, merged):           # a key, but no row
                        self.missing["tree_table"] += 1
                        if len(self.missing["tree_table_examples"]) < 5:
                            self.missing["tree_table_examples"].append(f"{where}: {fill(t.key, merged)}")
                    got = {k: "" for k in t.fields}
                out.update(got)
                merged.update(got)
        for d in self.derived:
            if d["name"] in self.tree_names:
                out[d["name"]] = derive(d, merged)
                merged[d["name"]] = out[d["name"]]
        return {k: out.get(k, "") for k in self.tree_names}


# Explanations of attributes shown in the documentation. A manifest can add
# or override them under [metadata.descriptions].
DEFAULT_DESCRIPTIONS = {
    "textid": "Identifier of the text",
    "name": "Name of the text, from its file name",
    "year": "Year of the text (an estimate for older texts); the century is computed from it",
    "century": "Century of the text, from its year (1150 → 12)",
    "genre": "Genre code from the file name",
    "subgenre": "Subgenre code from the file name",
    "period": "Period code from the file name",
    "folder": "Folder of the corpus that the file is in",
    "page": "Page at the start of the sentence, from codes in the trees (<P_12>)",
    "ms_page": "Manuscript page at the start of the sentence, from codes in the trees (<MS_5a>)",
    "fitt": "Fitt (section of the poem) that the sentence is in, from codes in the trees (<F_1>)",
    "line": "Line at which the sentence begins, from codes in the trees (<R_1>)",
    "part": "Part of the text, when it is split into several files",
    "author": "Author of the text",
    "birthdate": "Birth date of the author",
    "title": "Title of the text",
    "date": "Date of the text as given in its documentation (may be a range)",
    "genre_name": "Genre of the text, as named in its documentation",
    "manuscript": "Manuscript the text is taken from",
    "texttrees": "Number of trees (sentences) in the text",
    "totalwords": "Number of words in the text",
    "meantreewords": "Mean number of words per tree in the text",
    "mediantreewords": "Median number of words per tree in the text",
    "meanwordletters": "Mean number of letters per word in the text",
    "lexicaldiversity": "Number of different word forms divided by the number of words (type/token ratio)",
    "period_composition": "Helsinki period in which the text was composed",
    "period_manuscript": "Helsinki period of the manuscript",
}
