"""Parser for PaCQL, the query language of Treebank Studio.

A query is a set of sections separated by blank lines::

    define:                  optional: name replacement
    object NP-OB[12]

    IP-(MAT|SUB) idoms MD.*  main section: relations that must hold;
    MD.* sprec object        the first label is the anchor

    ov:1                     coding sections, "variable:value"
    MD.* sprec object
    ov:0
    object sprec MD.*
    ov:other                 a value with no lines: every anchor not
                             matched by an earlier value of 'ov'

    meta:                    extra output columns
    node nodewords object
    text year

    either:                  optional: alternatives, at least one of
    C domswords> 0           which must hold (lines within one
    or:                      alternative all hold); not in the output
    clause idoms W.*

    where:                   optional: search only some texts (or trees)
    text century 15|16       attribute and pattern (whole value); lines
    text genre !rel-.*       must all hold; "!" negates the pattern

    none:                    optional: a structure that must not exist;
    MD.* idoms NEG           main-section names are its nodes, other
                             names are "some node"

A relation line is "A relation B"; idomsnumber also takes the position
(from 1, ignored nodes not counted, as CorpusSearch's iDomsNumber), and
idomsmod the labels that the nodes between A and B may have (as
CorpusSearch's iDomsMod):

    IP-MAT idomsnumber 2 VBPI
    NP-SBJ idomsmod NP.*|CONJP.* PRO

idomsviatrace follows a trace to the node with its index, as CorpusSearch's
iDomsViaTrace: "A idomsviatrace ICH B" means that A immediately dominates
an *ICH* trace with an index, and B is a child of a node with that index.
The kind of trace is written as for idomsempty (stars optional):

    IP-MAT idomsviatrace ICH IP-SUB

A line "X exists" finds a node anywhere in the tree whose label or word
matches the pattern X, as CorpusSearch's exists; "X labelexists",
"X wordexists" and "X lemmaexists" test only the label, the word or the
lemma. The line binds the node X like a relation does (it can be the whole
query), and the name X then means a node found that way everywhere in the
query. "X !exists" (etc.) means that no node in the anchor's tree matches;
X is then only a pattern, not a node:

    IP-INF exists
    battery wordexists
    IP-MAT idoms NP-SBJ
    battery !wordexists

A word in idomsleaf, idomslemma, wordexists or lemmaexists may stand in
quotes: double quotes are the same as none, and in single quotes case is
ignored ('lord' matches lord, Lord and LORD). A quoted name is a word, so
it cannot stand where a label is meant; other lines refer to the node of
"'lord' wordexists" by its name, quotes included (pacql._check_quotes):

    N.* idomsleaf 'lord'
    NP-SBJ idoms 'guð'
    'guð' wordexists

A main section with no relation, only conditions, finds the node of each
condition as an exists line would; the first line's node is the anchor:

    N.* idomslemma maður

The string relations test the words under a node, written in double quotes
(case matters) or single quotes (case ignored) with a space between them; each word is a regular expression for one word of the
text (split words rejoined, as in the text column), and between them only
punctuation, CODE and empty categories may stand. domsstring: the node
dominates the words in that order; spansstring: its words are exactly
these; domslemmastring and spanslemmastring do the same with lemmas, one
for each part of a split word ('land$ $inu': 'land hinn'):

    PP domsstring "þvert á móti"
    NP.* domslemmastring "(góður|vondur) maður"
    .* spansstring "þvert á móti"
    PP spansstring 'í gær'

domsstringlowest and domslemmastringlowest keep, of the nodes that
contain an occurrence, only the lowest one that matches A's pattern;
domslowest: A dominates B and no node between them matches A's pattern.
Each occurrence (each B) is looked at on its own; results are A nodes, as
always (named *closest formerly, see RENAMED):

    .* domsstringlowest 'þvert á móti'
    PP domslowest NPR.*

domslocal: A dominates B and no node strictly between them matches the
pattern written before B; domswordslocal (and > <): A's words, not
counting those inside nodes matching the pattern (the outermost such
nodes inside A). For locality, e.g. not looking into subordinate clauses:

    IP-MAT domslocal IP-SUB.* NP-OB1
    IP-MAT domswordslocal> IP-SUB.* 20

"'í gær' stringexists" (lemmas: lemmastringexists) finds a string of
words anywhere in the tree: the lowest node that holds them, as
'.* domsstringlowest'. The phrase is read as for the string relations,
before the relation name; it is the line's name, but no other line may
refer to it. With other lines it says that the tree has the words (or,
negated, has not):

    'til þess að' stringexists
    IP-MAT idoms NP-SBJ
    'í gær' !stringexists

"góður near 2 maður" finds two words, or strings in quotes, with at most
2 words between them, in either order; the node found is the lowest one
holding both. "lemmanear" matches lemmas. Distance counts words as the
text column does (no punctuation or empty categories, a split word one
word); with lemmas, two lemmas in one split word are 0 apart. Like a
stringexists line, the line is its node's name and no other line can
refer to it; after the first line it says the tree has the words:

    'í gær' near 3 'kom'
    maður lemmanear 1 hinn

"1150.FIRSTGRAMMAR.* inid" is true of trees whose ID matches (the whole ID,
a regular expression; quotes as for a word); "!inid" of the others. It is
about the tree and names no node, so it can stand anywhere, also first. A
main section with nothing that names a node finds the trees themselves:

    IP-MAT idoms NP-SBJ
    1150.FIRSTGRAMMAR.SCI-LIN,.53 inid

A label pattern starting with "!" means a label that does not match:
"NP-SBJ idoms !PRO.*" is a subject with a child that is not PRO.*, as
CorpusSearch's "!" on an argument (a "[1]" prefix may stand before or after
the "!"). Not in the 2015 dialect, where "!" is a character of the label.

A line starting with "#" is a comment and is ignored (it does not end a
section, so it can stand between the lines of one).

Parsing follows the 2015 engine (legacy/treebank.py, TreebankQuery) so that
existing queries mean what they meant. Where the 2015 behavior is a quirk,
``Dialect`` selects old or fixed behavior (``--legacy`` for the old one).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import product

from .errors import index_value, whole_number
from .treeid import COLUMNS as TREE_COLUMNS, TreePattern

BINARY = {"idoms", "idomsfirst", "idomslast", "idomsonly", "idomsnumber", "idomsmod", "doms",
          "sprec", "isprec", "precedes", "iprecedes", "hassister", "sameindex", "ccommands",
          "idomsviatrace", "domslowest", "domslocal"}
# relations that make B a child of A
PARENT_OPS = {"idoms", "idomsfirst", "idomsnumber", "idomslast", "idomsonly"}
NUMBERED = {"idomsnumber"}    # "A idomsnumber 2 B": a position before B
VIA = {"idomsmod"}            # "A idomsmod NP|CONJP B": the labels allowed in between
# "A domslocal IP-SUB.* B": the labels not looked into; "A domswordslocal
# IP-SUB.* 7": the words of A outside such nodes
LOCAL_WORDS = {"domswordslocal", "domswordslocal>", "domswordslocal<"}
LOCAL = {"domslocal"} | LOCAL_WORDS
TRACE = {"idomsviatrace"}     # "A idomsviatrace ICH B": the kind of trace (as for idomsempty)
# "A domsstring "þvert á móti"": a string of words, in quotes
# "A domsstringlowest 'í gær'", "A domslowest B": only the lowest node
# matching A's pattern, per string or per B
LOWEST_STRING = {"domsstringlowest", "domslemmastringlowest"}
LOWEST = {"domslowest"} | LOWEST_STRING
STRING = {"domsstring", "domslemmastring", "spansstring", "spanslemmastring"} | LOWEST_STRING
# "CP-REL hasindex": the node's own label has an index (NP-SBJ-1, IP-MAT=4),
# read as CorpusSearch reads it; no argument. CorpusSearch's label patterns
# include the index, PaCQL's do not: 'CP-REL !hasindex' is CorpusSearch's
# 'CP-REL'
NOARG = {"hasindex"}
UNARY = {"haslabel", "idomsleaf", "idomslemma", "idomsempty", "domswords", "domswords>",
         "domswords<", "idomstotal", "idomstotal>", "idomstotal<"} | STRING | LOCAL_WORDS | NOARG
# "X exists": a node anywhere in the tree whose label or word (labelexists:
# label, wordexists: word, lemmaexists: lemma) matches X
# "'í gær' stringexists": a string of words anywhere in the tree (lemmas:
# lemmastringexists); the node found is the lowest one holding the words,
# as '.* domsstringlowest'. The phrase is the line's
# name, but no other line can refer to it.
# "góður near 2 maður", "'í gær' near 3 kom": two words or strings with at
# most n words between them, either order; the node found is the lowest
# one holding both; lemmanear: lemmas. Read and bound
# as a stringexists line (its line is its name), so it is in STRING_EXISTS
NEAR = {"near", "lemmanear"}
STRING_EXISTS = {"stringexists", "lemmastringexists"} | NEAR
# "1150.FIRSTGRAMMAR.* inid": the tree's ID matches (treeid.py). A condition
# on the tree: it names no node, wherever it stands (Expr.tree_only)
TREE_ID = {"inid"}
EXISTS = {"exists", "labelexists", "wordexists", "lemmaexists"} | STRING_EXISTS | TREE_ID
# the node of a main section that only has inid lines (and negated exists
# lines): the tree itself, i.e. its top node. Not a name a query can write
TREE_NODE = "the tree"
# "!idoms" etc.: no node with this relation exists; "!domsstring": the node
# does not have these words. Not the lowest strings: "a smaller node also
# has them" is not a useful question. Every other relation on one node: the
# condition does not hold for the node ("A !idomsleaf w": A is not a node
# whose word matches w)
NEGATABLE = BINARY | EXISTS | (UNARY - LOWEST_STRING)
ALL_RELATIONS = BINARY | UNARY | STRING | EXISTS

# the relations that match lemmas: an error on corpora without lemmas, and
# a notice on corpora with lemmas in some texts only
LEMMA_RELATIONS = {"idomslemma", "lemmaexists", "domslemmastring", "spanslemmastring",
                   "domslemmastringlowest", "lemmastringexists", "lemmanear"}


def lemma_relations(q: "Query") -> list[str]:
    """The lemma relations a parsed query uses, in any section, sorted."""
    lines = q.main + [e for exprs in q.blocks.values() for e in exprs] + [e for b in q.none for e in b]
    return sorted({e.op for e in lines if e.op in LEMMA_RELATIONS})

# Other spellings of the relation names.
# The canonical names above are the only ones used in examples and
# documentation; these are accepted as typed (case-sensitive, a fixed list).
# For relations CorpusSearch has: the variants its manual lists
# (CS-manual/SearchFunctions.html), without the all-uppercase ones its
# parser also takes; for PaCQL's own: the same patterns (a lowercase "i"
# for "immediately"; otherwise both capitalizations). A new relation gets
# its aliases here too.
ALIASES = {
    "idoms": ["iDominates", "idominates", "iDoms"],
    "idomsfirst": ["iDomsFirst"],
    "idomslast": ["iDomsLast"],
    "idomsonly": ["iDomsOnly"],
    "idomsnumber": ["iDomsNumber", "iDomsNum", "idomsnum"],
    "idomsmod": ["iDomsMod"],
    "idomsviatrace": ["iDomsViaTrace"],
    "doms": ["Dominates", "dominates", "Doms"],
    "precedes": ["Precedes", "Pres", "pres", "Prec", "prec"],
    "iprecedes": ["iPrecedes", "iPres", "ipres", "iPrec", "iprec"],
    "sprec": ["sPrecedes", "sprecedes", "sPrec"],
    "isprec": ["isPrecedes", "isprecedes", "isPrec"],
    "hassister": ["HasSister", "hasSister"],
    "sameindex": ["SameIndex", "sameIndex"],
    "ccommands": ["CCommands", "cCommands"],
    "haslabel": ["HasLabel", "hasLabel"],
    "idomsempty": ["iDomsEmpty"],
    "idomsleaf": ["iDomsLeaf"],
    "idomslemma": ["iDomsLemma"],
    "domswords": ["DomsWords", "domsWords"],
    "domswords<": ["DomsWords<", "domsWords<"],
    "domswords>": ["DomsWords>", "domsWords>"],
    "idomstotal": ["iDomsTotal"],
    "idomstotal<": ["iDomsTotal<"],
    "idomstotal>": ["iDomsTotal>"],
    "exists": ["Exists"],
    "inid": ["InID", "inID"],
    "labelexists": ["LabelExists", "labelExists"],
    "wordexists": ["WordExists", "wordExists"],
    "lemmaexists": ["LemmaExists", "lemmaExists"],
    "stringexists": ["StringExists", "stringExists"],
    "lemmastringexists": ["LemmaStringExists", "lemmaStringExists"],
    "near": ["Near"],
    "lemmanear": ["LemmaNear", "lemmaNear"],
    "domsstring": ["DomsString", "domsString"],
    "domslemmastring": ["DomsLemmaString", "domsLemmaString"],
    "spansstring": ["SpansString", "spansString"],
    "spanslemmastring": ["SpansLemmaString", "spansLemmaString"],
    "domslowest": ["DomsLowest", "domsLowest"],
    "domslocal": ["DomsLocal", "domsLocal"],
    "hasindex": ["HasIndex", "hasIndex"],
    "domswordslocal": ["DomsWordsLocal", "domsWordsLocal"],
    "domswordslocal<": ["DomsWordsLocal<", "domsWordsLocal<"],
    "domswordslocal>": ["DomsWordsLocal>", "domsWordsLocal>"],
    "domsstringlowest": ["DomsStringLowest", "domsStringLowest"],
    "domslemmastringlowest": ["DomsLemmaStringLowest", "domsLemmaStringLowest"],
}
CANONICAL = {alias: name for name, aliases in ALIASES.items() for alias in aliases}
# Former names ("lowest" says what the relations
# find, and "closest" was too near domslocal, which means something else).
# They still work, with a notice under the query box; not listed among the
# aliases. Could later become an error that names the new one.
def _nearest_relation(op: str) -> str:
    """': did you mean 'idoms'?' for a misspelled relation ('idom', 'iDom',
    'prcedes'), or ''. Aliases count, but the name suggested is the
    canonical one."""
    import difflib
    names = {r: r for r in BINARY | UNARY}
    names.update({alias.lower(): r for r, aliases in ALIASES.items() for alias in aliases})
    close = difflib.get_close_matches(op.lower(), list(names), n=1, cutoff=0.75)
    return f": did you mean '{names[close[0]]}'?" if close else ""


RENAMED = {old: new for new, olds in {
    "domslowest": ["domsclosest", "DomsClosest", "domsClosest"],
    "domsstringlowest": ["domsstringclosest", "DomsStringClosest", "domsStringClosest"],
    "domslemmastringlowest": ["domslemmastringclosest", "DomsLemmaStringClosest", "domsLemmaStringClosest"],
}.items() for old in olds}
CANONICAL.update(RENAMED)
# CorpusSearch functions that PaCQL does not have: a clear error instead of
# "unknown relation" (DomsT, iDomsT: in its parser, not its manual)
# CorpusSearch's neighborhood counts traces and the halves of a split
# word as steps and takes labels; near is PaCQL's own
CS_NEAR = {"neighborhood", "Neighborhood", "neighbourhood"}
CS_ONLY = {"IsRoot": "IsRoot", "isRoot": "IsRoot", "isroot": "IsRoot",
           "Column": "Column", "column": "Column", "Col": "Column", "col": "Column",
           "DomsT": "DomsT", "iDomsT": "iDomsT"}


def canonical(op: str) -> str:
    """The canonical name of a relation as typed ('!' kept): '!iDoms' -> '!idoms'."""
    neg = op.startswith("!")
    name = CANONICAL.get(op[1:] if neg else op)
    return ("!" + name if neg else name) if name else op
# each combination of coding values is a separate search; 4 variables with
# 4 values each is 256
MAX_COMBINATIONS = 512


class PacqlError(ValueError):
    def __init__(self, message, line=None):
        super().__init__(f"line {line}: {message}" if line else message)
        self.line = line


def starred(alt: str) -> str:
    """'T' -> '*T*', 'T-3' -> '*T*-3' ('T=3' -> '*T*=3'); anything else as it is."""
    m = re.fullmatch(r"([^\W\d_]+)([-=]\d+)?", alt)
    return f"*{m[1]}*{m[2] or ''}" if m else alt


def empty_category_regex(spec: str) -> str:
    """The regular expression for 'A idomsempty SPEC': SPEC is written as it
    stands in the corpus, not as a regular expression ('*T*', '*ICH*',
    '*pro*', '0'); several are separated by '|'. Without an index it also
    matches the empty category with one ('*T*' matches '*T*-3'); with one
    ('*T*-3') only that. The stars may be left out: an alternative of
    letters only ('T', 'ICH', 'pro', or 'T-3' with an index) stands for the
    same between stars ('*T*', '*ICH*', '*pro*', '*T*-3'); '0' and '*'
    are written as they are. Quotes as for a word, single quotes ignoring
    case ('PRO' also finds *pro*); backslashes are dropped, so CorpusSearch's
    '\\*T*' and '\\*ICH\\*' work."""
    spec, quote = quoted(spec)
    # '!T': an empty category of another kind
    negated = len(spec) > 1 and spec[0] == "!"
    spec = spec[1:] if negated else spec
    spec = spec.replace("\\", "")
    alts = []
    for alt in spec.split("|"):
        if not alt:
            raise PacqlError(f"idomsempty: empty alternative in {spec!r}")
        alt = starred(alt)
        # the index may follow '-' or '=' (gapping, '*=1'), as CorpusSearch reads it
        m = re.search(r"([-=]?)[-=](\d+)$", alt)
        if m and (m.group(1) or index_value(m.group(2)) is None):
            raise PacqlError(f"idomsempty: {alt!r} has no index as a corpus writes one: an index is "
                             "1, 2, 3, ... or 0, 00, 000, ..., never negative, and only 0s may start with 0")
        alts.append(re.escape(alt) if m else re.escape(alt) + r"(?:[-=]\d+)?")
    rx = "|".join(alts)
    if negated:     # an empty category ('0', or a terminal starting with '*') that is not one of these
        rx = f"(?!(?:{rx})$)(?:0(?:[-=]\\d+)?|\\*.*)"
    return f"(?i:{rx})" if quote == "'" else rx


@dataclass(frozen=True)
class Dialect:
    """Switches between 2015 behavior and fixed behavior.

    legacy=True reproduces treebankstudio.org exactly where feasible; it is
    what the reference tests use. Defaults are the fixed behavior."""
    legacy: bool = False

    @property
    def define_substring(self):      # Q4
        return self.legacy

    @property
    def loose_alternation(self):     # Q2
        return self.legacy

    @property
    def leaf_prefix_match(self):     # Q3
        return self.legacy

    @property
    def legacy_precedes(self):       # B1
        return self.legacy

    @property
    def leaf_needs_lemma(self):      # Q5
        return self.legacy

    @property
    def legacy_words(self):          # Q6, Q9, Q10: 2015 word counts and texts
        return self.legacy

    @property
    def otherwise_values(self):      # S5: empty coding block = everything else
        return not self.legacy

    @property
    def first_define_only(self):
        return self.legacy

    @property
    def skip_ignored(self):          # Q7: CorpusSearch-style ignore_nodes
        return not self.legacy

    @property
    def node_prefixes(self):         # [1]NP, [2]NP: two nodes, pattern NP
        return not self.legacy

    @property
    def names_by_section(self):      # different names, different nodes: within a section (views)
        return not self.legacy

    @property
    def negation_distinct(self):     # 'A !rel B', B new: not a node already named
        return not self.legacy

    @property
    def quoted_words(self):          # 'lord' wordexists: case ignored
        return not self.legacy

    @property
    def label_negation(self):        # !PRO.*: a label that does not match
        return not self.legacy

    @property
    def word_negation(self):         # !hann: a word that does not match
        return not self.legacy


# CorpusSearch-style prefix index: [1]NP and [2]NP are different nodes that
# are both matched with the pattern NP. Only [digits] at the start of a name.
NODE_PREFIX = re.compile(r"^\[(\d+)\](.+)$")


def label_pattern(name: str, dialect: "Dialect") -> str:
    """The label pattern of a node name: the name without a [n] prefix.
    A '!' (a label that does not match) may stand before the prefix, as in
    CorpusSearch ('![1]PRO.*'), or after it ('[1]!PRO.*')."""
    if dialect.node_prefixes:
        neg = "!" if dialect.label_negation and name.startswith("!") else ""
        m = NODE_PREFIX.match(name[len(neg):])
        if m:
            return neg + m.group(2)
    return name


# The single-word relations (idomsleaf, idomslemma, wordexists, lemmaexists)
# take their word bare, in double quotes (the same: "Lord" is Lord) or in
# single quotes (case ignored: 'lord' matches Lord, lord and LORD). Only
# the first and last character are the quotes, and only if they are the
# same; so a lone ' or " is a word, as before.
QUOTES = "'\""
WORD_RELATIONS = {"idomsleaf", "idomslemma"}
WORD_EXISTS = {"wordexists", "lemmaexists"}


def quoted(text: str) -> tuple[str, str]:
    """(the text inside the quotes, the quote character); ("text", "") if
    the text is not in quotes."""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in QUOTES:
        return text[1:-1], text[0]
    return text, ""


def word_pattern(text: str, dialect: "Dialect") -> tuple[str, bool]:
    """(the pattern, whether case is ignored) of a word as written in
    idomsleaf, idomslemma, wordexists or lemmaexists. In the 2015
    dialect quotes are characters of the word, as they were then."""
    if not dialect.quoted_words:
        return text, False
    bang_outside_quotes(text)
    inner, q = quoted(text)
    return inner, q == "'"


def negated_word(pattern: str, dialect: "Dialect") -> tuple[bool, str]:
    """(negated, the pattern without '!') of a word pattern: '!w' is a word
    that does not match w, as '!X' is a label that
    does not match X. A lone '!' is the exclamation mark, and '\\!' a '!'
    at the start of a word. Inside quotes: "'!hann'", "'í !gær'". The node
    must have a word (or lemma) for '!w' to hold. Not in the 2015 dialect."""
    if dialect.word_negation and len(pattern) > 1 and pattern[0] == "!":
        return True, pattern[1:]
    return False, pattern


DOUBLE_BANG = re.compile(r"^[@'\"]*(?:\[\d+\])?(!!+)(\S+)")


def _no_double_bang(line: str, n: int):
    """'!!PRO.*', '!!idoms', '!!hann': one '!' negates; a second one used
    to be read silently as a character of the pattern ('a label other than
    the literal !PRO.*', i.e. any label) or dropped. A
    lone '!!' is left alone (a word other than '!')."""
    for token in line.split():
        m = DOUBLE_BANG.match(token)
        if m and m.group(2).strip("'\"!"):
            rest = m.group(2).rstrip("'\"")
            if canonical(rest) in BINARY | UNARY | EXISTS:
                raise PacqlError(f"'{token}': one '!' negates a relation: write '!{rest}'", n)
            raise PacqlError(f"'{token}': one '!' negates, so write '!{rest}'; for a word or label "
                             f"that starts with '!', write '\\!' (e.g. '!\\!{rest}' for one that "
                             f"is not '!{rest}')", n)


def bang_outside_quotes(text: str, n=None):
    """'!' before a quoted word belongs inside the quotes."""
    if len(text) > 2 and text[0] == "!" and text[1] in QUOTES:
        q = text[1]
        raise PacqlError(f"'!' goes inside the quotes, before the word it negates: "
                         f"{q}!{text[2:-1] if text.endswith(q) else text[2:]}{q}, got {text}", n)


LEGACY = Dialect(legacy=True)
DEFAULT = Dialect()


@dataclass
class Expr:
    op: str
    a: str
    b: str
    negated: bool = False
    line: int | None = None
    n: int | None = None           # idomsnumber: the position (1 = first)
    via: str | None = None         # idomsmod: label pattern of the nodes in between;
                                   # idomsviatrace: the kind of trace (*ICH*, ICH, T|ICH)
    nocase: bool = False           # string relations: in single quotes, case ignored
    # a stringexists line that is not the query's first line: the tree has
    # the words; no node is bound (so none has to differ from the others).
    # Also every inid line
    tree_only: bool = False
    # the labelexists line added for a node marked with '@' (_anchor_first),
    # not written: the node's pattern is judged as in the line it came from
    marked: bool = field(default=False, compare=False)


def string_text(e: Expr) -> str:
    """The words of a string relation as written: in its quotes."""
    q = "'" if e.nocase else '"'
    return f"{q}{e.b}{q}"


def binds(e: Expr) -> bool:
    """Whether a line binds its node names: a positive relation, or a
    positive exists line (which binds its one node)."""
    return not e.negated and not e.tree_only and (e.op in BINARY or e.op in EXISTS)


def bound_names(exprs) -> list[str]:
    """The node names that the lines bind, in the order they first appear."""
    names: list[str] = []
    for e in exprs:
        if binds(e):
            for x in ((e.a, e.b) if e.op in BINARY else (e.a,)):
                if x not in names:
                    names.append(x)
    return names


@dataclass
class Subquery:
    """One combination of coding values: main + one block per variable."""
    codes: dict[str, str]           # variable -> value, in variable order
    exprs: list[Expr]
    # name -> how its node is found ("wordexists" etc.), from the positive
    # exists lines of the whole query; names not here match labels
    kinds: dict[str, str] = field(default_factory=dict)
    # the none: blocks (Query.none), the same in every combination, and the
    # main section's names: the nodes a block's new nodes must differ from
    none: list[list[Expr]] = field(default_factory=list)
    main_names: set[str] = field(default_factory=set)
    # the lines by section: the main section, then the value of each variable.
    # Empty (the 2015 dialect): all lines are one section
    sections: list[list[Expr]] = field(default_factory=list)

    def views(self) -> list[tuple[set[str], list[Expr]]] | None:
        """For each section, the nodes it sees and its lines. A section sees
        the main section's nodes and those its own lines name. Different
        names are different nodes when some section sees both (apart); the
        nodes that two coding variables add may be one node, so that each
        variable is about the main section's nodes, whatever the others say.
        None: every node is seen everywhere."""
        if not self.sections:
            return None
        bound = set(bound_names(self.exprs))

        def named(lines):
            return {n for e in lines for n in _line_names(e)} & bound
        main = named(self.sections[0]) | (self.main_names & bound)
        return [(main | named(lines), lines) for lines in self.sections]


def apart(views, x: str, y: str) -> bool:
    """Whether two names must be different nodes (Subquery.views)."""
    return views is None or any(x in seen and y in seen for seen, _ in views)


@dataclass
class Query:
    text: str
    subqueries: list[Subquery]
    coding: list[str]               # coding variable names, in order
    # label/nodewords/nodestring/lemmastring/firstwordposition/lastwordposition -> node
    # names; wordsbetween -> names a pair at a time (A1, B1, A2, B2, ...)
    node_meta: dict[str, list[str]] = field(default_factory=dict)
    tree_meta: list[str] = field(default_factory=list)             # treewords, treeid, id
    text_meta: list[str] = field(default_factory=list)             # text attributes, in order written
    # column names chosen in meta: ('node objectwords:nodewords X', 'text
    # date:year'): key -> name. Keys: ('node', kind, i)
    # for the i-th node of a kind (the i-th pair for wordsbetween), ('text',
    # attribute), ('tree', 'treewords'), ('tree', 'id'). meta_lines: key -> line, for every
    # meta column, named or not
    meta_names: dict[tuple, str] = field(default_factory=dict)
    meta_lines: dict[tuple, int] = field(default_factory=dict)
    coding_lines: dict[str, int] = field(default_factory=dict)     # coding variable -> first header line
    # where: (attribute, pattern, negated, line): search only matching trees;
    # for a tree line ('tree id ...') (('tree', 'id'), TreePattern, negated, line)
    where: list[tuple] = field(default_factory=list)
    # the tree patterns of logic lines: (TreePattern, line)
    logic_trees: list[tuple] = field(default_factory=list)
    # either:/or: groups, as coding variables without output ("|or1", ...);
    # their values are "1", "2", ... in the order written
    hidden: list[str] = field(default_factory=list)
    # the parts the subqueries are made of: the main section, and the lines
    # of each coding value (empty for an "otherwise" value)
    main: list[Expr] = field(default_factory=list)
    values: dict[str, list[str]] = field(default_factory=dict)     # variable -> values, in order
    blocks: dict[tuple[str, str], list[Expr]] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)            # as Subquery.kinds
    # names found by their conditions alone, in a main section without
    # relations ('N.* idomslemma maður'); also in kinds, as labelexists
    implicit: set[str] = field(default_factory=set)
    # define: (name, replacement, line), for the notices (engine.query_notes)
    defines: list[tuple[str, str, int]] = field(default_factory=list)
    # defined words left as written, outside label slots: (word, line)
    define_skipped: list[tuple[str, int]] = field(default_factory=list)
    # logic variables ('?x:y', logic.py), in order; the output columns
    # (coding variables, then logic variables); whether a logic variable
    # uses a text attribute (then worked out per result, not per
    # combination); notices about values that can never hold
    logic: list = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    logic_text: bool = False
    logic_notes: list[str] = field(default_factory=list)
    # former relation names in the query (RENAMED): one notice each
    rename_notes: list[str] = field(default_factory=list)
    # definitions files (define: FILE) and definitions given twice: notices,
    # and the files read
    define_notes: list[str] = field(default_factory=list)
    define_files: list[str] = field(default_factory=list)
    # filters ('?!:' sections, logic.Filter): a result is
    # removed when all the lines of one of them hold for its values. The
    # combinations whose results the filters without text attributes remove
    # (the engine drops them in SQL); whether a filter uses a text attribute
    # (those are tested per result after the search)
    filters: list = field(default_factory=list)
    dropped: set[int] = field(default_factory=set)
    filter_text: bool = False
    # none: blocks: for each, there is
    # no way to choose its new nodes so that all its lines hold; names of the
    # main section mean the same nodes there
    none: list[list[Expr]] = field(default_factory=list)

    @property
    def anchor(self) -> str:
        return self.subqueries[0].exprs[0].a


def normalize(query: str) -> str:
    """What the web app did to every query before running it."""
    return "\n".join(line.strip() for line in query.splitlines()).strip()


def parse(query: str, dialect: Dialect = DEFAULT, text_attributes=(), text_key: str | None = None,
          define_files=None) -> Query:
    """``text_key``: the corpus's text id attribute (a column of every table
    outside the 2015 dialect), if known. ``define_files``: how 'define: FILE'
    reads a definitions file, a function FILE -> (text, name shown in
    messages), e.g. ``local_definitions(folder)``; None (the website): no
    files."""
    text = normalize(query)
    defined: list[tuple[str, str, int]] = []
    skipped: list[tuple[str, int]] = []
    file_notes: list[str] = []
    files_read: list[str] = []
    sections = _sections(text, dialect, defined, skipped, define_files, file_notes, files_read)
    if not sections:
        raise PacqlError("empty query")
    if not dialect.legacy:
        for k, sec in enumerate(sections):
            for line, n in (sec if k == 0 else sec[1:]):
                _no_double_bang(line, n)

    main = [_expr(l, n) for l, n in sections[0]]
    anchor = None if dialect.legacy else _take_anchor(main)
    # inid lines name no node, so they can stand anywhere, also first: they
    # are read after the lines that find the nodes
    tree_ids = [e for e in main if e.op in TREE_ID]
    main = [e for e in main if e.op not in TREE_ID]
    if tree_ids and all(e.op in EXISTS and e.negated for e in main):
        # nothing names a node: the results are the trees themselves
        main.insert(0, Expr("labelexists", TREE_NODE, TREE_NODE, False, tree_ids[0].line))
    implicit: list[str] = []
    if not any(binds(e) for e in main) and not dialect.legacy:
        # only conditions ('N.* idomslemma maður'): each finds its node, as
        # an exists line would. Not when
        # the section has a relation: then a condition on a name no relation
        # binds is a mistake (a typo), and _check says so.
        for e in main:
            if e.op in UNARY and e.a not in implicit:
                implicit.append(e.a)
        if anchor is not None:                 # '@': its node is found first
            implicit.remove(anchor[0])
            implicit.insert(0, anchor[0])
        main = [Expr("labelexists", x, x, False, next(e.line for e in main if e.a == x))
                for x in implicit] + main
    elif anchor is not None:
        main = _anchor_first(main, *anchor)
    if not any(binds(e) for e in main):
        if dialect.legacy:
            raise PacqlError("the main section needs at least one two-node relation such as idoms "
                             "(or an exists line such as 'IP-INF exists')", sections[0][0][1])
        # the terms of the documentation: two-node
        # relation, one-node relation, exists line, word lookup
        raise PacqlError("the main section needs at least one two-node relation such as idoms, an exists "
                         "line such as 'IP-INF exists' or a one-node relation such as "
                         "'N.* idomslemma maður' (a negated line names no node to search for)",
                         sections[0][0][1])
    if main[0].op in EXISTS and main[0].negated:
        raise PacqlError(f"the first line names the anchor, the node each result is about; "
                         f"'{main[0].a} !{main[0].op}' names no node, so it cannot come first",
                         main[0].line)
    main += tree_ids

    variations: dict[str, list[str]] = {}
    blocks: dict[tuple[str, str], list[Expr]] = {}
    empty_value_line: dict[tuple[str, str], int] = {}
    q = Query(text=text, subqueries=[], coding=[], implicit=set(implicit), defines=defined,
              define_skipped=skipped, define_notes=file_notes, define_files=files_read)
    seen_old = set()
    for n, line in enumerate(text.split("\n"), 1):
        if line.lstrip().startswith("#"):
            continue
        for w in line.split():
            old = w.lstrip("!")
            if old in RENAMED and old not in seen_old:
                seen_old.add(old)
                q.rename_notes.append(f"{old} (line {n}) is now called {RENAMED[old]}. The old name "
                                      "still works for now, but will stop working later.")
    group = None             # the either:/or: group being read
    last_either_line = None
    # none: blocks come right after the main section: a block sees only the
    # main section's nodes, and its place shows it. The first other section (header, line), once seen:
    other_seen = None
    logic_sections = []         # ('?x:y', header line, body), in order

    for sec in sections[1:]:
        (header, hline), body = sec[0], sec[1:]
        if header == "none:" and other_seen is not None and not dialect.legacy:
            raise PacqlError(f"a none: block comes right after the main section (or after another none: "
                             f"block), before '{other_seen[0]}' (line {other_seen[1]}): it applies to the "
                             "main section only", hline)
        if header != "none:" and other_seen is None:
            other_seen = (header, hline)
        if header in ("either:", "or:"):
            if header == "or:" and group is None:
                raise PacqlError("'or:' needs an 'either:' section before it", hline)
            if not body:
                raise PacqlError(f"{header!r} has no lines under it", hline)
            if header == "either:":
                if group is not None and len(variations[group]) < 2:
                    raise PacqlError("'either:' needs at least one 'or:' section after it", last_either_line)
                group = f"|or{len(q.hidden) + 1}"      # "|" cannot appear in a coding name
                q.hidden.append(group)
                variations[group] = []
                last_either_line = hline
            value = str(len(variations[group]) + 1)
            variations[group].append(value)
            blocks[(group, value)] = [_expr_no_anchor(l, n, f"an {header[:-1]} section", dialect)
                                      for l, n in body]
            continue
        if group is not None and len(variations[group]) < 2:
            raise PacqlError("'either:' needs at least one 'or:' section after it", last_either_line)
        group = None
        if header == "meta:":
            _meta(body, q, text_attributes, dialect, text_key)
            continue
        if header == "none:":
            if dialect.legacy:
                raise PacqlError("none: is not in the 2015 dialect", hline)
            if not body:
                raise PacqlError("'none:' has no lines under it", hline)
            q.none.append([_expr_no_anchor(l, n, "a none: block", dialect) for l, n in body])
            continue
        if header == "where:":
            _where(body, q, text_attributes, hline, dialect)
            continue
        if header.startswith("?"):            # a logic variable, read once all coding is known
            if dialect.legacy:
                raise PacqlError("logic variables ('?x:y') are not in the 2015 dialect", hline)
            logic_sections.append((header, hline, body))
            continue
        if not body and not dialect.otherwise_values:
            raise PacqlError(f"section {header!r} has no lines under it", hline)
        chunks = [c for c in header.split(":") if c]
        if len(chunks) != 2:
            raise PacqlError(f"expected a coding header like 'ov:1', got {header!r}", hline)
        var, value = chunks
        if var in ("meta", "text") or var.startswith("text."):
            raise PacqlError(f"'{var}' cannot be used as a coding variable", hline)
        if not dialect.legacy:
            check_variable(var, value, hline, "a coding variable")
        if var not in variations:
            variations[var] = []
            q.coding.append(var)
            q.coding_lines[var] = hline
        if value not in variations[var]:
            variations[var].append(value)
        elif not body or not blocks[(var, value)]:
            raise PacqlError(f"{header!r} appears twice and one of them has no lines; "
                             "an empty value is the 'otherwise' case and must stand alone", hline)
        blocks.setdefault((var, value), []).extend(_expr_no_anchor(l, n, "a coding value", dialect)
                                                   for l, n in body)
        if not body:
            empty_value_line[(var, value)] = hline

    # An empty value ("otherwise") matches every anchor not matched by an
    # earlier value of the same variable, so it must come last.
    for (var, value), line in empty_value_line.items():
        if variations[var][-1] != value:
            raise PacqlError(f"'{var}:{value}' has no lines, so it catches everything not matched "
                             f"so far; put it after the other values of '{var}'", line)

    if group is not None and len(variations[group]) < 2:
        raise PacqlError("'either:' needs at least one 'or:' section after it", last_either_line)

    # either:/or: groups come last, so that for the coding variables the first
    # value that holds with any alternative still wins
    all_vars = q.coding + q.hidden
    n_combos = 1
    for v in all_vars:
        n_combos *= len(variations[v])
    if n_combos > MAX_COMBINATIONS:
        raise PacqlError(f"the coding and either:/or: sections make {n_combos:,} combinations to search; "
                         f"at most {MAX_COMBINATIONS:,} are allowed (use fewer variables or values)")
    combos = product(*[[(v, val) for val in variations[v]] for v in all_vars])
    for combo in combos:
        exprs = list(main)
        for key in combo:
            exprs.extend(blocks[key])
        q.subqueries.append(Subquery(codes={v: val for v, val in combo if v not in q.hidden}, exprs=exprs,
                                     sections=[list(main)] + [list(blocks[key]) for key in combo]
                                     if dialect.names_by_section else []))
    if not q.subqueries:
        q.subqueries.append(Subquery(codes={}, exprs=list(main)))
    q.main, q.values = list(main), {v: list(variations[v]) for v in all_vars}
    q.blocks = {k: list(v) for k, v in blocks.items()}
    for var in all_vars:
        for val in q.values[var]:
            q.blocks.setdefault((var, val), [])
    _logic(q, logic_sections, text_attributes)

    nones = [e for block in q.none for e in block]
    if dialect.legacy:
        for e in main + [e for exprs in q.blocks.values() for e in exprs]:
            if e.op in STRING or e.op in LOWEST or e.op in STRING_EXISTS or e.op in LOCAL or e.op in NOARG \
                    or e.op in TREE_ID:
                raise PacqlError(f"{e.op} is not in the 2015 dialect", e.line)
    # a stringexists line names no node that other lines can use; as the
    # first line it finds the anchor, elsewhere it says the tree has the words
    # (bound as a node, it would have to differ from the other nodes, and
    # 'IP-MAT idoms VBD' + "'dag gær' stringexists" would miss the trees
    # where the IP-MAT is the lowest node with the words)
    for e in main[1:] + [e for exprs in q.blocks.values() for e in exprs] + nones:
        if e.op in STRING_EXISTS and not e.negated:
            e.tree_only = True
    # how each name's node is found: the same everywhere in the query
    for e in main + [e for exprs in q.blocks.values() for e in exprs] + nones:
        if e.op in EXISTS and not e.negated and not e.tree_only:
            if q.kinds.setdefault(e.a, e.op) != e.op:
                raise PacqlError(f"{e.a!r} has both '{q.kinds[e.a]}' and '{e.op}'; one name is one "
                                 "node, found one way (use [1]name and [2]name for two nodes)", e.line)
    if dialect.quoted_words:
        every = main + [e for exprs in q.blocks.values() for e in exprs] + nones
        phrases = {e.a: e.op for e in every if e.op in STRING_EXISTS}
        for e in every:
            _check_quotes(e, q.kinds, dialect, phrases)
    for sq in q.subqueries:
        sq.kinds = q.kinds
        sq.none = q.none
        sq.main_names = set(bound_names(q.main))
        _check(sq)
    _check_none(q)
    if not dialect.legacy:
        _check_parents(q, dialect)
        _check_columns(q, text_key)
    return q


def _line_names(e: Expr) -> list[str]:
    """The node names a line mentions (a negated exists line and a
    stringexists filter: none; a relation: both, the second also when
    negated, where it may be only a pattern)."""
    if e.op in EXISTS:
        return [] if e.negated or e.tree_only else [e.a]
    return [e.a, e.b] if e.op in BINARY else [e.a]


def another_name(name: str) -> str:
    """A name with the same pattern for another node: [1]NP for NP, [2]NP for
    [1]NP. '!' stays first."""
    neg = "!" if name.startswith("!") else ""
    m = NODE_PREFIX.match(name[len(neg):])
    return f"{neg}[{int(m.group(1)) + 1}]{m.group(2)}" if m else f"{neg}[1]{name[len(neg):]}"


def _check_parents(q: Query, dialect: Dialect):
    """One name is one node in every section, and a node has one parent. So
    'NP-SBJ idoms PRO' in one variable and 'NP-OB1 idoms PRO' in another
    never hold together, and a clause with two pronouns would get the
    second variable's next value without a word. An error, when no value of
    the one that names the node can hold with one of the other. Parents are
    surely two nodes if one of them is the main section's."""
    main = set(bound_names(q.main))
    parents = {}                    # (variable, value) -> new name -> (its parent, line)
    for key, exprs in q.blocks.items():
        found = parents[key] = {}
        for e in exprs:
            if e.op in PARENT_OPS and not e.negated and e.b not in main:
                found.setdefault(e.b, (e.a, e))
    groups = q.coding + q.hidden
    named = {}                      # variable -> new name -> that, for each value with the name
    for v in groups:
        named[v] = {}
        for val in q.values[v]:
            for name in set(bound_names(q.blocks[(v, val)])) - main:
                named[v].setdefault(name, []).append(parents[(v, val)].get(name))
    for i, w in enumerate(groups):
        for v in groups[:i]:
            first, second = named[v], named[w]
            for name in sorted(first.keys() & second.keys()):
                pairs = [(a, b) for a in first[name] for b in second[name]]
                if all(a and b and a[0] != b[0] and {a[0], b[0]} & main for a, b in pairs):
                    one, two = sorted((pairs[0][0][1], pairs[0][1][1]), key=lambda x: x.line or 0)
                    plain = label_pattern(name, dialect)
                    raise PacqlError(
                        f"'{name}' is one node wherever the query names it, and a node has one parent, so "
                        f"'{one.a} {one.op} {name}' (line {one.line}) and '{two.a} {two.op} {name}' (line "
                        f"{two.line}) never hold together. For two nodes, give them two names: "
                        f"[1]{plain} and [2]{plain}, each in every line about it", two.line)


