"""Logic variables: '?x:y' sections whose value is worked out from the values
of coding variables (and text attributes, and the tree's ID) after the search.

    ?heavyov:1
    ov == 1 and (heavy == very or not topicalized)

    ?heavyov:0

A section headed '?variable:value' lists lines that must all hold, as a
coding value does; the values of a logic variable are tried in the order
written and the first that holds is the result's value; an empty value is
the otherwise case. A logic variable never leaves a result out: with no
value that holds, the value is empty.

Each line is an expression:

    or    a or b              lowest precedence
    and   a and b
    not   not a
    comparison                highest: var == pattern, var != pattern,
                              var < n, <=, >, >= (numbers); 'text.year' for
                              a text attribute, 'tree.id' and 'tree.treeid'
                              for the tree (treeid.py); a bare name for a variable
                              whose values are 0 and 1 (== 1)
    ( ... )                   grouping

as in Python, so 'not ov == 1 and x' is '(not (ov == 1)) and x'. An
expression goes on over several lines while a '(' is open (statements()). The right
side of == and != is a pattern, as everywhere in PaCQL: a regular
expression matched against the whole value, bare or in quotes, single
quotes ignoring case, '!' in front (inside the quotes) for "does not
match". Names and values are checked when the query is read: values are
declared by the coding headers, so a pattern that matches none of them is
an error. A value spelled like an operator ('and', 'or', 'not', in any
case) must be in quotes: x == 'not'. '!' is no operator here (write 'not'): in C and R '!ov == 1' is
'(!ov) == 1', with 'not' it is 'not (ov == 1)'.

A filter, '?!:' with no name or value, has logic lines
too: a result for which all of them hold is removed (Filter, removed()).
Each '?!:' section is a filter of its own, as each none: block is.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .treeid import COLUMNS as TREE_COLUMNS, NAMES as TREE_NAMES, TreePattern

OPS = ("==", "!=", "<=", ">=", "<", ">")
WORDS = ("and", "or", "not")


@dataclass
class LogicVar:
    name: str
    line: int
    # (value, expressions, header line), in the order written
    values: list[tuple[str, list, int]] = field(default_factory=list)
    uses_text: bool = False         # a text attribute or the tree's ID: per result


@dataclass
class Filter:
    """A '?!:' section: a result for which all its lines
    hold is removed. The values are the ones the result has (the first
    combination it matches): a removed result does not go on to a later
    combination."""
    line: int
    exprs: list = field(default_factory=list)
    uses_text: bool = False


def removed(filters: list[Filter], codes: dict[str, str], attr=None, tree=None) -> bool:
    """Whether a result with these values (logic variables included) is
    removed by one of the filters."""
    return any(all(evaluate(e, codes, attr, tree) for e in f.exprs) for f in filters)


class _Error(Exception):
    pass


class LineError(ValueError):
    """An error in an expression, with the position in its text where it
    was found (to name the line of an expression written on several)."""

    def __init__(self, message: str, pos: int):
        super().__init__(message)
        self.pos = pos


MAX_DEPTH = 100         # levels of parentheses: Python stops at some hundreds


def statements(body: list[tuple[str, int]]) -> list[tuple[str, list[tuple[int, int]]]]:
    """The lines of a logic section as expressions: a line with a '(' not
    yet closed goes on with the next lines until it is (as in Python).
    Returns (text, [(offset in text, line number)]); the lines are joined
    with a space. Parentheses inside quotes do not
    count. Raises LineError (pos: the line number) for a '(' still open at
    the end of the section, and for a line that starts with 'and' or 'or'
    or ends with 'and', 'or' or 'not' outside parentheses."""
    out, text, starts, opened = [], "", [], []
    for line, n in body:
        if text:
            text += " "
        starts.append((len(text), n))
        q = None
        for i, c in enumerate(line):
            if q:
                if c == q:
                    q = None
            elif c in "'\"":
                q = c
            elif c == "(":
                opened.append(n)
            elif c == ")" and opened:
                opened.pop()
        text += line
        if not opened:
            out.append((text, starts))
            text, starts = "", []
    if opened:
        raise LineError("a '(' has no matching ')' before the end of the section (an empty line ends "
                        "a section)", opened[-1])
    hint = "; to go on with an expression on the next line, put it in parentheses"
    for text, starts in out:
        words = text.split()
        if words and words[0] in ("and", "or"):
            raise LineError(f"a line cannot start with '{words[0]}': each line is a condition of its own, "
                            "and all of them must hold" + hint, starts[0][1])
        if words and words[-1] in WORDS and not (len(words) > 1 and words[-2] in OPS):   # 'x == or': a value
            raise LineError(f"a line cannot end with '{words[-1]}'" + hint, starts[-1][1])
    return out


def line_of(starts: list[tuple[int, int]], pos: int) -> int:
    """The line number of a position in a joined expression."""
    return max((s for s in starts if s[0] <= pos), default=starts[0])[1]


def _number(s: str) -> float | None:
    try:
        return float(s)
    except ValueError:
        return None


class _Parser:
    """One line. ``known``: variable -> declared values (coding variables and
    the logic variables above); ``later``: logic variables defined below;
    ``attrs``: text attribute names (None: not checked)."""

    def __init__(self, text: str, known: dict[str, list[str]], later: set[str], attrs):
        self.s, self.i = text, 0
        self.known, self.later, self.attrs = known, later, attrs
        self.text_used = False
        self.depth = 0

    # -- characters ----------------------------------------------------------
    def ws(self):
        while self.i < len(self.s) and self.s[self.i].isspace():
            self.i += 1

    def at_end(self):
        self.ws()
        return self.i >= len(self.s)

    def word(self) -> str:
        """A name or keyword: up to a space, a parenthesis or an operator."""
        self.ws()
        j = self.i
        while j < len(self.s) and not self.s[j].isspace() and self.s[j] not in "()=!<>":
            j += 1
        w = self.s[self.i:j]
        self.i = j
        return w

    def peek_word(self) -> str:
        i = self.i
        w = self.word()
        self.i = i
        return w

    def value(self) -> str:
        """The right side of a comparison: a pattern up to a space (or a
        closing quote); closing parentheses that group the expression are
        left for the parser."""
        self.ws()
        if self.i >= len(self.s):
            raise _Error("a comparison needs a value after the operator")
        q = self.s[self.i]
        if q in "'\"":
            j = self.s.find(q, self.i + 1)
            if j < 0:
                raise _Error(f"a value starting with {q} needs a closing {q}")
            tok = self.s[self.i:j + 1]
            self.i = j + 1
            return tok
        j = self.i
        while j < len(self.s) and not self.s[j].isspace():
            j += 1
        tok = self.s[self.i:j]
        while tok.endswith(")") and tok.count(")") > tok.count("("):
            tok = tok[:-1]
            j -= 1
        word = tok[1:] if tok.startswith("!") else tok
        if word.lower() in WORDS:
            # a value spelled like an operator stands in quotes: 'x == or'
            # looks like a broken expression
            raise _Error(f"'{word}' is an operator; a value spelled like one goes in quotes: '{tok}'")
        self.i = j
        return tok

    # -- grammar -------------------------------------------------------------
    def parse(self):
        e = self.or_()
        if not self.at_end():
            self.upper_operator(self.peek_word())
            raise _Error(f"unexpected '{self.s[self.i:].strip()}'")
        return e

    @staticmethod
    def upper_operator(w: str):
        """'AND', 'Or', 'NOT' (CorpusSearch writes them so): say how to
        write them."""
        if w.lower() in WORDS and w not in WORDS:
            raise _Error(f"write '{w.lower()}' in lower case: the operators are and, or, not")

    def or_(self):
        parts = [self.and_()]
        while self.peek_word() == "or":
            self.word()
            parts.append(self.and_())
        return parts[0] if len(parts) == 1 else ("or", parts)

    def and_(self):
        parts = [self.not_()]
        while self.peek_word() == "and":
            self.word()
            parts.append(self.not_())
        return parts[0] if len(parts) == 1 else ("and", parts)

    def deeper(self, part):
        """What ``part`` reads, one level further in."""
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise _Error(f"more than {MAX_DEPTH} parentheses or 'not' inside one another")
        e = part()
        self.depth -= 1
        return e

    def not_(self):
        if self.peek_word() == "not":
            self.word()
            return ("not", self.deeper(self.not_))
        return self.comparison()

    def comparison(self):
        self.ws()
        if self.i >= len(self.s):
            raise _Error("the line ends where a variable or '(' should come")
        c = self.s[self.i]
        if c == "(":
            self.i += 1
            e = self.deeper(self.or_)
            self.ws()
            if self.i >= len(self.s) or self.s[self.i] != ")":
                raise _Error("a '(' has no matching ')'")
            self.i += 1
            return e
        if c == ")":
            raise _Error("a ')' has no matching '('")
        if c == "!" and not self.s.startswith("!=", self.i):
            raise _Error("'!' is not an operator here: write not (e.g. 'not ov == 1'); "
                         "'!' can stand before a value ('heavy == !very')")
        name = self.word()
        if not name:
            raise _Error(f"expected a variable, got '{self.s[self.i:].strip()}'")
        self.upper_operator(name)
        if name in WORDS:
            raise _Error(f"expected a variable after '{name}'" if name != "not" else "expected a variable")
        if name == "text":
            # 'text year' as in where: and meta:; in a logic line every
            # operand is one word
            nxt = self.peek_word()
            raise _Error(f"write text.{nxt or 'year'} (one word, with a dot) for a text attribute in a logic line")
        if name == "tree" and name not in self.known:
            nxt = self.peek_word()
            raise _Error(f"write tree.{nxt if nxt in TREE_COLUMNS else 'id'} (one word, with a dot) for the "
                         "tree's ID in a logic line")
        if name.startswith("tree."):
            if name[5:] not in TREE_COLUMNS:
                raise _Error(f"unknown tree column '{name[5:]}'; a logic line can use tree.id (the ID string) "
                             "and tree.treeid (the number in the treeid column)")
            self.text_used = True
            ref, values = ("tree", name[5:]), None
        elif name.startswith("text."):
            attr = name[5:]
            if not attr:
                raise _Error("'text.' needs an attribute name: 'text.year < 1700'")
            if self.attrs is not None and attr not in self.attrs:
                raise _Error(f"unknown text attribute '{attr}'; this corpus has: " + ", ".join(self.attrs))
            self.text_used = True
            ref, values = ("text", attr), None
        else:
            if name in self.later:
                raise _Error(f"'{name}' is a logic variable defined further down; a logic variable or a filter "
                             "can use the coding variables and the logic variables above it")
            if name not in self.known:
                have = ", ".join(self.known) or "none"
                raise _Error(f"unknown variable '{name}'; this query has: {have}")
            ref, values = ("var", name), self.known[name]
        self.ws()
        op = next((o for o in OPS if self.s.startswith(o, self.i)), None)
        if op is None:                                  # 'topicalized': == 1
            if ref[0] != "var":
                raise _Error(f"'{name}' needs a comparison: '{name} == ...'")
            if sorted(values) != ["0", "1"]:
                raise _Error(f"'{name}' alone means {name} == 1, for a variable with the values 0 and 1; "
                             f"{name} has the values {', '.join(values)}: write {name} == ...")
            return ("cmp", ref, "==", (re.compile("(?:1)"), False, "1"))
        self.i += len(op)
        raw = self.value()
        label = name
        if ref == ("tree", "id") and op not in ("==", "!="):
            raise _Error(f"'{op}' compares numbers, and tree.id is a string: use == or != with a pattern "
                         "(tree.treeid is the tree's number in the corpus)")
        if op in ("==", "!="):
            return ("cmp", ref, op, self.pattern(raw, label, values))
        n = _number(raw)
        if n is None:
            raise _Error(f"'{op}' compares numbers; '{raw}' is not a number")
        if values is not None and any(_number(v) is None for v in values):
            raise _Error(f"'{op}' compares numbers, and {label} has values that are not numbers "
                         f"({', '.join(values)})")
        return ("cmp", ref, op, n)

    def pattern(self, raw: str, label: str, values):
        """(compiled pattern, negated, as written) for the right side of ==."""
        if len(raw) > 2 and raw[0] == "!" and raw[1] in "'\"":
            raise _Error(f"'!' goes inside the quotes: {raw[1]}!{raw[2:-1]}{raw[1]}")
        quote = raw[0] if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"" else ""
        body = raw[1:-1] if quote else raw
        negated = len(body) > 1 and body[0] == "!"
        body = body[1:] if negated else body
        if label.startswith("tree."):
            p = TreePattern(label[5:], body, quote == "'")
            if p.what != "id" and p.error():
                raise _Error(f"invalid pattern '{raw}': {p.error()}")
            return p, negated, raw          # an ID that is no pattern: the engine checks
        try:
            rx = re.compile(f"(?:{body})", re.I if quote == "'" else 0)
        except re.error as e:
            raise _Error(f"invalid pattern '{raw}': {e}") from None
        if values is not None and not any(rx.fullmatch(v) for v in values):
            raise _Error(f"'{body}' matches no value of {label} ({', '.join(values) or 'none'})")
        return rx, negated, raw


def _lone_equals(text: str) -> int | None:
    """The position of a '=' that is not part of '==', '!=', '<=' or '>=',
    outside quotes, or None."""
    quote = None
    for i, c in enumerate(text):
        if quote:
            if c == quote:
                quote = None
            continue
        if c in "'\"":
            quote = c
        elif c == "=" and (i == 0 or text[i - 1] not in "=!<>") and text[i + 1:i + 2] != "=":
            return i
    return None


def parse_line(text: str, known: dict[str, list[str]], later: set[str], attrs=None):
    """(expression, uses a text attribute) of one line; raises ValueError
    with the message."""
    lone = _lone_equals(text)
    if lone is not None:
        # an easy slip ('subj = pro'); without this the line reads as
        # 'subj' alone, and the message does not mention the '='
        raise LineError("a single '=': write '==' to compare (or '!=' for 'is not')", lone)
    p = _Parser(text, known, later, attrs)
    try:
        return p.parse(), p.text_used
    except _Error as e:
        raise LineError(str(e), p.i) from None


def evaluate(e, codes: dict[str, str], attr=None, tree=None) -> bool:
    """``attr``: text attribute -> value. ``tree``: comparison with tree.id or
    tree.treeid -> whether it holds for the result's tree (the engine tests
    a pattern once for every tree, not once per result)."""
    kind = e[0]
    if kind == "or":
        return any(evaluate(x, codes, attr, tree) for x in e[1])
    if kind == "and":
        return all(evaluate(x, codes, attr, tree) for x in e[1])
    if kind == "not":
        return not evaluate(e[1], codes, attr, tree)
    _, ref, op, rhs = e
    if ref[0] == "tree":
        return tree(e) if tree else False
    value = codes.get(ref[1], "") if ref[0] == "var" else (attr(ref[1]) if attr else "")
    value = "" if value is None else str(value)
    if op in ("==", "!="):
        rx, negated, _ = rhs
        hit = bool(rx.fullmatch(value)) != negated
        return hit if op == "==" else not hit
    n = _number(value)
    return n is not None and compare(n, op, rhs)


def compare(n: float, op: str, rhs: float) -> bool:
    return {"<": n < rhs, "<=": n <= rhs, ">": n > rhs, ">=": n >= rhs}[op]


def tree_tests(e) -> list[tuple]:
    """The comparisons with tree.id or tree.treeid in an expression."""
    if e[0] in ("or", "and"):
        return [t for x in e[1] for t in tree_tests(x)]
    if e[0] == "not":
        return tree_tests(e[1])
    return [e] if e[1][0] == "tree" else []


def patterns_of(e) -> list[TreePattern]:
    """The patterns of those comparisons (not the numbers of <, > etc.)."""
    return [t[3][0] for t in tree_tests(e) if t[2] in ("==", "!=")]


def logic_codes(logic: list[LogicVar], codes: dict[str, str], attr=None, tree=None) -> dict[str, str]:
    """The codes with every logic variable's value added, in order (each
    can use the ones before it)."""
    out = dict(codes)
    for lv in logic:
        out[lv.name] = ""
        for value, exprs, _ in lv.values:
            if all(evaluate(e, out, attr, tree) for e in exprs):
                out[lv.name] = value
                break
    return out


def uses(e) -> set[tuple[str, str]]:
    """The variables and attributes an expression refers to."""
    if e[0] in ("or", "and"):
        return set().union(*(uses(x) for x in e[1]))
    if e[0] == "not":
        return uses(e[1])
    return {e[1]}


PRECEDENCE = {"or": 1, "and": 2, "not": 3, "cmp": 4}


def describe(e, outer: int = 0) -> str:
    """An expression in plain words, for "How it is read": 'ov is not 1',
    with parentheses only where the precedence needs them."""
    kind = e[0]
    if kind in ("or", "and"):
        text = f" {kind} ".join(describe(x, PRECEDENCE[kind]) for x in e[1])
    elif kind == "not":
        x = e[1]
        text = _comparison(x, negate=True) if x[0] == "cmp" else "not " + describe(x, PRECEDENCE["not"])
    else:
        text = _comparison(e)
    return f"({text})" if PRECEDENCE[kind] < outer else text


def _comparison(e, negate: bool = False) -> str:
    _, ref, op, rhs = e
    name = f"the text's {ref[1]}" if ref[0] == "text" else TREE_NAMES[ref[1]] if ref[0] == "tree" else ref[1]
    if op in ("==", "!="):
        _, negated, raw = rhs
        is_ = ((op == "==") != negated) != negate
        shown = raw[1:] if negated and raw[:1] == "!" else raw
        if negated and len(raw) > 2 and raw[0] in "'\"" and raw[1] == "!":
            shown = raw[0] + raw[2:]
        return f"{name} is {'' if is_ else 'not '}{shown}"
    word = {"<": "less than", "<=": "at most", ">": "more than", ">=": "at least"}[op]
    return f"{name} is {'not ' if negate else ''}{word} {rhs:g}"
