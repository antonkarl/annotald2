"""What the Fix button of the format check offers where a problem has more
than one answer, or needs something from the user.

Each choice says what it does ("say") and how ("do"):

* "edits": new labels or texts, each with its node ("path", from the top of
  the tree) and what was there ("was");
* "link": the user clicks a node that gets the same index;
* "lemma": a box with the word and its lemma.

A lone choice is done at once, several become a menu (annotald.js).
"""

from __future__ import annotations

import re

from .formatcheck import Facts, bare_trace, even_halves, is_punctuation, split_parts
from .psd import LABEL_INDEX, TEXT_INDEX, Tree

_LETTER_INDEX = re.compile(r"^(.*[^-=])[-=]o+$")
_TWO_INDEXES = re.compile(r"(\*[^-]*)-(\d+(?:-\d+)+)$")


def _edits(say: str, *changes: tuple[list[int], str, str, str]) -> dict:
    return {"do": "edits", "say": say, "edits": [{"path": path, "what": what, "was": was, "new": new}
                                                for path, what, was, new in changes]}


def index_choices(kind: str, n: Tree, path: list[int], on_text: bool) -> list[dict]:
    """For lone-index, no-index and malformed-index; `on_text`: the index is
    that of the trace, not of the label."""
    link = {"do": "link", "onText": on_text, "say": "Link to another node …"}
    if kind == "no-index":
        return [{**link, "onText": True}]
    if on_text:
        if m := _TWO_INDEXES.match(n.text):
            return [_edits(f"Keep {x}: {m.group(1)}-{x}", (path, "text", n.text, f"{m.group(1)}-{x}"))
                    for x in dict.fromkeys(m.group(2).split("-"))]
        without = TEXT_INDEX.match(n.text).group(1)
        if bare_trace(without):  # without an index it would be the next problem
            return [link]
        return [_edits(f"Remove the index: {without}", (path, "text", n.text, without)), link]
    m = LABEL_INDEX.match(n.label)
    without = (m or _LETTER_INDEX.match(n.label)).group(1)
    remove = _edits(f"Remove the index: {without}", (path, "label", n.label, without))
    return [remove, link] if m else [remove]  # o, oo are set by hand


def _divide(text: str, sep: str) -> tuple[str, str]:
    """(the word, what follows it: its lemma or gloss)"""
    if sep and (halves := even_halves(text, sep)):
        return halves[0], text[len(halves[0]):]
    at = text.find("^", 1)
    return (text[:at], text[at:]) if at > 0 else (text, "")


def split_choices(t: Tree, leaf: Tree, known: Facts, paths: dict[int, list[int]]) -> list[dict]:
    """For lone-split-word: the mark that the word next to it lacks, or has at
    the wrong end, or else no mark here. The other part may be in the tree
    before or after this one: then only the last."""
    mark = known.mark
    parts = split_parts([(0, t)], mark)
    i = next(k for k, p in enumerate(parts) if p[1] is leaf)
    _, _, first, second = parts[i]
    lacks_before = second and not (i and parts[i - 1][2])
    k = i - 1 if lacks_before else i + 1
    word, rest = _divide(leaf.text, known.sep)
    out = []
    if 0 <= k < len(parts) and not is_punctuation(parts[k][1], known.labels):
        other = parts[k][1]
        w, r = _divide(other.text, known.sep)
        where = "before" if lacks_before else "after"
        say = f"Mark the word {where}"
        if lacks_before:
            # $gef $ðu: a mark at the wrong end
            if parts[k][3] and len(w) > len(mark) and not (k and parts[k - 1][2]):
                w, say = w[len(mark):], f"Move the mark of the word {where}"
            new = w + mark
            shown = f"{new} {word}"
        else:
            if parts[k][2] and len(w) > len(mark) and not (k + 1 < len(parts) and parts[k + 1][3]):
                w, say = w[:-len(mark)], f"Move the mark of the word {where}"
            new = mark + w
            shown = f"{word} {new}"
        out.append(_edits(f"{say}: {shown}", (paths[id(other)], "text", other.text, new + r)))
    plain = word[len(mark):] if lacks_before else word.removesuffix(mark)
    if plain and plain != word:
        out.append(_edits(f"Remove the mark: {plain}", (paths[id(leaf)], "text", leaf.text, plain + rest)))
    return out


def lemma_choices(leaf: Tree, sep: str) -> list[dict]:
    """For malformed-lemma and no-lemma: the box, with a guess in it."""
    parts = [p for p in leaf.text.split(sep) if p]
    if len(parts) > 1 and len(set(parts)) == 1:
        word = lemma = parts[0]  # "-"-"
    elif len(parts) > 1:
        word, lemma = sep.join(parts[:-1]), parts[-1]
    else:
        word, lemma = "".join(parts), ""
    return [{"do": "lemma", "say": "Correct the word and its lemma …", "was": leaf.text, "word": word,
             "lemma": lemma, "sep": sep}]
