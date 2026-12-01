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


def parse(src: str) -> list[Tree]:
    """Parse a whole .psd file into a list of root nodes (label "").

    CorpusSearch comments, ``/* ... */`` and ``/~* ... *~/``, may stand
    between trees (the IcePaHC release files start with one; CorpusSearch's
    output, and Treebank Studio's ``tbs query``, have both, the second
    holding a tree's sentence); they are skipped here, and the file reader
    keeps them as they are."""
    roots: list[Tree] = []
    stack: list[Tree] = []
    root_start = 0
    pending_label = False  # just saw "(" and wait for a label
    line = 1
    pos = 0
    skip_until = 0  # the end of a comment
    for m in _TOKEN.finditer(src):
        if m.start() < skip_until:
            continue
        line += src.count("\n", pos, m.start())
        pos = m.start()
        tok = m.group()
        if not stack and tok.startswith(("/*", "/~*")):
            start, close = ("/*", "*/") if tok.startswith("/*") else ("/~*", "*~/")
            end = src.find(close, m.start() + len(start))
            if end < 0:
                raise PsdError(f"a comment '{start}' is never closed with '{close}'", line)
            skip_until = end + len(close)
            continue
        if tok == "(":
            node = Tree("")
            if not stack:
                root_start = m.start()
            if stack:
                cur = stack[-1]
                if cur.text is not None:
                    raise PsdError(f"node ({cur.label} {cur.text} ...) has both text and children", line)
                cur.children.append(node)
            stack.append(node)
            pending_label = True
        elif tok == ")":
            if not stack:
                raise PsdError("unbalanced ')'", line)
            node = stack.pop()
            if not stack:
                node.span = (root_start, m.end())
                roots.append(node)
            pending_label = False
        else:
            if not stack:
                raise PsdError(f"text outside of a tree: {tok!r}", line)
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
        raise PsdError("unbalanced '(' at end of file", line)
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

_LABEL_INDEX = re.compile(r"^(.*[^-=])([-=])(\d+)$")
_TEXT_INDEX = re.compile(r"^(\*[^-]*\*?|\*)-(\d+)$")


def _walk(t: Tree):
    yield t
    for c in t.children:
        yield from _walk(c)


def renumber_indices(token: Tree) -> None:
    """Renumber the coindices of one token the way CorpusSearch does on
    output: indexed labels (NP-1, NP=1) are numbered 1, 2, 3, ... in the
    order they first appear, and traces (*T*-1, *ICH*-1, ...) follow their
    label.  Indices that appear only on traces are left alone."""
    mapping: dict[str, str] = {}
    for n in _walk(token):
        m = _LABEL_INDEX.match(n.label)
        if m and n.label != "ID" and m.group(3) not in mapping:
            mapping[m.group(3)] = str(len(mapping) + 1)
    for n in _walk(token):
        if n.label == "ID":
            continue
        m = _LABEL_INDEX.match(n.label)
        if m:
            n.label = m.group(1) + m.group(2) + mapping[m.group(3)]
        if n.text is not None:
            m = _TEXT_INDEX.match(n.text)
            if m and m.group(2) in mapping:
                n.text = f"{m.group(1)}-{mapping[m.group(2)]}"


# --------------------------------------------------------------------------
# word count

_LETTER = re.compile(r"[^\W\d_]")  # any letter, in any script
# a word split in two: word$ $word, word@ @word, word> <word (also with
# -lemma); not markup such as IcePaHC's <dash/>
_JOIN_END = re.compile(r"(?:[$@]|(?<!/)>)(-[^-]*)?$")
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


def word_count(trees: list[Tree]) -> int:
    """Words of the text, as Treebank Studio counts them: punctuation, empty
    categories, comments and IDs are not words, and a word the annotation
    split in two (mál$ $inu, word@ @word, word> <word) counts once."""
    n = 0
    for t in trees:
        leaves = []
        # nothing under a CODE or punctuation phrase is text, e.g. IcePaHC's
        # (CODE (CODE <heading>) (NP ...)), as in Treebank Studio
        stack = [t]
        while stack:
            k = stack.pop()
            if k.is_leaf:
                leaves.append(k)
            elif k.label and (k.label.startswith("CODE") or k.label in ("PUNC", "LB") or not _LETTER.search(k.label)):
                continue
            else:
                stack.extend(reversed(k.children))
        prev = None
        for leaf in leaves:
            if not is_word_leaf(leaf):
                continue
            starts = leaf.text[:1] in "$@" or (leaf.text[:1] == "<" and not _TAG_START.match(leaf.text))
            joined = prev is not None and _JOIN_END.search(prev.text) and starts
            if not joined:
                n += 1
            prev = leaf
    return n
