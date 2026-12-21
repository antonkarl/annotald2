"""Which trees of a text can match a query: a quick pass before indexing.

For a search in files that have no index (check.py: Annotald's query mode).
Building an index of a whole corpus to run one query takes far longer than
the query. This module goes through the text once and leaves out trees that
cannot match, judging by labels, words, mothers, daughters and what is
somewhere below a node. The trees that are left are indexed and searched as
always, so the engine alone decides what matches.

The one rule: **a tree that matches is never left out.** A tree that does
not match may be kept; it only costs time. So every test here is a
*necessary* condition, and a line of the query that is not understood here
is ignored. A change to the query language needs no change here, unless it
changes what one of the relations handled below means. tests/fuzz_prefilter.py
compares random queries with and without the filter.

How it works. Everything that must be known about a node is a bit:

- *may* bits: the node can be the node that a name of the query stands for
  (by its label, word and index);
- *sure* bits: the node certainly matches the pattern of a negated line or a
  none: line, and can be none of the query's named nodes. Only such a node
  rules something out: in "A !idoms B", B is a node other than the named ones.

For each name there is a Rule: what its daughters, its mother and the nodes
below it must or must not be. Each bracket pair is visited once, the
daughters before their mother, so a daughter counts only if its own rule
holds. A tree is kept if every name of some combination of the query has a
node. What follows from the same bits is the same each time, and is
remembered: most nodes cost a few dictionary lookups.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import pacql
from .engine import literal_carets
from .pacql import PARENT_OPS
from .indexer import cs_index, strip_index
from .psd import COMMENT, MAX_DEPTH, split_leaf

# a node with one word and nothing else, "(N word)"; the start of any other
# node, "(NP"; the end of one; a word that is not alone in its node
TOKEN = re.compile(r"\(\s*([^\s()]*)(?:\s+([^\s()]+)\s*\))?|(\))|([^\s()]+)")

BELOW = {"doms", "domslowest", "domslocal", "idomsmod"}      # B is somewhere below A
SISTERS = {"hassister", "sprec", "isprec"}
MAX_COMBINATIONS = 64


class NoFilter(Exception):
    """The query or the text is one this module does not handle: all the
    trees have to be indexed."""


@dataclass
class Rule:
    """What must hold of a node for it to be the node of a name."""
    bit: int = 0
    kids: int = 0                # every one of these among its daughters
    two: int = 0                 # two daughters each (two names, one pattern)
    mother: int = 0              # its mother is all of these
    below: int = 0
    no_kids: int = 0             # sure bits: none of these
    no_mother: int = 0
    no_below: int = 0
    count: list = field(default_factory=list)      # (operator, number): daughters that are not ignored

    def key(self):
        return (self.bit, self.kids, self.two, self.mother, self.below, self.no_kids, self.no_mother,
                self.no_below, tuple(self.count))


@dataclass
class Found:
    trees: list[tuple[int, int, int]]      # (number from 0, start, end) of the trees that can match
    total: int                             # trees in the text
    text: str                              # what start and end refer to (comments blanked out)
    labels: set[str]                       # every label in the text, as written


def _label_test(pattern: str, ignored: frozenset):
    """(can a label match, does it surely) for a label pattern. Whether a
    pattern means ignored labels (punctuation, CODE) depends on which labels
    the corpus has (engine.Corpus.label_ids), so for those nothing is sure."""
    negated = pattern.startswith("!")
    rx = re.compile("(?:" + literal_carets(pattern[1:] if negated else pattern) + ")")

    def may(label):
        if label in ignored and negated:
            return True
        return (rx.fullmatch(label) is not None) != negated

    def sure(label):
        return label not in ignored and (rx.fullmatch(label) is not None) != negated
    return may, sure


def _word_test(op: str, text: str):
    """word, lemma -> bool, for idomsleaf, idomslemma and idomsempty."""
    if op == "idomsempty":
        rx = re.compile("(?:" + pacql.empty_category_regex(text) + ")")
        return lambda word, lemma: word is not None and rx.fullmatch(word) is not None
    inner, nocase = pacql.word_pattern(text, pacql.DEFAULT)
    negated, inner = pacql.negated_word(inner, pacql.DEFAULT)
    rx = re.compile("(?:" + inner + ")", re.IGNORECASE if nocase else 0)
    if op == "idomslemma":
        return lambda word, lemma: lemma is not None and (rx.fullmatch(lemma) is not None) != negated
    return lambda word, lemma: word is not None and (rx.fullmatch(word) is not None) != negated


class Filter:
    def __init__(self, query: pacql.Query, ignored=(), lemma_separator: str | None = None, id_label: str = "ID"):
        """``query``: parsed, in the default dialect. NoFilter if it cannot be
        used: its results depend on more than the tree, or a pattern is not a
        regular expression (the engine reports that)."""
        if len(query.subqueries) > MAX_COMBINATIONS:
            raise NoFilter("many combinations")
        if query.filter_text or query.logic_text or any(attr != ("tree", "id") for attr, *_ in query.where):
            raise NoFilter("text attributes or tree numbers")
        self.ignored = frozenset(ignored)
        self.sep = lemma_separator
        self.id_label = id_label
        self.bits: dict[tuple, int] = {}
        self.sure = 0                      # all sure bits
        rules: dict[tuple, Rule] = {}
        self.needs: list[int] = []
        try:
            for sq in query.subqueries:
                need, made = self._subquery(sq)
                if need not in self.needs:
                    self.needs.append(need)
                rules.update((r.key(), r) for r in made)
            self.tests = [self._test(key) for key in self.bits]
        except (re.error, ValueError) as e:            # PacqlError is a ValueError
            raise NoFilter(str(e)) from None
        self.rules = list(rules.values())
        self.below = 0
        most = 0
        for r in self.rules:
            self.below |= r.below | r.no_below
            most = max([most] + [n for _, n in r.count])
        self.most = most + 1 if any(r.count for r in self.rules) else 0     # count daughters up to this
        self.phrases: dict[str, int] = {}             # label -> bits, for a node without a word of its own
        self.words: dict = {}                         # label -> bits with a word; None: depends on the word
        self.by_word: dict[tuple[str, str], int] = {}
        self.is_ignored: dict[str, bool] = {}
        self.memo: dict[tuple, int] = {}

    # -- from the query to rules ----------------------------------------------------

    def _bit(self, key: tuple) -> int:
        return self.bits.setdefault(key, 1 << len(self.bits))

    def _subquery(self, sq) -> tuple[int, list[Rule]]:
        names = pacql.bound_names(sq.exprs)
        views = sq.views()          # names that no section sees together may be one node
        tests: dict[str, list] = {n: [] for n in names}
        for n in names:
            kind = sq.kinds.get(n, "labelexists")
            pattern = pacql.label_pattern(n, pacql.DEFAULT)
            if n == pacql.TREE_NODE:
                continue                                        # can be any node here
            if kind == "labelexists":
                tests[n].append(("label", pattern, True))
            elif kind in ("wordexists", "lemmaexists"):
                tests[n].append(("idomsleaf" if kind == "wordexists" else "idomslemma", pattern, True))
            elif kind == "exists":
                tests[n].append(("exists", pattern, True))
            # words in a row, near: any node
        for e in sq.exprs:
            if e.a not in tests:
                continue
            if e.op == "haslabel":
                tests[e.a].append(("label", e.b, not e.negated))
            elif e.op in ("idomsleaf", "idomslemma", "idomsempty"):
                tests[e.a].append((e.op, e.b, not e.negated))
            elif e.op == "hasindex":
                tests[e.a].append(("index", "", not e.negated))
        rules = {n: Rule(self._bit(("may", tuple(tests[n])))) for n in names}

        mothers: dict[str, set[str]] = {}
        for e in sq.exprs:
            if e.op in PARENT_OPS and not e.negated:
                mothers.setdefault(e.b, set()).add(e.a)

        def other(pattern_of: str, than: str, daughter: bool = False) -> int:
            """The sure bit for a node that matches a pattern and is none of
            the named nodes (``than`` itself aside: it is not its own
            mother or daughter). As a daughter of ``than``, it is also none
            of those that the query gives another mother."""
            rivals = tuple(rules[y].bit for y in names
                           if y != than and not (daughter and any(m != than and pacql.apart(views, m, than)
                                                                  for m in mothers.get(y, ()))))
            bit = self._bit(("sure", pacql.label_pattern(pattern_of, pacql.DEFAULT), rivals))
            self.sure |= bit
            return bit

        def by_label(name: str) -> bool:
            return name != pacql.TREE_NODE and sq.kinds.get(name, "labelexists") == "labelexists"

        need, extra, daughters = 0, [], {}
        for e in sq.exprs:
            if e.op in pacql.BINARY and not e.negated:
                a, b = rules[e.a], rules[e.b]
                if e.op in PARENT_OPS:
                    others = daughters.setdefault(e.a, set())
                    if any(rules[y].bit == b.bit and y != e.b and pacql.apart(views, y, e.b) for y in others):
                        a.two |= b.bit
                    others.add(e.b)
                    a.kids |= b.bit
                    b.mother |= a.bit
                    if e.op == "idomsonly":
                        # one daughter, not counting ignored ones; none, if
                        # that only daughter is itself ignored
                        a.count.append(("<", 2))
                elif e.op in BELOW:
                    a.below |= b.bit
                elif e.op in SISTERS:
                    # some node has both as daughters
                    m = Rule(self._bit(("may", (), len(extra) + 1)), kids=a.bit | b.bit,
                             two=a.bit if a.bit == b.bit else 0)
                    extra.append(m)
                    need |= m.bit
            elif e.op in pacql.BINARY and e.b not in rules and e.a in rules and by_label(e.b):
                if e.op == "idoms":
                    rules[e.a].no_kids |= other(e.b, e.a, daughter=True)
                elif e.op == "doms":
                    rules[e.a].no_below |= other(e.b, e.a)
            elif e.op in ("idomstotal", "idomstotal>", "idomstotal<") and e.a in rules:
                op, n = e.op[len("idomstotal"):] or "=", int(e.b)
                if n < 0:
                    raise NoFilter("a negative number")
                if not e.negated:
                    rules[e.a].count.append((op, n))
        for block in sq.none:
            # only a block of one line 'N idoms X' or 'X idoms N', N a new node
            if len(block) != 1 or block[0].op not in ("idoms", "doms") or block[0].negated:
                continue
            e = block[0]
            new = [x for x in (e.a, e.b) if x not in sq.main_names]
            if len(new) != 1 or not by_label(new[0]):
                continue
            if new[0] == e.b and e.a in rules:
                if e.op == "idoms":
                    rules[e.a].no_kids |= other(e.b, e.a, daughter=True)
                else:
                    rules[e.a].no_below |= other(e.b, e.a)
            elif new[0] == e.a and e.b in rules and e.op == "idoms":
                rules[e.b].no_mother |= other(e.a, e.b)
        for r in rules.values():
            need |= r.bit
        return need, list(rules.values()) + extra

    def _test(self, key: tuple):
        """For a bit: label, has an index, word, lemma, the bits so far -> bool."""
        if key[0] == "sure":
            sure = _label_test(key[1], self.ignored)[1]
            rivals = 0
            for b in key[2]:
                rivals |= b
            return lambda label, index, word, lemma, bits: not bits & rivals and sure(label)
        parts = []
        for kind, pattern, want in key[1]:
            if kind == "label":
                may, sure = _label_test(pattern, self.ignored)
                parts.append((lambda l, i, w, m, f=may: f(l)) if want else (lambda l, i, w, m, f=sure: not f(l)))
            elif kind == "index":
                parts.append(lambda l, i, w, m, want=want: i == want)
            elif kind == "exists":
                may, word = _label_test(pattern, self.ignored)[0], _word_test("idomsleaf", pattern)
                parts.append(lambda l, i, w, m, f=may, g=word: f(l) or g(w, m))
            else:
                parts.append(lambda l, i, w, m, f=_word_test(kind, pattern), want=want: f(w, m) == want)
        return lambda label, index, word, lemma, bits: all(p(label, index, word, lemma) for p in parts)

    # -- nodes ------------------------------------------------------------------------

    def _node(self, raw: str, leaf: str | None) -> int:
        """The bits of a node, from its label and word alone."""
        label = strip_index(raw)[0]
        index = cs_index(raw) is not None
        word, lemma = split_leaf(leaf, self.sep) if leaf is not None else (None, None)
        bits = 0
        for first in ("may", "sure"):           # sure bits look at the may bits
            for (key, bit), test in zip(self.bits.items(), self.tests):
                if key[0] == first and test(label, index, word, lemma, bits):
                    bits |= bit
        return bits

    def _phrase(self, raw: str) -> int:
        bits = self.phrases[raw] = self._node(raw, None)
        return bits

    def _word(self, raw: str, leaf: str) -> int:
        """The same for a node with one word; remembered for the label if no
        test looks at words."""
        if raw not in self.words:
            uses_words = any(kind not in ("label", "index") for key in self.bits if key[0] == "may"
                             for kind, _, _ in key[1])
            self.words[raw] = None if uses_words else self._node(raw, leaf)
        if self.words[raw] is not None:
            return self.words[raw]
        bits = self.by_word[raw, leaf] = self._node(raw, leaf)
        return bits

    def _holds(self, key: tuple) -> int:
        """Which names the node can be: the may bits whose rule holds."""
        bits, kids, two, below, count, mother = key
        out = 0
        for r in self.rules:
            if (bits & r.bit and kids & r.kids == r.kids and two & r.two == r.two
                    and mother & r.mother == r.mother and below & r.below == r.below
                    and not kids & r.no_kids and not mother & r.no_mother and not below & r.no_below
                    and all(count == n if op == "=" else count > n if op == ">" else count < n
                            for op, n in r.count)):
                out |= r.bit
        self.memo[key] = out
        return out

    # -- the text -----------------------------------------------------------------------

    def run(self, text: str) -> Found:
        """The trees that can match. NoFilter if the brackets do not balance
        or there is text between the trees (the reader reports those)."""
        if "/*" in text or "/~*" in text:
            text = COMMENT.sub(lambda m: " " * len(m.group()), text)
        phrases, words, by_word, memo, needs = self.phrases, self.words, self.by_word, self.memo, self.needs
        sure, relevant, most, id_label = self.sure, self.below, self.most, self.id_label
        is_ignored = self.is_ignored
        alone = set()                      # labels of trees of one word
        out: list[tuple[int, int, int]] = []
        total = start = 0
        stack: list[tuple] = []
        # the open node: its bits, its mother's, what its daughters are, what
        # two of them are, what is below it, how many daughters it has
        bits = mother = kids = two = below = count = 0
        found = 0                          # names that have a node in this tree
        odd = wrapped = False              # odd: words next to other daughters: the engine decides
        for m in TOKEN.finditer(text):
            label, leaf, close, loose = m.groups()
            if leaf is not None:                       # (N word)
                if not stack:
                    out.append((total, m.start(), m.end()))
                    alone.add(label)
                    total += 1
                    continue
                if label == id_label and wrapped and len(stack) == 1:
                    continue                           # the tree's ID is not part of it
                b = words.get(label)
                if b is None:
                    b = by_word.get((label, leaf))
                    if b is None:
                        b = self._word(label, leaf)
                if b:
                    key = b, 0, 0, 0, 1 if most else 0, bits
                    v = memo.get(key)
                    if v is None:
                        v = self._holds(key)
                    found |= v
                    v |= b & sure
                    two |= kids & v
                    kids |= v
                    below |= v & relevant
                if count < most:
                    i = is_ignored.get(label)
                    if i is None:
                        i = is_ignored[label] = strip_index(label)[0] in self.ignored
                    count += not i
            elif close is None and loose is None:      # (NP
                if len(stack) == MAX_DEPTH - 1:
                    raise NoFilter("brackets too deep")
                b = phrases.get(label)
                if b is None:
                    b = self._phrase(label)
                if not stack:
                    start, found, odd, wrapped = m.start(), 0, False, label == ""
                    bits = mother = kids = two = below = count = 0
                    stack.append((0, 0, 0, 0, 0, 0, label))
                    # the bracket around a tree is a node only if it holds more
                    # than one (psd.normalize), so as a mother it rules nothing out
                    bits = b & ~sure if wrapped else b
                else:
                    if label == id_label and wrapped and len(stack) == 1:
                        odd = True
                    stack.append((bits, mother, kids, two, below, count, label))
                    mother = bits
                    bits = b
                    kids = two = below = count = 0
            elif close:
                if not stack:
                    raise NoFilter("a bracket too many")
                v = 0
                if bits:
                    key = bits, kids, two, below, count, mother
                    v = memo.get(key)
                    if v is None:
                        v = self._holds(key)
                    found |= v
                    v |= bits & sure
                under = below | v & relevant
                bits, mother, kids, two, below, count, label = stack.pop()
                if stack:
                    two |= kids & v
                    kids |= v
                    below |= under
                    if count < most:
                        i = is_ignored.get(label)
                        if i is None:
                            i = is_ignored[label] = strip_index(label)[0] in self.ignored
                        count += not i
                else:
                    if odd or any(found & need == need for need in needs):
                        out.append((total, start, m.end()))
                    total += 1
            else:                                      # a word next to other daughters
                if not stack:
                    raise NoFilter("text outside the trees")
                odd = True
        if stack:
            raise NoFilter("a bracket too few")
        return Found(out, total, text, set(phrases) | set(words) | alone)