def _check_none(q: Query):
    """The rules of none: blocks: names of the main
    section are its nodes; a block's other names are nodes of its own, also
    when a coding value or an either:/or: alternative uses the same name (a
    block says what is not there, so its nodes cannot be ones found
    elsewhere). Such a name must be tied to the main section by the block's
    own lines: without that, 'NP-OB1 idoms PRO.*' would rule out any such
    node in the tree where the object that a coding value finds was
    probably meant. A block's nodes are not results, so meta: cannot list
    them; conditions and negations need a node bound in the main section or
    in the block."""
    if not q.none:
        return
    main = set(bound_names(q.main))
    coding = {n for exprs in q.blocks.values() for n in bound_names(exprs)} - main
    listed = {n for names in q.node_meta.values() for n in names}
    for block in q.none:
        bound = main | set(bound_names(block))
        tied, more = set(main), True
        while more:
            more = False
            for e in block:
                if e.op in BINARY and (e.a in tied) != (e.b in tied):
                    tied |= {e.a, e.b}
                    more = True
        for e in block:
            for name in _line_names(e):
                if name in coding and name not in tied:
                    anchor = next(n for n in bound_names(q.main))
                    tie = f" (e.g. '{anchor} idoms {name}')" if anchor != TREE_NODE else ""
                    raise PacqlError(f"{name!r} in a none: block is also a node of a coding value or an "
                                     "either:/or: alternative, but a none: block has nodes of its own, and no "
                                     "line of this one ties it to the main section: it would be any such node "
                                     f"in the tree. Add a line that ties it{tie}, or write "
                                     f"{another_name(name)} here if any such node is meant", e.line)
            if e.op in EXISTS:
                continue
            if (e.op in UNARY or e.negated) and e.a not in bound:
                raise PacqlError(f"{e.a!r} in a none: block does not appear in any two-node relation or "
                                 "exists line of the main section or the block, so there is no node "
                                 "to test", e.line)
        for name in (set(bound_names(block)) - main - coding) & listed:
            raise PacqlError(f"{name!r} is a node of a none: block, which does not exist in the "
                             "results, so meta: cannot list it", None)


