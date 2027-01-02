"""Reading and writing Penn-style labeled bracketing (.psd files).

The printer reproduces the layout CorpusSearch uses for its output, so that
files saved by Annotald diff cleanly against files run through CorpusSearch:

* a token (root) is printed as ``( `` followed by its children;
* a node whose children are all leaves is printed on one line;
* otherwise each child goes on its own line, aligned with the first child
  (the column right after ``(LABEL ``);
* indentation is either plain spaces or tabs-for-every-8-columns, depending
  on which CorpusSearch version produced the file (detected on read).

Files written by Annotald 1.x use an "expanded" layout instead: every
daughter on its own line.  Both layouts are recognized (see `Layout`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re


class PsdError(ValueError):
    def __init__(self, msg: str, line: int | None = None):
        self.line = line
        self.what = msg
        super().__init__(f"line {line}: {msg}" if line else msg)


@dataclass
class Tree:
    label: str
    children: list["Tree"] = field(default_factory=list)
    text: str | None = None  # set for leaves
    span: tuple[int, int] | None = field(default=None, compare=False, repr=False)  # roots: offsets in the source

    @property
    def is_leaf(self) -> bool:
        return self.text is not None


_TOKEN = re.compile(r"\(|\)|[^\s()]+")
_COMMENT = ("/*", "/~*")
_COMMENT_INSIDE = ("a comment inside a tree: comments can only stand between trees "
                   "(in a tree, use a node such as (CODE {COM:some_words}))")
_OTHER_COMMENTS = ("#", "//", "<!--", "%", ";")


def _outside(src: str, pos: int, tok: str, first: bool) -> str:
    """What is wrong with text that stands outside the trees."""
    upto = src[pos:src.find("(", pos)] if "(" in src[pos:] else src[pos:]
    if "*/" in upto and "*/" in src[:pos]:
        return f"text after the end of a comment: {tok!r} (a comment ends at the first '*/', and cannot hold another one)"
    if tok.startswith(_OTHER_COMMENTS):
        return f"text outside of a tree: {tok!r} (a comment is written /* ... */)"
    if first:
        return f"this does not look like a file of trees: it starts with {tok!r}, not with a bracket"
    return f"text outside of a tree: {tok!r}"


def _unclosed(src: str, start: int) -> str:
    """Where the closing bracket of the tree at `start` may be missing:
    before the next line that starts as a tree does, with a bracket."""
    m = re.compile(r"^\(", re.M).search(src, start + 1)
    return ("this tree is never closed: a ')' is missing"
            + (f" (the next tree starts in line {src.count(chr(10), 0, m.start()) + 1})" if m else ""))


def parse(src: str, start: int = 0, end: int | None = None) -> list[Tree]:
    """Parse a whole .psd file into a list of root nodes (label "").

    CorpusSearch comments, ``/* ... */`` and ``/~* ... *~/``, may stand
    between trees (the IcePaHC release files start with one; CorpusSearch's
    output, and Treebank Studio's ``tbs query``, have both, the second
    holding a tree's sentence); they are skipped here, and the file reader
    keeps them as they are.

    With `start` and `end`, only that part of the text; lines and spans are
    still those of the whole."""
    roots: list[Tree] = []
    stack: list[Tree] = []
    root_start = 0
    pending_label = False  # just saw "(" and wait for a label
    line = 1 + src.count("\n", 0, start)
    pos = start
    skip_until = 0  # the end of a comment
    for m in _TOKEN.finditer(src, start, len(src) if end is None else end):
        if m.start() < skip_until:
            continue
        line += src.count("\n", pos, m.start())
        pos = m.start()
        tok = m.group()
        if not stack and tok[0] == "\ufeff":
            # a byte order mark, which some Windows editors write, is not
            # text; files put together may have one in the middle too
            tok = tok.lstrip("\ufeff")
            if not tok:
                continue
        if not stack and tok.startswith(("/*", "/~*")):
            start, close = ("/*", "*/") if tok.startswith("/*") else ("/~*", "*~/")
            end = src.find(close, m.end() - len(tok) + len(start))
            if end < 0:
                raise PsdError(f"a comment '{start}' is never closed with '{close}'"
                               + (" ('*/' does not close it)" if start == "/~*" and "*/" in src[m.start():] else
                                  " ('*~/' does not close it)" if start == "/*" and "*~/" in src[m.start():] else ""),
                               line)
            skip_until = end + len(close)
            continue
        if stack and tok not in "()":
            # '/*' may be a word, but not a label, nor one of several words
            cur = stack[-1]
            if ((tok.startswith(_COMMENT) and (pending_label or cur.children or cur.text is not None))
                    or (cur.text or "").startswith(_COMMENT)):
                raise PsdError(_COMMENT_INSIDE, line)
        if tok == "(":
            node = Tree("")
            if not stack:
                root_start = m.start()
            if stack:
                cur = stack[-1]
                if cur.text is not None:
                    if cur.text.startswith(_COMMENT):
                        raise PsdError(_COMMENT_INSIDE, line)
                    raise PsdError(f"node ({cur.label} {cur.text} ...) has both text and children "
                                   f"(is a ')' missing after {cur.text!r}?)", line)
                cur.children.append(node)
            stack.append(node)
            pending_label = True
        elif tok == ")":
            if not stack:
                raise PsdError("a ')' too many" + (
                    f", after the tree that starts in line {src.count(chr(10), 0, root_start) + 1}" if roots else ""), line)
            node = stack.pop()
            if not stack:
                node.span = (root_start, m.end())
                roots.append(node)
            pending_label = False
        else:
            if not stack:
                raise PsdError(_outside(src, m.start(), tok, not roots), line)
            cur = stack[-1]
            if pending_label:
                cur.label = tok
                pending_label = False
            elif cur.children:
                raise PsdError(f"node ({cur.label} ...) has both children and text {tok!r}", line)
            elif cur.text is not None:
                raise PsdError(f"leaf ({cur.label} {cur.text} ...) has more than one word: {tok!r}", line)
            else:
                cur.text = tok
    if stack:
        raise PsdError(_unclosed(src, root_start), src.count("\n", 0, root_start) + 1)
    return roots


def detect_tabs(src: str) -> bool:
    return re.search(r"^\t", src, re.M) is not None


@dataclass
class Layout:
    tabs: bool = True  # indent with tabs (8 columns each) and spaces
    inline: bool = True  # CorpusSearch: daughters that are all words on one line
    # where a tree's ID goes: on the last line, ')) (ID X,.1))', as the reid
    # scripts wrote it in IcePaHC, or on a line of its own, as CorpusSearch
    # and Annotald 1.x write it; a file keeps its own
    id_inline: bool = False

    @classmethod
    def detect(cls, src: str) -> "Layout":
        if not src.strip():
            return cls()
        # two leaves on one line (other than a reid-style "(ID ...)") means
        # the CorpusSearch layout
        inline = re.search(r"\([^\s()]+ [^\s()]+\) \((?!ID )[^\s()]+ [^\s()]+\)", src) is not None
        same_line = len(_ID_SAME_LINE.findall(src))
        own_line = len(_ID_OWN_LINE.findall(src))
        return cls(tabs=detect_tabs(src), inline=inline, id_inline=same_line > own_line)


_ID_SAME_LINE = re.compile(r"\) \(ID [^\s()]+\)\)[ \t]*$", re.M)
_ID_OWN_LINE = re.compile(r"^[ \t]*\(ID [^\s()]+\)\)[ \t]*$", re.M)


def id_on_last_line(text: str) -> str:
    """A formatted tree with its ID moved up to the end of the line before:
    ')) (ID X,.1))' instead of '))' and '(ID X,.1))' on a line of its own."""
    return re.sub(r"\n[ \t]*(\(ID [^\s()]+\)\))$", r" \1", text)


def _inline_leaf(t: Tree) -> bool:
    # CorpusSearch keeps a node on one line only when all its children are
    # leaves holding ordinary text.  Empty categories (*T*-1, *pro*, ...) and
    # CODE nodes with a colon (CODE {COM:...}, CODE MS:unclear, ...) force
    # one child per line.  Determined empirically against CS 2.003.04 output.
    if not t.is_leaf or t.text.startswith("*"):
        return False
    return not (t.label.startswith("CODE") and ":" in t.text)


def _fmt(t: Tree, col: int, out: list[str], inline: bool = True) -> None:
    if t.is_leaf:
        out.append(f"({t.label} {t.text})")
        return
    head = f"({t.label} " if t.label else "( "
    if not t.children:
        out.append(f"({t.label})")
        return
    out.append(head)
    child_col = col + len(head)
    if inline and t.label and all(_inline_leaf(c) for c in t.children):
        out.append(" ".join(f"({c.label} {c.text})" for c in t.children))
    else:
        for i, c in enumerate(t.children):
            if i:
                out.append("\n" + " " * child_col)
            _fmt(c, child_col, out, inline)
    out.append(")")


def format_tree(t: Tree, tabs: bool = False, inline: bool = True) -> str:
    out: list[str] = []
    _fmt(t, 0, out, inline)
    s = "".join(out)
    if tabs:
        s = re.sub(r"^( +)", lambda m: "\t" * (len(m.group(1)) // 8) + " " * (len(m.group(1)) % 8), s, flags=re.M)
    return s


def format_trees(trees: list[Tree], tabs: bool = False, inline: bool = True) -> str:
    return "\n\n".join(format_tree(t, tabs, inline) for t in trees) + "\n"


def canon(t: Tree, skip_id: bool = False) -> str:
    """One-line bracketing, for comparing trees regardless of layout."""
    if t.is_leaf:
        return f"({t.label} {t.text})"
    kids = [c for c in t.children if not (skip_id and c.is_leaf and c.label == "ID")]
    inner = " ".join(canon(c, skip_id) for c in kids)
    return f"({t.label} {inner})" if t.label else f"( {inner})"


# --------------------------------------------------------------------------
# coindices

LABEL_INDEX = re.compile(r"^(.*[^-=])([-=])(\d+)$")
TEXT_INDEX = re.compile(r"^(\*[^-]*\*?|\*)-(\d+)$")


def walk(t: Tree):
    yield t
    for c in t.children:
        yield from walk(c)


def index_series(index: str) -> str | None:
    """Which series an index as written belongs to: "plain" (1, 2, 3, ...),
    "zeros" (0, 00, 000, ...: another kind of link, as in YCOE's IP-0 and
    IPX=0), or None for a malformed one ("001", "07", or more than 18
    digits), which is left as it is."""
    if len(index) > 18:
        return None
    if not index.startswith("0"):
        return "plain"
    return "zeros" if not index.strip("0") else None


def renumber_indices(token: Tree) -> None:
    """Renumber the coindices of one token: indexed labels (NP-1, NP=1) in
    the order they first appear, each series on its own, 1, 2, 3, ... and
    0, 00, 000, ... (index_series); traces (*T*-1, *ICH*-1, ...) follow their
    label. Indices that appear only on traces, and malformed ones, are left
    alone."""
    mapping: dict[str, str] = {}
    counts = {"plain": 0, "zeros": 0}
    for n in walk(token):
        m = LABEL_INDEX.match(n.label)
        if m and n.label != "ID" and m.group(3) not in mapping:
            series = index_series(m.group(3))
            if series:
                counts[series] += 1
                mapping[m.group(3)] = str(counts[series]) if series == "plain" else "0" * counts[series]
    for n in walk(token):
        if n.label == "ID":
            continue
        m = LABEL_INDEX.match(n.label)
        if m and m.group(3) in mapping:
            n.label = m.group(1) + m.group(2) + mapping[m.group(3)]
        if n.text is not None:
            m = TEXT_INDEX.match(n.text)
            if m and m.group(2) in mapping:
                n.text = f"{m.group(1)}-{mapping[m.group(2)]}"


# --------------------------------------------------------------------------
# word count

_LETTER = re.compile(r"[^\W\d_]")  # any letter, in any script
# a word split in two: word$ $word, word@ @word, word> <word (also with
# -lemma or =lemma); not markup such as IcePaHC's <dash/>
_JOIN_END = re.compile(r"(?:[$@]|(?<!/)>)(-[^-]*|=[^=]*)?$")
_TAG_START = re.compile(r"<\w+/>")


_LETTER_OR_DIGIT = re.compile(r"[^\W_]")


def is_word_leaf(t: Tree) -> bool:
    """A terminal with a word of the text: not punctuation (PUNC, or a label
    without letters such as , and .), a line break (LB), an empty category,
    a comment or an ID, and with a letter or digit in it."""
    if not t.is_leaf or t.label in ("ID", "PUNC", "LB") or t.label.startswith("CODE"):
        return False
    if not _LETTER.search(t.label):
        return False
    x = t.text
    if x.startswith("*") or x == "0" or x.startswith("{"):
        return False
    return _LETTER_OR_DIGIT.search(x) is not None


def lemma_kind(n: int, dash: int, equals: int) -> str:
    """The lemma separator of n words, of which so many have a '-' or '='
    inside. Files have lemmas on nearly all their words or on hardly any; in
    those without, up to 4% of the words have a hyphen, and some old texts
    have '=' in up to 14%."""
    return "=" if equals * 2 > n else "-" if dash * 100 > n * 15 else ""


def lemma_separator(trees: list[Tree]) -> str:
    """How the words of a file are written: "=" (word=lemma), "-" (word-lemma)
    or "" (without lemmas)."""
    n = dash = equals = 0
    for t in trees:
        for leaf in walk(t):
            if is_word_leaf(leaf):
                n += 1
                inside = leaf.text[1:-1]
                dash += "-" in inside
                equals += "=" in inside
    return lemma_kind(n, dash, equals)


MARKERS = ("@", "$")  # how a word split in two may be marked: zu@ @m, mál$ $inu


def ends_with_marker(word: str, mark: str) -> bool:
    """Is it the first part of a split word, with or without a lemma?"""
    return re.search(re.escape(mark) + r"(?:[-=].*)?$", word) is not None


def marker_kind(pairs: dict[str, int], dollars: int) -> str:
    """The marker of a file with so many pairs (zu@ @m), and so many words
    that start or end with $ (one that does both counts twice). If most of
    those are in no pair, $ is a letter, as in some transliterations, where
    two such words meet now and then."""
    if pairs["$"] * 4 <= dollars:
        pairs = {**pairs, "$": 0}
    best = max(MARKERS, key=lambda m: pairs[m])
    return best if pairs[best] else ""


def split_marker(trees: list[Tree]) -> str:
    """How words split in two are marked: "@" (zu@ @m), "$" (mál$ $inu), or ""
    if there are none."""
    pairs = dict.fromkeys(MARKERS, 0)
    dollars = 0
    for t in trees:
        prev = ""
        for leaf in walk(t):
            if is_word_leaf(leaf):
                word = leaf.text
                if word[0] in pairs and ends_with_marker(prev, word[0]):
                    pairs[word[0]] += 1
                if "$" in word:
                    dollars += word.startswith("$") + ends_with_marker(word, "$")
                prev = word
    return marker_kind(pairs, dollars)


@dataclass
class Counts:
    """What the leaves of some trees are."""
    words: int = 0  # of the text; one that the annotation split in two counts once
    punctuation: int = 0  # also signs such as § that are labeled as words
    empty: int = 0  # empty categories: *T*-1, *pro*, 0
    code: int = 0  # CODE nodes, each with all that is in it
    other: int = 0  # line breaks and notes, {...}

    def add(self, more: "Counts") -> None:
        for k, n in vars(more).items():
            setattr(self, k, getattr(self, k) + n)


def count(trees: list[Tree]) -> Counts:
    """Words of the text, as Treebank Studio counts them: punctuation, empty
    categories, comments and IDs are not words, and a word the annotation
    split in two (mál$ $inu, word@ @word, word> <word) counts once."""
    out = Counts()
    for t in trees:
        leaves = []
        # nothing under a CODE or punctuation phrase is text, e.g. IcePaHC's
        # (CODE (CODE <heading>) (NP ...)), as in Treebank Studio
        stack = [t]
        while stack:
            k = stack.pop()
            if k.is_leaf:
                leaves.append(k)
            elif k.label.startswith("CODE"):
                out.code += 1
            elif k.label and (k.label in ("PUNC", "LB") or not _LETTER.search(k.label)):
                out.other += 1
            else:
                stack.extend(reversed(k.children))
        prev = None
        for leaf in leaves:
            if is_word_leaf(leaf):
                starts = leaf.text[:1] in "$@" or (leaf.text[:1] == "<" and not _TAG_START.match(leaf.text))
                if not (prev is not None and _JOIN_END.search(prev.text) and starts):
                    out.words += 1
                prev = leaf
            elif leaf.label.startswith("CODE"):
                out.code += 1
            elif leaf.text.startswith("*") or leaf.text == "0":
                out.empty += 1
            elif leaf.label == "LB" or leaf.text.startswith("{") and len(leaf.text) > 1:
                out.other += 1
            elif leaf.label not in ("ID", "$"):  # ($ 's) belongs to the word before it
                out.punctuation += 1
    return out


def word_count(trees: list[Tree]) -> int:
    return count(trees).words