def _check_quotes(e: Expr, kinds, dialect: Dialect, phrases=None):
    """Quotes mark a word: in idomsleaf and idomslemma, and in the name of
    a wordexists or lemmaexists line. A name in quotes anywhere else would
    be a label pattern, which no label matches; say so."""
    words = []
    if e.op in WORD_RELATIONS:
        words.append(e.b)
    elif e.op in WORD_EXISTS:
        words.append(label_pattern(e.a, dialect))
    for w in words:
        inner, q = quoted(w)
        if q and not inner:
            raise PacqlError(f"no word between the quotes in {w!r}", e.line)
    if e.op in WORD_EXISTS or e.op in STRING_EXISTS or e.op in TREE_ID:
        return
    names = [e.a, e.b] if e.op in BINARY else [e.a]
    if e.op == "haslabel":
        names.append(e.b)
    for name in names:
        if name in (phrases or {}) and phrases[name] in NEAR:
            raise PacqlError(f"'{name}' is a {phrases[name]} line, which other lines cannot refer to",
                             e.line)
        if name in (phrases or {}):
            op = phrases[name]
            string = "domslemmastring" if op == "lemmastringexists" else "domsstring"
            raise PacqlError(f"{name} is the phrase of a {op} line, which other lines cannot refer "
                             f"to; for a node with these words use {string}: 'NP {string} {name}'", e.line)
        if kinds.get(name) in WORD_EXISTS:
            continue          # found by its word: "'lord' wordexists"
        inner, quote = quoted(label_pattern(name, dialect))
        if quote:
            if e.op == "exists":
                # exists matches labels and words
                bare = "" if quote == '"' else ", case matters"
                raise PacqlError(f"{name} is in quotes, which mark a word, but exists matches both "
                                 f"labels and words; for a word write '{name} wordexists', or leave out "
                                 f"the quotes: '{inner} exists' (a label or a word{bare})", e.line)
            if e.op == "labelexists":
                how = f"to find a node by its word, write '{name} wordexists'"
            else:
                how = (f"to find a node by its word, add the line '{name} wordexists', or test "
                       f"the node above it with idomsleaf ('N.* idomsleaf {name}')")
            raise PacqlError(f"{name} is in quotes, which mark a word, but here it stands for a "
                             f"label; {how}", e.line)


def _sections(text: str, dialect: Dialect, defined: list | None = None,
              skipped: list | None = None, define_files=None, notes: list | None = None,
              files_read: list | None = None) -> list[list[tuple[str, int]]]:
    """Split into sections of (line, line number); apply define:.
    ``defined`` collects the definitions (name, replacement, line),
    ``skipped`` the defined words left alone outside label slots;
    ``define_files``, ``notes``, ``files_read``: see parse()."""
    defined = [] if defined is None else defined
    skipped = [] if skipped is None else skipped
    notes = [] if notes is None else notes
    files_read = [] if files_read is None else files_read
    sections, cur = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):          # comment
            continue
        if line == "":
            if cur:
                sections.append(cur)
            cur = []
        else:
            cur.append((line, n))
    if cur:
        sections.append(cur)
    # a header ('none:', 'ov:1') is one word with ':' and starts a section,
    # after an empty line; a relation line has two words or more. Without the
    # empty line it was read as a line of the section above, with the error
    # "expected 'A relation B', got 'none:'"
    for sec in sections:
        for line, n in sec[1:]:
            if (len(line.split()) == 1 and ":" in line) or line.startswith("define: "):
                raise PacqlError(f"'{line.strip()}' starts a new section, so it needs an empty line "
                                 "before it", n)

    # every definition, in order: (name, replacement, query line, where it
    # was given: "line 4" or "mydefs.def line 7")
    given: list[tuple[str, str, int, str]] = []
    rest = []
    seen_define = False
    for sec in sections:
        head = sec[0][0]
        if head.startswith("define: ") and not dialect.legacy:
            # define: FILE, then (optionally) definitions of the query's own
            given.extend(_definitions_file(head[len("define: "):].strip(), sec[0][1], define_files, files_read))
            seen_define = True
        elif head.startswith("define: "):
            raise PacqlError("definitions files (define: FILE) are not in the 2015 dialect", sec[0][1])
        if (head == "define:" or head.startswith("define: ")) \
                and not (seen_define and dialect.first_define_only and head == "define:"):
            seen_define = True
            for line, n in sec[1:]:
                d = line.split()
                if len(d) == 2:
                    given.append((d[0], d[1], n, f"line {n}"))
                elif not dialect.legacy:      # 2015: silently ignored
                    raise PacqlError(f"a definition is 'name replacement', got {line!r}", n)
        else:
            rest.append(sec)
    sections = rest
    defs = _merge_definitions(given, notes, dialect)
    for name, replacement, n, _ in given:
        if [name, replacement] in defs:
            defined.append((name, replacement, n))
    for before, after in defs:
        if dialect.define_substring:
            sections = [[(l.replace(before, after), n) for l, n in s] for s in sections]
        else:
            # whole names only, and in headers only after the ':' is irrelevant:
            # names in coding headers ("ov:1") are never replaced
            # a whole name, possibly after a [n] prefix: [1]object
            # (also after a "!": '!object', a label that does not match)
            # (and after '@', the anchor mark: '@object')
            pat = re.compile(r"(?<![^\s\]!@])" + re.escape(before) + r"(?![^\s])")
            # only where a label pattern stands:
            # not words, lemmas, kinds, numbers, relation names, where: values
            sections = [[(l if _is_header(l) else _replace_labels(l, header, pat, after, before, skipped, n), n)
                         for l, n in s] for s, header in ((s, s[0][0] if _is_header(s[0][0]) else None)
                                                          for s in sections)]
    defined_names = {d[0] for d in defs}
    if not dialect.define_substring:
        for sec in sections:
            header = sec[0][0] if _is_header(sec[0][0]) else None
            if header in ("meta:", "where:") or (header or "").startswith("?"):
                continue
            for line, n in sec:
                words = line.split()
                if len(words) >= 2 and words[1] in defined_names and canonical(words[1]).lstrip("!") \
                        not in ALL_RELATIONS:
                    raise PacqlError(f"'{words[1]}' is defined, but a definition stands only for a label "
                                     "pattern; write the relation name itself", n)
    return sections


def _label_slots(words: list[str], header: str | None) -> set[int]:
    """The positions of a line's words where a label pattern stands, which
    define: replaces: node names; the labels of haslabel
    and of idomsmod's in-between; meta: node names. Not the words of a string
    relation, word lookup or idomsleaf/idomslemma/wordexists/lemmaexists, not
    kinds of empty categories, numbers, relation names or where: values."""
    if header == "where:" or (header or "").startswith("?"):     # where: values, logic lines
        return set()
    if header == "meta:":
        return set(range(2, len(words))) if len(words) > 2 and words[0] == "node" else set()
    if len(words) < 2:
        return set()
    rel = canonical(words[1]).lstrip("!")
    if rel in ("wordexists", "lemmaexists") or rel in STRING_EXISTS or rel in TREE_ID \
            or canonical(words[-1]).lstrip("!") in STRING_EXISTS:
        return set()
    if rel in BINARY:
        return {0, len(words) - 1} | ({2} if rel in VIA | LOCAL and len(words) == 4 else set())
    if rel in LOCAL_WORDS:
        return {0, 2} if len(words) == 4 else {0}
    if rel == "haslabel":
        return {0, 2}
    return {0}


def _replace_labels(line: str, header, pat, after: str, before: str, skipped: list, n: int) -> str:
    """One definition applied to the label slots of a line; a defined word
    elsewhere is left as written and noted in ``skipped`` (word, line)."""
    if near_split(line):
        return line
    parts = re.split(r"(\s+)", line)
    words = [p for p in parts if p and not p.isspace()]
    slots = _label_slots(words, header)
    k = -1
    out = []
    for p in parts:
        if p and not p.isspace():
            k += 1
            if pat.search(p):
                if k in slots:
                    p = pat.sub(lambda m: after, p)
                elif k != 1 or header in ("meta:", "where:"):
                    skipped.append((before, n))
        out.append(p)
    return "".join(out)


def local_definitions(folder) -> "callable":
    """For parse(define_files=...): 'define: FILE' reads FILE on this
    computer, relative to ``folder`` (the query file's folder) unless the
    path is absolute; '~' is the home folder."""
    from pathlib import Path
    base = Path(folder)

    def load(name: str) -> tuple[str, str]:
        path = Path(name).expanduser()
        if not path.is_absolute():
            path = base / path
        try:
            return path.read_text(encoding="utf-8-sig"), name
        except FileNotFoundError:
            raise PacqlError(f"definitions file {name!r} not found (looked for {path})") from None
        except (OSError, UnicodeDecodeError) as e:
            raise PacqlError(f"definitions file {name!r} could not be read: {e}") from None
    return load


def _definitions_file(name: str, line: int, define_files, files_read: list) -> list:
    """The definitions in a file named in 'define: FILE' (query line
    ``line``): one 'name replacement' per line, '#' comments (a whole line,
    or after a space), empty lines anywhere. Checked here, so that a
    mistake names the file and its line."""
    if not name:
        raise PacqlError("define: takes the definitions on the lines below it, or a definitions "
                         "file after it on the same line: 'define: mydefs.def'", line)
    if define_files is None:
        # the website reads no files (and does not mention local use yet)
        raise PacqlError(f"definitions files (define: {name}) cannot be used here; write the "
                         "definitions in the query instead, one per line under 'define:'", line)
    try:
        text, shown = define_files(name)
    except PacqlError as e:
        if e.line is None:              # point at the define: line of the query
            raise PacqlError(str(e), line) from None
        raise
    files_read.append(shown)
    out = []
    for k, raw in enumerate(text.splitlines(), 1):
        body = raw.strip()
        if body.startswith("#"):
            continue
        body = re.split(r"\s#", body, maxsplit=1)[0].strip()
        if not body:
            continue
        where = f"{shown} line {k}"
        d = body.split()
        if d[0].startswith("define:"):
            raise PacqlError(f"{where}: a definitions file cannot name another one ({body!r})", line)
        if d[0].endswith(":"):
            raise PacqlError(f"{where}: a definition is 'name replacement', without ':' "
                             f"(CorpusSearch's definitions files write 'name: pattern'), got {body!r}", line)
        if len(d) != 2:
            raise PacqlError(f"{where}: a definition is 'name replacement', got {body!r}", line)
        try:
            # only whether it compiles ('^' is a literal in labels, engine.literal_carets)
            re.compile(re.sub(r"^!", "", d[1]).replace("^", "\\^"))
        except re.error as e:
            raise PacqlError(f"{where}: {d[1]!r} is not a valid pattern: {e}", line) from None
        out.append((d[0], d[1], line, where))
    return out


def _merge_definitions(given: list, notes: list, dialect: Dialect) -> list[list[str]]:
    """One definition per name: a later one replaces an earlier one, so the
    query's own definitions win over a file's, with a notice when the two
    differ. The 2015 dialect keeps every definition, in
    order (the first one applied wins)."""
    if dialect.legacy:
        return [[name, rep] for name, rep, _, _ in given]
    final: dict[str, tuple[str, str]] = {}
    for name, rep, _, where in given:
        if name in final and final[name][0] != rep:
            notes.append(f"'{name}' is defined twice: as {final[name][0]} ({final[name][1]}) and as "
                         f"{rep} ({where}); the later one, {rep}, is used.")
        final[name] = (rep, where)
    return [[name, rep] for name, (rep, _) in final.items()]


def _is_header(line: str) -> bool:
    return line.endswith(":") or (len(line.split()) == 1 and ":" in line)


CS_KEYWORDS = {"AND", "OR", "NOT"}
CS_SETTING = re.compile(r"^(node|query|coding_query|print_indices|nodes_only|remove_nodes|add_to_ignore|"
                        r"ignore_nodes|print_complement|make_tag)\s*:", re.I)
CS_CALL = re.compile(r"\(\s*([^\s()]+)\s+(!?[^\s()]+)\s+([^\s()]+)\s*\)")


CS_INID = re.compile(r"\(\s*([^\s()]+)\s+(!?)[Ii]nID\s*\)")


def _cs_style(line: str) -> bool:
    """Does a line that PaCQL cannot read look like CorpusSearch's syntax:
    '(NP-SBJ iDoms PRO) AND (...)', or 'node: $ROOT' / 'query: ...'?"""
    s = line.strip()
    if CS_SETTING.match(s):
        return True
    if "(" not in s:
        return False
    tokens = re.findall(r"[^\s()]+", s)
    names = set(CANONICAL) | BINARY | UNARY | EXISTS | set(CS_ONLY)
    return any(t.lstrip("!") in names for t in tokens) and (
        s.startswith("(") or bool(CS_KEYWORDS & set(tokens)))


def _cs_hint(line: str) -> str:
    """The message for a CorpusSearch-style line, with the first relation in
    it rewritten as PaCQL if it is a simple one."""
    example = ""
    m = CS_INID.search(line)
    if m:
        example = f" (e.g. '{m[1].replace('*', '.*')} {m[2]}inid' for '{m[0]}')"
    for a, op, b in CS_CALL.findall(line):
        name = canonical(op)
        if name.lstrip("!") in BINARY and "\\" not in a + b:
            def pat(x):
                return re.sub(r"\*", ".*", x)
            example = f" (e.g. '{pat(a)} {name} {pat(b)}' for '({a} {op} {b})')"
            break
    return ("this looks like a CorpusSearch query. PaCQL has no parentheses, AND or 'query:': "
            f"write each relation on a line of its own, as 'A relation B'{example}; label patterns "
            "are regular expressions ('.*' where CorpusSearch has '*'). See \"Aliases and "
            "CorpusSearch\" in the documentation")


# "IP-MAT idoms @NP-SBJ": the marked name is the anchor instead of the first
# one. It means what "NP-SBJ labelexists" as the
# first line means, and is read as that: the parser moves the name's exists
# line to the front, or adds one, so nothing else about the query changes.
# '@' comes before the other prefixes: '@[1]NP', '@!PRO.*', '@[1]!PRO.*'.
ANCHOR_MISPLACED = re.compile(r"^(?:!?\[\d+\]!?|!)@")


def _name_slots(e: Expr) -> list[str]:
    """The fields of a line that hold node names (not values or words)."""
    if e.op in STRING_EXISTS or e.op in TREE_ID:
        return []
    if e.op in EXISTS:
        return ["a"]
    return ["a", "b"] if e.op in BINARY else ["a"]


def _marked(e: Expr) -> list[tuple[str, str]]:
    """(field, name) of the names on a line written with '@'; an '@' after
    another prefix is an error."""
    out = []
    for f in _name_slots(e):
        x = getattr(e, f)
        if ANCHOR_MISPLACED.match(x):
            fixed = "@" + x.replace("@", "", 1)
            raise PacqlError(f"'@' comes first, before [1] and !: '{fixed}', got '{x}'", e.line)
        if x.startswith("@"):
            out.append((f, x))
    if e.op in STRING_EXISTS and e.a.startswith("@"):
        raise PacqlError(f"a word lookup ({e.op}) finds a node but is not a name, so it cannot be "
                         f"marked as the anchor with '@'; put the word in quotes if '@' belongs to it",
                         e.line)
    if e.op in TREE_ID and e.a.startswith("@"):
        raise PacqlError(f"inid is about the tree's ID and names no node, so it cannot be marked as the "
                         f"anchor with '@', got '{e.a}'", e.line)
    return out


def _take_anchor(main: list[Expr]):
    """Remove '@' from the main section's names: (the marked name, its
    first line), or None if no name is marked."""
    anchor = None
    for e in main:
        for f, x in _marked(e):
            name = x[1:]
            if not name or name.startswith("@"):
                raise PacqlError(f"'@' marks a node name as the anchor, as in 'IP-MAT idoms @NP-SBJ'; "
                                 f"got '{x}'", e.line)
            if e.negated and e.op in EXISTS:
                raise PacqlError(f"'{x} !{e.op}' names no node, so it cannot be the anchor", e.line)
            if e.negated and f == "b":
                raise PacqlError(f"in a negated line the second node is only a pattern ('no such node'), "
                                 f"so it cannot be the anchor: '{x}'", e.line)
            if anchor is not None and anchor[0] != name:
                raise PacqlError(f"only one name can be the anchor: '@{anchor[0]}' and '{x}'", e.line)
            setattr(e, f, name)
            if e.op in EXISTS:
                e.b = name                    # an exists line's pattern is its name
            anchor = anchor or (name, e.line)
    return anchor


def _anchor_first(main: list[Expr], name: str, line: int) -> list[Expr]:
    """The main section with the anchor's node found first: its own exists
    line moved to the front, or 'name labelexists' added there."""
    if name not in bound_names(main):
        raise PacqlError(f"the anchor '@{name}' must be a node that a two-node relation or an exists line "
                         "of the main section finds (a negated line or a one-node relation alone does "
                         "not)", line)
    if bound_names(main)[0] == name and main[0].a == name:
        return main
    own = next((e for e in main if e.op in EXISTS and e.op not in STRING_EXISTS and not e.negated
                and e.a == name), None)
    if own is not None:
        return [own] + [e for e in main if e is not own]
    return [Expr("labelexists", name, name, False, line, marked=True)] + main


def _expr_no_anchor(line: str, n: int, where: str, dialect: Dialect) -> Expr:
    """A line outside the main section, where '@' cannot stand: the anchor is
    a node of the main section."""
    e = _expr(line, n)
    if not dialect.legacy and _marked(e):
        raise PacqlError(f"'@' marks the anchor, a node of the main section; it cannot stand in {where}",
                         n)
    return e


def _expr(line: str, n: int) -> Expr:
    try:
        return _read_expr(line, n)
    except PacqlError:
        if _cs_style(line):
            raise PacqlError(_cs_hint(line), n) from None
        raise


def _read_string(line: str, n: int) -> Expr | None:
    """'A domsstring "þvert á móti"' (or one word without quotes), if the
    line has a string relation; None otherwise. Expr.b holds the words,
    one space between them. In single quotes ('í gær') case is ignored;
    only the first and last character are the quotes, so words with an
    apostrophe can stand inside them ('at o'clock')."""
    chunks = line.split(maxsplit=2)
    if len(chunks) < 2 or canonical(chunks[1]).lstrip("!") not in STRING:
        return None
    op = canonical(chunks[1])
    negated, op = op.startswith("!"), op.lstrip("!")
    if negated and op not in NEGATABLE:
        plain = op.replace("lowest", "")
        raise PacqlError(f"{op} cannot be negated; for nodes without these words use !{plain}", n)
    example = f"'{chunks[0]} {op} \"þvert á móti\"'"
    if len(chunks) < 3:
        raise PacqlError(f"{op} needs words in quotes after it: {example}", n)
    rest = chunks[2].strip()
    bang_outside_quotes(rest, n)
    nocase = rest.startswith("'")
    if rest.startswith('"'):
        if rest.count('"') != 2 or not rest.endswith('"'):
            raise PacqlError(f"{op}: the words go between two double quotes, and nothing after "
                             f"them: {example}, got {line!r}", n)
        words = rest[1:-1].split()
        if not words:
            raise PacqlError(f"{op}: no words between the quotes: {example}", n)
    elif nocase:
        if len(rest) < 2 or not rest.endswith("'"):
            raise PacqlError(f"{op}: the words go between two single quotes (case ignored), and nothing "
                             f"after them: '{chunks[0]} {op} 'í gær'', got {line!r}", n)
        words = rest[1:-1].split()
        if not words:
            raise PacqlError(f"{op}: no words between the quotes: {example}", n)
    elif '"' in rest or len(rest.split()) > 1:
        raise PacqlError(f"{op}: several words go in quotes: {example} or "
                         f"\"{chunks[0]} {op} 'í gær'\" (single quotes: case ignored), got {line!r}", n)
    else:
        words = [rest]                   # one word may stand without quotes
    for w in words:
        plain = re.sub(r"\\.", "", w)
        if plain.count("(") != plain.count(")"):
            raise PacqlError(f"{op}: unbalanced parentheses in {w!r}; each word between the quotes "
                             "is a pattern of its own, so '(góður|vondur)' must not contain a space", n)
    return Expr(op, chunks[0], " ".join(words), negated, n, nocase=nocase)


def _read_string_exists(line: str, n: int) -> Expr | None:
    """"'í gær' stringexists" (also "!stringexists", lemmastringexists), if
    the line ends in one; None otherwise. The words are read as for the
    string relations; Expr.a is the phrase in its quotes (the node's name),
    Expr.b the words."""
    chunks = line.split()
    if len(chunks) < 2 or canonical(chunks[-1]).lstrip("!") not in STRING_EXISTS:
        return None
    op = canonical(chunks[-1])
    negated, op = op.startswith("!"), op.lstrip("!")
    rest = line.strip()[:-len(chunks[-1])].strip()
    bang_outside_quotes(rest, n)
    example = f"'\"þvert á móti\" {op}' or \"'í gær' {op}\""
    nocase = rest.startswith("'")
    if rest.startswith('"'):
        if rest.count('"') != 2 or not rest.endswith('"'):
            raise PacqlError(f"{op}: the words go between two double quotes, before {op}: {example}, "
                             f"got {line!r}", n)
    elif nocase:
        if len(rest) < 2 or not rest.endswith("'"):
            raise PacqlError(f"{op}: the words go between two single quotes (case ignored), before "
                             f"{op}: {example}, got {line!r}", n)
    elif len(chunks) > 2:
        raise PacqlError(f"{op}: several words go in quotes: {example}, got {line!r}", n)
    words = (rest[1:-1] if rest[:1] in QUOTES else rest).split()
    if not words:
        raise PacqlError(f"{op}: no words between the quotes: {example}", n)
    for w in words:
        plain = re.sub(r"\\.", "", w)
        if plain.count("(") != plain.count(")"):
            raise PacqlError(f"{op}: unbalanced parentheses in {w!r}; each word between the quotes "
                             "is a pattern of its own, so '(góður|vondur)' must not contain a space", n)
    q = '"' if rest[:1] != "'" else "'"
    name = f"{q}{' '.join(words)}{q}" if rest[:1] in QUOTES else words[0]
    return Expr(op, name, " ".join(words), negated, n, nocase=nocase)


def _near_splits(line: str):
    """Every way of reading the line as (left side, relation as typed with
    '!', distance, right side): a token that is near or lemmanear followed
    by a number (a side in quotes may itself hold 'near 2')."""
    chunks = line.split()
    out = []
    for i in range(1, len(chunks) - 2):
        op = canonical(chunks[i])
        if op.lstrip("!") in NEAR and whole_number(chunks[i + 1]) is not None:
            out.append((" ".join(chunks[:i]), op, int(chunks[i + 1]), " ".join(chunks[i + 2:])))
    return out


def near_split(line: str):
    """The reading of a near line whose two sides are well formed (else the
    first reading, whose error _read_near reports), or None."""
    splits = _near_splits(line)
    for sp in splits:
        try:
            _near_side(sp[0], sp[1]), _near_side(sp[3], sp[1])
            return sp
        except PacqlError:
            continue
    return splits[0] if splits else None


def _near_side(text: str, op: str, n=None) -> tuple[list[str], bool, str]:
    """(the word patterns, whether case is ignored, the side as written) of
    one side of a near line: a word, or words in quotes (single: case
    ignored), as in the string relations."""
    example = f"'góður {op} 2 maður' or \"'í gær' {op} 3 kom\""
    bang_outside_quotes(text, n)
    if text[:1] in QUOTES:
        if len(text) < 2 or text[-1] != text[0]:
            raise PacqlError(f"{op}: words in quotes need a closing quote: {example}, got {text!r}", n)
        words = text[1:-1].split()
        if not words:
            raise PacqlError(f"{op}: no words between the quotes: {example}", n)
    else:
        words = text.split()
        if len(words) != 1:
            raise PacqlError(f"{op}: several words go in quotes: {example}, got {text!r}", n)
    for w in words:
        plain = re.sub(r"\\.", "", w)
        if plain.count("(") != plain.count(")"):
            raise PacqlError(f"{op}: unbalanced parentheses in {w!r}; each word is a pattern of its "
                             "own, so '(góður|vondur)' must not contain a space", n)
    q = text[0] if text[:1] in QUOTES else ""
    return words, q == "'", f"{q}{' '.join(words)}{q}"


def near_sides(name: str):
    """(op, distance, (patterns, nocase), (patterns, nocase)) of a near
    line's name (its normalized text)."""
    left, op, dist, right = near_split(name)
    a, b = _near_side(left, op), _near_side(right, op)
    return op.lstrip("!"), dist, a[:2], b[:2]


def _read_near(line: str, n: int) -> Expr | None:
    """'góður near 2 maður' (also !near, lemmanear), or None."""
    parts = near_split(line)
    if parts is None:
        chunks = line.split()
        for i, c in enumerate(chunks[1:], 1):
            op = canonical(c)
            if op.lstrip("!") in NEAR:
                raise PacqlError(f"{op} needs the largest number of words between the two, then the "
                                 f"second word or string: 'góður {op.lstrip('!')} 2 maður', got {line!r}", n)
        return None
    left, op, dist, right = parts
    negated, op = op.startswith("!"), op.lstrip("!")
    a, b = _near_side(left, op, n), _near_side(right, op, n)
    name = f"{a[2]} {op} {dist} {b[2]}"
    return Expr(op, name, name, negated, n, dist)


def _read_expr(line: str, n: int) -> Expr:
    string = _read_string(line, n) or _read_string_exists(line, n) or _read_near(line, n)
    if string is not None:
        return string
    chunks = line.split()
    if len(chunks) >= 2:
        chunks[1] = canonical(chunks[1])        # 'iDoms' -> 'idoms' (ALIASES)
        if chunks[1].lstrip("!") in CS_NEAR:
            raise PacqlError(f"CorpusSearch's neighborhood is not available in PaCQL; for two words "
                             f"or strings near each other use near (lemmas: lemmanear), e.g. "
                             f"'góður near 2 maður': the lowest node holding both", n)
        cs = CS_ONLY.get(chunks[1].lstrip("!"))
        if cs:
            raise PacqlError(f"CorpusSearch's {cs} is not available in PaCQL", n)
    if len(chunks) >= 2 and chunks[1].lstrip("!") in TREE_ID:
        if len(chunks) != 2:
            raise PacqlError(f"{chunks[1]} takes a pattern for the tree's ID, before it, and nothing after: "
                             f"'.*MALORY.* {chunks[1]}', got {line!r}", n)
        tree_pattern("id", chunks[0], n)
        return Expr("inid", chunks[0], chunks[0], chunks[1].startswith("!"), n, tree_only=True)
    if len(chunks) == 2 and chunks[1].lstrip("!") in EXISTS:
        negated = chunks[1].startswith("!")
        return Expr(chunks[1].lstrip("!"), chunks[0], chunks[0], negated, n)
    if len(chunks) >= 2 and chunks[1].lstrip("!") in NOARG:
        if len(chunks) != 2:
            raise PacqlError(f"{chunks[1]} takes one node, before it, and nothing after: "
                             f"'CP-REL {chunks[1]}', got {line!r}", n)
        negated = chunks[1].startswith("!")
        return Expr(chunks[1].lstrip("!"), chunks[0], "", negated, n)
    if len(chunks) >= 3 and chunks[1].lstrip("!") in EXISTS:
        raise PacqlError(f"{chunks[1]} takes one pattern, before it: 'IP-INF {chunks[1]}', got {line!r}", n)
    num = None
    if len(chunks) in (3, 4) and chunks[1].lstrip("!") in NUMBERED:
        if len(chunks) == 3 or not whole_number(chunks[2]):
            raise PacqlError(f"{chunks[1]} needs a position (1, 2, ...) before the second node: "
                             f"'A {chunks[1]} 2 B', got {line!r}", n)
        num = int(chunks.pop(2))
    via = None
    if len(chunks) in (3, 4) and chunks[1].lstrip("!") in VIA:
        if len(chunks) == 3:
            raise PacqlError(f"{chunks[1]} needs the labels allowed in between: "
                             f"'A {chunks[1]} NP.*|CONJP.* B', got {line!r}", n)
        via = chunks.pop(2)
    if len(chunks) in (3, 4) and chunks[1].lstrip("!") in LOCAL:
        if len(chunks) == 3:
            example = "IP-SUB.* 7" if chunks[1].lstrip("!") in LOCAL_WORDS else "IP-SUB.* B"
            raise PacqlError(f"{chunks[1]} needs the labels it does not look into: "
                             f"'A {chunks[1]} {example}', got {line!r}", n)
        via = chunks.pop(2)
    if len(chunks) in (3, 4) and chunks[1].lstrip("!") in TRACE:
        if len(chunks) == 3:
            raise PacqlError(f"{chunks[1]} needs the kind of trace before the second node: "
                             f"'A {chunks[1]} ICH B', got {line!r}", n)
        via = chunks.pop(2)
        empty_category_regex(via)          # an empty alternative is an error here too
    if len(chunks) > 3 and chunks[1].lstrip("!") in WORD_RELATIONS and chunks[2][:1] in QUOTES:
        string = "domslemmastring" if "lemma" in chunks[1] else "domsstring"
        raise PacqlError(f"{chunks[1]} takes one word; for several in a row use {string}: "
                         f"'{chunks[0]} {string} {' '.join(chunks[2:])}'", n)
    if len(chunks) == 1:
        node = chunks[0]
        raise PacqlError(f"expected 'A relation B', got {line!r}: a node on its own is written "
                         f"'{node} labelexists'", n)
    if len(chunks) != 3:
        raise PacqlError(f"expected 'A relation B', got {line!r}", n)
    a, op, b = chunks
    negated = op.startswith("!")
    if negated:
        op = op[1:]
    if op not in BINARY | UNARY:
        raise PacqlError(f"unknown relation {op!r}{_nearest_relation(op)}", n)
    if negated and op not in NEGATABLE:
        raise PacqlError(f"{op!r} cannot be negated", n)
    for x in (a, b):
        plain = re.sub(r"\\.", "", x)          # '\(' is a literal parenthesis
        if plain.count("(") != plain.count(")"):
            # e.g. '(NP-SBJ iDoms PRO)', pasted from CorpusSearch (_expr)
            raise PacqlError(f"unbalanced parentheses in {x!r}", n)
    return Expr(op, a, b, negated, n, num, via)


# Reserved words and the form of names and values. Variable names are read
# inside logic expressions, so they must be words the expression parser
# reads as names: letters (any alphabet), digits and '_', starting with a
# letter, and not an operator or a section word, in any case. Values
# are letters, digits, '_' and '-'; one spelled like an operator stands in
# quotes in a logic line (logic.py).
RESERVED = {"and", "or", "not", "either", "none", "where", "define", "meta", "text"}
NAME = re.compile(r"[^\W\d_]\w*")
VALUE = re.compile(r"[\w-]+")


def check_variable(name: str, value: str, line: int, kind: str):
    """A coding or logic variable's name and value, as written in its
    header; ``kind``: 'a coding variable' or 'a logic variable'."""
    if name.lower() in RESERVED:
        raise PacqlError(f"'{name}' is a reserved word in PaCQL and cannot be the name of {kind}", line)
    if not NAME.fullmatch(name):
        raise PacqlError(f"'{name}' cannot be the name of {kind}: a name is letters, digits and '_', "
                         "starting with a letter (e.g. 'ov', 'np_type', 'heavy2')", line)
    if not VALUE.fullmatch(value):
        raise PacqlError(f"'{value}' cannot be a value of '{name}': a value is letters, digits, '_' and "
                         "'-' (e.g. '1', 'pro', 'aux-V-O')", line)


def _logic(q: Query, sections, text_attributes):
    """Read the '?x:y' sections (logic.py): check every name and value
    against the coding variables, the logic variables above and the text
    attributes; give each combination its logic values when none uses a text
    attribute; note values that no combination can reach."""
    from .logic import (Filter, LineError, LogicVar, evaluate, line_of, logic_codes, parse_line,
                        patterns_of, statements)
    q.columns = list(q.coding)
    if not sections:
        return
    names: list[str] = []
    order: dict[str, LogicVar] = {}
    declared: dict[str, list[str]] = {}      # each logic variable's values, for the filters
    for header, hline, _ in sections:
        if header.startswith("?!"):
            if header != "?!:":
                raise PacqlError(f"a filter is written '?!:', with no name or value, got {header!r}", hline)
            continue
        chunks = header[1:].split(":")
        if len(chunks) == 2 and chunks[1] not in declared.setdefault(chunks[0], []):
            declared[chunks[0]].append(chunks[1])
        if len(chunks) != 2 or not chunks[0] or not chunks[1]:
            raise PacqlError(f"expected a logic variable header like '?x:1', got {header!r}", hline)
        name = chunks[0]
        if name in q.values or name in ("meta", "text") or name.startswith("text."):
            raise PacqlError(f"'?{name}' has the name of a coding variable; a logic variable needs a "
                             "name of its own" if name in q.values else f"'{name}' cannot be used as a "
                             "variable name", hline)
        check_variable(name, chunks[1], hline, "a logic variable")
        if name not in order:
            order[name] = LogicVar(name, hline)
            names.append(name)
    known = {v: list(q.values[v]) for v in q.coding}
    attrs = list(text_attributes) or None
    done: list[str] = []                       # logic variables above the section being read
    for header, hline, body in sections:
        if header == "?!:":
            # a filter: its lines all hold -> the result is
            # removed; it may use the logic variables above it
            if not body:
                raise PacqlError("'?!:' has no lines under it; a filter removes the results for which "
                                 "its lines all hold", hline)
            f = Filter(hline)
            later = set(names) - set(done)
            try:
                lines = statements(body)
            except LineError as err:
                raise PacqlError(str(err), err.pos) from None
            for line, starts in lines:
                try:
                    e, text_used = parse_line(line, {**known, **{n: declared[n] for n in done}}, later, attrs)
                except LineError as err:
                    raise PacqlError(str(err), line_of(starts, err.pos)) from None
                f.uses_text |= text_used
                f.exprs.append(e)
                q.logic_trees += [(p, starts[0][1]) for p in patterns_of(e)]
            q.filters.append(f)
            continue
        name, value = header[1:].split(":")
        lv = order[name]
        if name not in done:
            done.append(name)
        known.setdefault(name, [])               # its own values, for the lines below it
        later = set(names[names.index(name) + 1:])
        exprs = []
        try:
            lines = statements(body)
        except LineError as err:
            raise PacqlError(str(err), err.pos) from None
        for line, starts in lines:
            try:
                e, text_used = parse_line(line, {k: v for k, v in known.items() if k != name}, later, attrs)
            except LineError as err:
                raise PacqlError(str(err), line_of(starts, err.pos)) from None
            lv.uses_text |= text_used
            exprs.append(e)
            q.logic_trees += [(p, starts[0][1]) for p in patterns_of(e)]
        old = next((v for v in lv.values if v[0] == value), None)
        if old is not None:
            if not body or not old[1]:
                raise PacqlError(f"{header!r} appears twice and one of them has no lines; an empty value "
                                 "is the 'otherwise' case and must stand alone", hline)
            old[1].extend(exprs)                 # as for coding: the lines of both must hold
        else:
            if lv.values and not lv.values[-1][1]:
                raise PacqlError(f"'?{name}:{lv.values[-1][0]}' has no lines, so it catches everything not "
                                 f"matched so far; put it after the other values of '?{name}'", lv.values[-1][2])
            lv.values.append((value, exprs, hline))
            known[name].append(value)
    q.logic = [order[n] for n in names]
    # a logic variable that uses one that uses a text attribute uses it too
    text_vars = set()
    for lv in q.logic:
        refs = {r for _, exprs, _ in lv.values for e in exprs for r in _logic_refs(e)}
        if lv.uses_text or any(r[0] == "var" and r[1] in text_vars for r in refs):
            lv.uses_text = True
            text_vars.add(lv.name)
    q.logic_text = bool(text_vars)
    for f in q.filters:
        if any(r[0] == "var" and r[1] in text_vars for e in f.exprs for r in _logic_refs(e)):
            f.uses_text = True
    q.filter_text = any(f.uses_text for f in q.filters)
    q.columns = list(q.coding) + names
    # each combination's values (also those that do not use text: the
    # notices below need them)
    reached: dict[str, set[str]] = {lv.name: set() for lv in q.logic}
    removes: dict[int, int] = {i: 0 for i in range(len(q.filters))}    # filter -> combinations it removes
    for ci, sq in enumerate(q.subqueries):
        full = logic_codes(q.logic, sq.codes, attr=lambda a: None)
        for lv in q.logic:
            reached[lv.name].add(full[lv.name])
        # the combination still takes the results it matches first, and they
        # are removed: they do not go on to a later combination. Filters that
        # use a text attribute are tested per result after the search
        hit = [i for i, f in enumerate(q.filters)
               if not f.uses_text and all(evaluate(e, full) for e in f.exprs)]
        for i in hit:
            removes[i] += 1
        if hit:
            q.dropped.add(ci)
        if not q.logic_text:
            sq.codes = full
    for i, f in enumerate(q.filters):
        if not f.uses_text:
            if not removes[i]:
                q.logic_notes.append(f"The filter ?!: (line {f.line}) removes nothing: its lines do not all "
                                     "hold for any combination of the coding values.")
            elif removes[i] == len(q.subqueries):
                q.logic_notes.append(f"The filter ?!: (line {f.line}) removes every result: its lines hold "
                                     "for every combination of the coding values.")
    for lv in q.logic:
        if lv.uses_text:
            continue
        for value, exprs, hline in lv.values:
            if value in reached[lv.name]:
                continue
            if exprs:
                q.logic_notes.append(f"?{lv.name}:{value} (line {hline}) can never hold: no combination of "
                                     "the coding values makes its lines hold.")
            else:
                q.logic_notes.append(f"?{lv.name}:{value} (line {hline}) is never reached: the values above "
                                     "it cover every combination of the coding values.")


def _logic_refs(e):
    from .logic import uses
    return uses(e)


def tree_pattern(what: str, text: str, n: int | None = None) -> tuple[bool, TreePattern]:
    """(negated, the pattern) of a tree's ID or treeid as written in an inid
    or where: line: bare, in double quotes (the same) or in single quotes
    (case ignored), '!' before a bare pattern or inside the quotes. An ID
    pattern that is no regular expression can still be an ID written out;
    the engine, which has the IDs, reports it if it is not."""
    bang_outside_quotes(text, n)
    inner, quote = quoted(text)
    negated = len(inner) > 1 and inner.startswith("!")
    p = TreePattern(what, inner[1:] if negated else inner, quote == "'")
    if what != "id" and p.error():
        raise PacqlError(f"bad pattern {p.text!r}: {p.error()}", n)
    return negated, p


def searched(q: Query) -> list[tuple]:
    """The part of the corpus a query is about, as where: lines: its own, and
    the inid lines of the main section. For the totals of the summary. An
    inid line in a coding value, an either:/or: section or a none: block
    does not choose the trees of the whole query, so it is not one."""
    out = list(q.where)
    for e in q.main:
        if e.op in TREE_ID:
            negated, p = tree_pattern("id", e.a, e.line)
            out.append((("tree", "id"), p, negated != e.negated, e.line))
    return out


def tree_patterns(q: Query) -> list[tuple[TreePattern, int | None]]:
    """Every pattern for a tree's ID or treeid in a query, with its line."""
    lines = q.main + [e for exprs in q.blocks.values() for e in exprs] + [e for b in q.none for e in b]
    out = [(tree_pattern("id", e.a, e.line)[1], e.line) for e in lines if e.op in TREE_ID]
    out += [(p, n) for attr, p, _, n in q.where if isinstance(p, TreePattern)]
    return out + list(q.logic_trees)


def _where(lines, q: Query, text_attributes, hline, dialect: Dialect):
    if not lines:
        raise PacqlError("'where:' has no lines under it", hline)
    for line, n in lines:
        chunks = line.split(maxsplit=2)
        if chunks[0] == "tree":
            if dialect.legacy:
                raise PacqlError("'tree' lines in where: are not in the 2015 dialect", n)
            if len(chunks) != 3 or chunks[1] not in TREE_COLUMNS:
                raise PacqlError("a where: line about trees is 'tree id pattern' (the ID string) or 'tree "
                                 f"treeid pattern' (the number in the treeid column), got {line!r}", n)
            if len(chunks[2].split()) > 1:
                raise PacqlError(f"a tree's {chunks[1]} has no spaces, so the pattern is one word; for "
                                 f"several, put '|' between them, got {line!r}", n)
            negated, p = tree_pattern(chunks[1], chunks[2], n)
            q.where.append((("tree", chunks[1]), p, negated, n))
            continue
        if len(chunks) != 3 or chunks[0] != "text":
            raise PacqlError(f"a where: line is 'text attribute pattern' or 'tree id pattern', got {line!r}", n)
        _, attr, pattern = chunks
        if attr not in text_attributes:
            raise PacqlError(f"unknown text attribute {attr!r}; this corpus has: "
                             + ", ".join(text_attributes), n)
        # quotes as for a word: double quotes as without, single quotes
        # ignoring case; a value with spaces needs them.
        # '!' as for a word too: before a bare value or
        # inside the quotes ('!rel'), not before them
        bang_outside_quotes(pattern, n)
        pattern, quote = quoted(pattern)
        negated = len(pattern) > 1 and pattern.startswith("!")
        pattern = pattern[1:] if negated else pattern
        if not quote and len(pattern.split()) > 1:
            raise PacqlError(f"a value with spaces goes in quotes: 'text {attr} \"{pattern}\"', "
                             f"got {line!r}", n)
        try:
            re.compile(pattern)
        except re.error as e:
            raise PacqlError(f"bad pattern {pattern!r}: {e}", n) from None
        if quote == "'":
            pattern = f"(?i:{pattern})"
        q.where.append((attr, pattern, negated, n))


NODE_META = ("label", "nodewords", "nodestring", "lemmastring", "firstwordposition", "lastwordposition")
WORD_POSITIONS = ("firstwordposition", "lastwordposition", "wordsbetween")


FIXED_COLUMNS = ("treeid", "text")          # end every table, keep their names


def _column_name(what: str, kind: str, kinds, n: int, dialect: Dialect = None):
    """'objectwords:nodewords' -> ('nodewords', 'objectwords'); 'nodewords' ->
    ('nodewords', None). In a column name chosen in meta: the name comes
    first, as in a coding header ('ov:1'), then what the column holds. ``kinds``: what may stand after the colon on a
    '{kind} ...' line."""
    if ":" not in what:
        return what, None
    if dialect is not None and dialect.legacy:
        raise PacqlError("column names in meta: ('node objectwords:nodewords ...') are not in the "
                         "2015 dialect", n)
    name, held = what.split(":", 1)
    if name in kinds and held not in kinds:
        raise PacqlError(f"the column name goes first: '{kind} {held}:{name}'", n)
    if held not in kinds:
        return held, name            # an unknown kind: the caller says so
    if name in FIXED_COLUMNS:
        raise PacqlError(f"'{name}' is a column every table has, so it cannot be a column name "
                         "of its own", n)
    if name.lower() in RESERVED:
        raise PacqlError(f"'{name}' is a reserved word in PaCQL and cannot be a column name", n)
    if not NAME.fullmatch(name):
        raise PacqlError(f"'{name}' cannot be a column name: a name is letters, digits and '_', "
                         "starting with a letter (e.g. 'objectwords', 'gap_vo')", n)
    return held, name


def _meta(lines, q: Query, text_attributes, dialect: Dialect = None, text_key: str | None = None):
    for line, n in lines:
        chunks = line.split()
        if len(chunks) < 2:
            raise PacqlError(f"cannot read meta line {line!r}", n)
        kind = chunks[0]
        kinds = {"node": NODE_META + ("wordsbetween",), "tree": ("treewords",) + (("treeid",) if dialect is not None and dialect.legacy else ("treeid", "id")),
                 "text": tuple(text_attributes)}.get(kind, ())
        what, column = _column_name(chunks[1], kind, kinds, n, dialect)
        if kind == "node" and what in WORD_POSITIONS + ("lemmastring",) and dialect is not None and dialect.legacy:
            raise PacqlError(f"'node {what}' is not in the 2015 dialect", n)

        def add(key, again=None):
            """Note a column's line and chosen name; ``again``: the key of
            the same column listed before, if it was."""
            if again is not None:
                if column is None and again not in q.meta_names:
                    return False         # listed twice without names: once (as before)
                raise PacqlError(f"this column is already listed on line {q.meta_lines[again]}; "
                                 "list each column once", n)
            q.meta_lines[key] = n
            if column is not None:
                q.meta_names[key] = column
            return True

        if kind == "node" and what == "wordsbetween":
            # two nodes per line, one column per line;
            # stored in node_meta as a flat list, a pair at a time
            if len(chunks) != 4:
                raise PacqlError("'node wordsbetween' takes two node names: node wordsbetween A B", n)
            if chunks[2] == chunks[3]:
                raise PacqlError("'node wordsbetween' needs two different nodes", n)
            names = q.node_meta.setdefault(what, [])
            add(("node", what, len(names) // 2))
            names.extend(chunks[2:4])
        elif kind == "node" and what in NODE_META:
            # several names on one line or several lines: they add up (a
            # second line used to replace the first silently)
            if column is not None and len(chunks) != 3:
                raise PacqlError(f"a column name goes with one node: put each node on a line of its "
                                 f"own ('node {chunks[1]} {chunks[2] if len(chunks) > 2 else 'X'}')", n)
            names = q.node_meta.setdefault(what, [])
            for x in chunks[2:]:
                if x in names:
                    add(None, ("node", what, names.index(x)))
                else:
                    add(("node", what, len(names)))
                    names.append(x)
        elif kind == "tree" and what in kinds and len(chunks) == 2:
            if what == "treeid" and column is not None:
                raise PacqlError("treeid and text end every table and keep their names", n)
            if what == "treeid":
                if what not in q.tree_meta:
                    q.tree_meta.append(what)
            elif add(("tree", what), ("tree", what) if what in q.tree_meta else None):
                q.tree_meta.append(what)
        elif kind == "text" and len(chunks) == 2:
            if what not in text_attributes:
                raise PacqlError(f"unknown text attribute {what!r}; this corpus has: "
                                 + ", ".join(text_attributes), n)
            if column is not None and what == text_key and not (dialect is not None and dialect.legacy):
                raise PacqlError(f"'{what}' is a column every table has, and it keeps its name", n)
            if add(("text", what), ("text", what) if what in q.text_meta else None):
                q.text_meta.append(what)
        else:
            raise PacqlError(f"cannot read meta line {line!r}", n)


def node_columns(q: Query, keys: bool = False):
    """(kind, node name or (A, B) pair, column name) of the 'meta: node'
    columns, in output order: by kind (label, nodewords, nodestring,
    lemmastring, firstwordposition, lastwordposition, wordsbetween), then as written. A
    column without a chosen name is called after its kind, numbered among
    the unnamed ones of that kind ('nodewords', 'nodewords2', ...). With
    ``keys``, each tuple also has the column's key in Query.meta_lines."""
    out = []
    for kind in NODE_META[:4] + WORD_POSITIONS:
        names = q.node_meta.get(kind, [])
        if kind == "wordsbetween":
            names = [tuple(names[i:i + 2]) for i in range(0, len(names), 2)]
        unnamed = 0
        for i, name in enumerate(names):
            key = ("node", kind, i)
            column = q.meta_names.get(key)
            if column is None:
                unnamed += 1
                column = kind + (str(unnamed) if unnamed > 1 else "")
            out.append((kind, name, column, key) if keys else (kind, name, column))
    return out


def _check_columns(q: Query, text_key: str | None):
    """Every column of the output has a name of its own.
    The page gives each result its columns by name, so a second column of
    the same name used to vanish without a word (e.g. a coding variable
    'year' next to 'text year'). The later of the two gets the error."""
    def as_written(key, what):
        return f"{q.meta_names[key]}:{what}" if key in q.meta_names else what

    cols = [(0, c, f"the column '{c}' that every table has") for c in FIXED_COLUMNS]
    if text_key:
        cols.append((0, text_key, f"the text id column '{text_key}' that every table has"))
    cols += [(q.coding_lines.get(v, 0), v, f"the coding variable '{v}'") for v in q.coding]
    cols += [(lv.line, lv.name, f"the logic variable '{lv.name}'") for lv in q.logic]
    for kind, name, column, key in node_columns(q, keys=True):
        shown = " ".join(name) if isinstance(name, tuple) else name
        cols.append((q.meta_lines[key], column, f"'node {as_written(key, kind)} {shown}'"))
    cols += [(q.meta_lines[("text", a)], q.meta_names.get(("text", a), a), f"'text {as_written(('text', a), a)}'")
             for a in q.text_meta if a != text_key]
    if "treewords" in q.tree_meta:
        key = ("tree", "treewords")
        cols.append((q.meta_lines[key], q.meta_names.get(key, "treewords"),
                     f"'tree {as_written(key, 'treewords')}'"))
    if "id" in q.tree_meta:
        key = ("tree", "id")
        cols.append((q.meta_lines[key], q.meta_names.get(key, "id"), f"'tree {as_written(key, 'id')}'"))
    seen: dict[str, tuple[int, str]] = {}       # column -> (line, what it is)
    for line, column, what in sorted(cols, key=lambda c: c[0]):
        if column in seen:
            first_line, first = seen[column]
            where = f", line {first_line}" if first_line else ""
            raise PacqlError(f"'{column}' is already the name of a column ({first}{where}); each column "
                             "needs a name of its own (in meta:, a column can be named: "
                             "'node objectwords:nodewords NP-OB1', 'text written:year')", line)
        seen[column] = (line, what)


def _check(sq: Subquery):
    """Every node named in a condition or negation must be bound by a
    positive relation (the 2015 engine silently used the wrong node: B4)."""
    bound = set(bound_names(sq.exprs))
    for e in sq.exprs:
        if e.op in EXISTS:
            continue          # binds its node, or (negated) names no node
        if e.op in UNARY and e.a not in bound:
            b = string_text(e) if e.op in STRING else e.b
            neg = "!" if e.negated else ""
            raise PacqlError(f"{e.a!r} in '{e.a} {neg}{e.op} {b}' does not appear in any two-node "
                             "relation or exists line, so there is no node to test", e.line)
        if e.negated and e.a not in bound:
            raise PacqlError(f"in a negated two-node relation the first node ({e.a!r}) must also appear in "
                             "a two-node relation or an exists line that is not negated", e.line)
