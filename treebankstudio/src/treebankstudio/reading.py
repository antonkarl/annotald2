"""How a query is read: the role of each word and the query in plain words.

For the query box. From the parsed query, so it cannot disagree with the search:

- every node gets a number: the main section's nodes first (the anchor is
  node 1), then each none: block's new nodes, then the new nodes of
  alternatives and coding values (which share one numbering, since a name
  in two of them is one node where both apply);
- each word of a line gets a role: "node" (with its number), "pattern" (a
  name that is no node: the second name of a negated line when it is named
  nowhere else, or the name of a negated exists line), "lookup" (the words
  of a word lookup) or "value" (words, numbers, kinds); the page colors
  them and shows a hover text;
- the query in plain words, as blocks of sentences made of segments (text,
  node references, patterns, values), which the page renders.

Words are counted per line as the page splits them (whitespace), and the
parser keeps line numbers and words (pacql.normalize only strips the ends
of lines), so the k-th word here is the k-th word in the query box.
"""
from __future__ import annotations

from .pacql import (BINARY, another_name, node_columns, EXISTS, LOCAL_WORDS, NEAR, NUMBERED, STRING, STRING_EXISTS, TREE_ID, TREE_NODE, TRACE, VIA, DEFAULT, Expr,
                    Query, bound_names, canonical, parse, _label_slots)
from .treeid import NAMES as TREE_NAMES, TreePattern

# two-node relations: (positive, negated between two nodes, negated with a
# pattern: no such node). {a}, {b}: the nodes or pattern; {n}: a position;
# {via}: labels in between (idomsmod) or the kind of trace (idomsviatrace)
TWO = {
    "idoms": ("{a} immediately dominates {b}", "{a} does not immediately dominate {b}",
              "{a} immediately dominates no {b}"),
    "doms": ("{a} dominates {b}", "{a} does not dominate {b}", "{a} dominates no {b}"),
    "idomsfirst": ("{a} has {b} as its first child", "{a} does not have {b} as its first child",
                   "{a} has no {b} as its first child"),
    "idomslast": ("{a} has {b} as its last child", "{a} does not have {b} as its last child",
                  "{a} has no {b} as its last child"),
    "idomsonly": ("{a} has {b} as its only child", "{a} does not have {b} as its only child",
                  "{a} has no {b} as its only child"),
    "idomsnumber": ("{a} has {b} as child number {n}", "{a} does not have {b} as child number {n}",
                    "{a} has no {b} as child number {n}"),
    "idomsmod": ("{a} immediately dominates {b}, perhaps through nodes labelled {via}",
                 "{a} does not dominate {b} immediately or through nodes labelled {via}",
                 "{a} dominates no {b} immediately or through nodes labelled {via}"),
    "idomsviatrace": ("{a} immediately dominates a {via} trace of {b}",
                      "{a} does not immediately dominate a {via} trace of {b}",
                      "{a} immediately dominates no {via} trace of a {b}"),
    "sprec": ("{a} comes before its sister {b}", "{a} does not come before its sister {b}",
              "{a} comes before no sister {b}"),
    "isprec": ("{a} comes right before its sister {b}", "{a} does not come right before its sister {b}",
               "{a} comes right before no sister {b}"),
    "precedes": ("{a} comes before {b} in the tree", "{a} does not come before {b} in the tree",
                 "{a} comes before no {b}"),
    "iprecedes": ("{a} comes right before {b} in the text", "{a} does not come right before {b} in the text",
                  "{a} comes right before no {b}"),
    "hassister": ("{a} has {b} as a sister", "{a} does not have {b} as a sister", "{a} has no sister {b}"),
    "sameindex": ("{a} has the same index as {b}", "{a} does not have the same index as {b}",
                  "{a} has the same index as no {b}"),
    "ccommands": ("{a} c-commands {b}", "{a} does not c-command {b}", "{a} c-commands no {b}"),
    "domslocal": ("{a} dominates {b}, with no node labelled {via} in between",
                  "{a} does not dominate {b} without a node labelled {via} in between",
                  "{a} dominates no {b} that is outside the nodes labelled {via} below it"),
    "domslowest": ("{a} is the lowest node of its pattern that dominates {b}",
                    "{a} is not the lowest node of its pattern that dominates {b}",
                    "{a} is the lowest node of its pattern above no {b}"),
}

# one-node relations: (positive, negated); {a} the node, {v} the value
ONE = {
    "haslabel": ("{a} has a label matching {v}", "{a} does not have a label matching {v}"),
    "hasindex": ("{a} has an index on its label", "{a} has no index on its label"),
    "idomsleaf": ("{a} is right above the word {v}", "{a} is not right above the word {v}"),
    "idomslemma": ("{a} is right above a word with the lemma {v}",
                   "{a} is not right above a word with the lemma {v}"),
    "idomsempty": ("{a} is right above an empty category {v}", "{a} is not right above an empty category {v}"),
    "domswords": ("{a} has {v} words", "{a} does not have {v} words"),
    "domswords>": ("{a} has more than {v} words", "{a} has no more than {v} words"),
    "domswords<": ("{a} has fewer than {v} words", "{a} has no fewer than {v} words"),
    "domswordslocal": ("{a} has {v} words outside nodes labelled {via}",
                       "{a} does not have {v} words outside nodes labelled {via}"),
    "domswordslocal>": ("{a} has more than {v} words outside nodes labelled {via}",
                        "{a} has no more than {v} words outside nodes labelled {via}"),
    "domswordslocal<": ("{a} has fewer than {v} words outside nodes labelled {via}",
                        "{a} has no fewer than {v} words outside nodes labelled {via}"),
    "idomstotal": ("{a} has {v} children", "{a} does not have {v} children"),
    "idomstotal>": ("{a} has more than {v} children", "{a} has no more than {v} children"),
    "idomstotal<": ("{a} has fewer than {v} children", "{a} has no fewer than {v} children"),
    "domsstring": ("{a} contains the words {v}", "{a} does not contain the words {v}"),
    "domslemmastring": ("{a} contains words with the lemmas {v}",
                        "{a} does not contain words with the lemmas {v}"),
    "spansstring": ("{a} consists of exactly the words {v}", "{a} does not consist of exactly the words {v}"),
    "spanslemmastring": ("{a} consists of exactly words with the lemmas {v}",
                         "{a} does not consist of exactly words with the lemmas {v}"),
    "domsstringlowest": ("{a} is the lowest node of its pattern containing the words {v}", ""),
    "domslemmastringlowest": ("{a} is the lowest node of its pattern containing words with the lemmas {v}",
                               ""),
}

# exists lines: (positive, negated); {a} the node or pattern
FIND = {
    "labelexists": ("{a} is a node anywhere in the tree", "the tree has no node with a label matching {a}"),
    "exists": ("{a} is a node anywhere in the tree whose label or word matches",
               "the tree has no node whose label or word matches {a}"),
    "wordexists": ("{a} is a node anywhere in the tree, right above a word matching it",
                   "the tree has no word matching {a}"),
    "lemmaexists": ("{a} is a node anywhere in the tree, right above a word whose lemma matches it",
                    "the tree has no word whose lemma matches {a}"),
}


def _segments(template: str, **parts) -> list[dict]:
    """A template as segments: text, and the parts ({a}, {b}, ...) each as
    the segment (or list of segments) given."""
    out: list[dict] = []
    rest = template
    while rest:
        i = rest.find("{")
        if i < 0:
            out.append({"t": rest})
            break
        if i:
            out.append({"t": rest[:i]})
        j = rest.index("}", i)
        part = parts[rest[i + 1:j]]
        out.extend(part if isinstance(part, list) else [part])
        rest = rest[j + 1:]
    return out


class _Reader:
    def __init__(self, q: Query):
        self.q = q
        self.lines = q.text.splitlines()
        self.number: dict[tuple, int] = {}       # (scope, name) -> node number
        self.names: dict[int, str] = {}          # number -> name (pattern)
        main = bound_names(q.main)
        self.main = set(main)
        for name in main:
            self._add(("main", name))
        self.block_new = []
        for j, block in enumerate(q.none):
            new = [n for n in bound_names(block) if n not in self.main]
            self.block_new.append(set(new))
            for name in new:
                self._add((("none", j), name))
        values = []
        for exprs in q.blocks.values():
            values += [n for n in bound_names(exprs) if n not in self.main and n not in values]
        self.values = set(values)
        for name in values:
            self._add(("values", name))
        self.roles: dict[int, dict[int, dict]] = {}   # line -> word index -> role
        self.node_lines: dict[int, list[int]] = {}

    def _add(self, key):
        if key not in self.number:
            self.number[key] = len(self.number) + 1
            self.names[self.number[key]] = key[1]

    def node_of(self, name: str, scope) -> int | None:
        """The number of the node a name stands for in a scope, or None if
        it is no node there."""
        if name in self.main:
            return self.number[("main", name)]
        if scope[0] == "none" and name in self.block_new[scope[1]]:
            return self.number[(scope, name)]
        # a main-section line may be about a node that only alternatives or
        # coding values find: it is read with each combination, so it is that node
        if scope[0] in ("values", "main") and name in self.values:
            return self.number[("values", name)]
        return None

    # -- roles ---------------------------------------------------------------

    def _role(self, line: int, k: int, role: str, node: int | None = None, title: str = ""):
        self.roles.setdefault(line, {})[k] = {"k": k, "role": role, "node": node, "title": title}
        if node is not None:
            lines = self.node_lines.setdefault(node, [])
            if line not in lines:
                lines.append(line)

    def written(self, line: int) -> list[str]:
        return self.lines[line - 1].split() if line and line <= len(self.lines) else []

    @staticmethod
    def synthetic(e: Expr, words: list[str]) -> bool:
        """A line the parser added ('@X' and a section of one-node relations
        only: 'X labelexists' first), not one the user wrote."""
        return e.op == "labelexists" and not (len(words) == 2 and canonical(words[1]).lstrip("!") == "labelexists")

    def mark(self, e: Expr, scope, header=None):
        words = self.written(e.line)
        if not words or self.synthetic(e, words):
            return
        if e.op in TREE_ID:
            self._role(e.line, 0, "value", None, "a pattern for the tree's ID (it names no node)")
            return
        if e.op in STRING_EXISTS:
            node = None if (e.negated or e.tree_only) else self.node_of(e.a, scope)
            if e.op in NEAR:
                upto = next((k for k, w in enumerate(words) if canonical(w).lstrip("!") in NEAR), len(words))
                idx = [k for k in range(len(words)) if k != upto]
            else:
                idx = list(range(len(words) - 1))
            if node is not None:
                title = f"a word lookup: node {node} is the lowest node that holds these words"
            elif e.negated:
                title = "a word lookup: the tree must not have these words (it names no node)"
            else:
                title = "a word lookup: the tree must have these words (it names no node)"
            for k in idx:
                self._role(e.line, k, "lookup", node, title)
            return
        slots = sorted(_label_slots(words, header))
        if e.op in BINARY:
            first, last = 0, len(words) - 1
            a = self.node_of(e.a, scope)
            self._role(e.line, first, "node" if a else "pattern", a, self._title(words[first], e.a, a))
            b = self.node_of(e.b, scope)
            if b is not None:
                self._role(e.line, last, "node", b, self._title(words[last], e.b, b))
            else:
                self._role(e.line, last, "pattern", None,
                           f"{words[last]}: a pattern, not a node: line {e.line} says there is no such node")
            for k in range(2, last):
                self._role(e.line, k, "value")
            return
        if e.op in EXISTS:
            if e.negated:
                self._role(e.line, 0, "pattern", None,
                           f"{words[0]}: a pattern, not a node: line {e.line} says the tree has no such node")
            else:
                n = self.node_of(e.a, scope)
                self._role(e.line, 0, "node" if n else "pattern", n, self._title(words[0], e.a, n))
            return
        n = self.node_of(e.a, scope)                     # one-node relation
        self._role(e.line, 0, "node" if n else "pattern", n, self._title(words[0], e.a, n))
        for k in range(2, len(words)):
            if k not in slots:
                self._role(e.line, k, "value")

    def _title(self, written: str, name: str, node: int | None) -> str:
        if node is None:
            return f"{written}: no node of this section"
        shown = written.lstrip("@")
        also = f" ({name})" if shown not in (name, f"@{name}") and name not in shown else ""
        return f"{shown}{also}: node {node}" + (", the anchor: one result per node 1" if node == 1 else "")

    # -- plain words --------------------------------------------------------

    def ref(self, name: str, scope) -> dict:
        n = self.node_of(name, scope)
        return {"node": n, "name": name} if n is not None else {"pat": name}

    def sentence(self, e: Expr, scope) -> list[dict] | None:
        words = self.written(e.line)
        if self.synthetic(e, words):
            return None
        if e.op in TREE_ID:
            return [{"t": "the tree's ID " + ("does not match " if e.negated else "matches ")}, {"val": e.a}]
        if e.op in STRING_EXISTS:
            text = " ".join(words[:-1]) if e.op not in NEAR else e.a
            if e.op in NEAR:
                w = e.a.split()
                k = next(i for i, x in enumerate(w) if canonical(x).lstrip("!") in NEAR)
                left, right = " ".join(w[:k]), " ".join(w[k + 2:]) if len(w) > k + 2 else ""
                kind = "lemmas " if e.op == "lemmanear" else ""
                text_seg = _segments("the " + kind + "words {l} and {r} with at most {n} words between them",
                                     l={"val": left}, r={"val": right}, n={"t": str(e.n)})
            else:
                kind = "lemmas" if e.op == "lemmastringexists" else "words"
                text_seg = _segments("the " + kind + " {w}", w={"val": text})
            node = None if (e.negated or e.tree_only) else self.node_of(e.a, scope)
            if node is not None:
                return [{"node": node, "name": ""}, {"t": " is the lowest node that holds "}] + text_seg
            return [{"t": "the tree " + ("does not have " if e.negated else "has ")}] + text_seg
        if e.op in BINARY:
            pos, neg_node, neg_none = TWO[e.op]
            b_node = self.node_of(e.b, scope)
            template = pos if not e.negated else neg_node if b_node is not None else neg_none
            via = {"val": e.via or ""}
            seg = _segments(template, a=self.ref(e.a, scope), b=self.ref(e.b, scope),
                            n={"t": str(e.n)}, via=via)
            if e.negated and b_node is None:
                seg.append({"t": " anywhere in the tree (other than the named nodes)"})
            return seg
        if e.op in EXISTS:
            pos, neg = FIND[e.op]
            if e.negated:
                return _segments(neg, a={"pat": e.a})
            return _segments(pos, a=self.ref(e.a, scope))
        pos, neg = ONE.get(e.op, ("{a} " + e.op + " {v}", "{a} !" + e.op + " {v}"))
        if e.op in LOCAL_WORDS:
            return _segments(neg if e.negated else pos, a=self.ref(e.a, scope), v={"val": e.b},
                             via={"val": e.via or ""})
        value = " ".join(words[2:]) if len(words) > 2 else e.b
        return _segments(neg if e.negated else pos, a=self.ref(e.a, scope), v={"val": value})

    def block(self, exprs, scope, header=None) -> list[list[dict]]:
        items = []
        for e in sorted(exprs, key=lambda e: e.line or 0):
            self.mark(e, scope, header)
            s = self.sentence(e, scope)
            if s:
                items.append([{"t": f"line {e.line}: "}] + s)
        return items

    def shared_items(self, var: str) -> list[list[dict]]:
        """Nodes that values of this variable share with values of earlier
        variables (or either:/or: alternatives): a name is one node in a
        result, so 'pronoun:1' is about the object that 'ov' describes, not
        any object. Said here instead of in a notice under the query box,
        whether or not the main section names the node. Another name is
        surely another node only if the main section names this one. The anchor is left
        out: every value is about it."""
        q = self.q
        groups = list(q.hidden) + list(q.coding)
        earlier = groups[:groups.index(var)]

        def label(v, val):
            return f"alternative {q.values[v].index(val) + 1}" if v in q.hidden else f"{v}:{val}"
        items = []
        for val in q.values[var]:
            for name in bound_names(q.blocks[(var, val)]):
                node = self.node_of(name, ("values",))
                if node is None or node == 1:
                    continue
                others = [label(v, w) for v in earlier for w in q.values[v]
                          if name in bound_names(q.blocks[(v, w)])]
                if not others:
                    continue
                said = others[0] if len(others) == 1 else ", ".join(others[:-1]) + " and " + others[-1]
                items.append([{"t": f"{var}:{val} is about the same "}, {"node": node, "name": name},
                              {"t": f" as {said}. For a different one, give it a name of its own, "
                                    f"e.g. {another_name(name).replace('[1]', '[2]')} (always a different node)."
                               if name in self.main else
                               f" as {said}. To code any such node, whichever {others[0]} is about, give it a name "
                               f"of its own, e.g. {another_name(name).replace('[1]', '[2]')}."}])
        return items

    def maybe_one(self):
        """Two nodes with different numbers that can be one node, as ((name,
        scope), (name, scope)), or None: new nodes of two variables (or
        either:/or: groups), or of a none: block and a variable, that
        neither section names together."""
        q = self.q
        new = [(var, set(bound_names(q.blocks[(var, val)])) - self.main, ("values",))
               for var in q.hidden + q.coding for val in q.values[var]]
        new += [(j, names, ("none", j)) for j, names in enumerate(self.block_new)]
        for i, (v, first, scope) in enumerate(new):
            for w, second, other in new[i + 1:]:
                if v == w or scope[0] == other[0] == "none":
                    continue
                for x in sorted(first, key=lambda n: self.number[(scope, n)] if (scope, n) in self.number else 0):
                    for y in sorted(second):
                        if (scope != other or x != y) and (other[0] == "none" or x not in second and y not in first):
                            return (x, scope), (y, other)
        return None

    def read(self) -> dict:
        q = self.q
        blocks = []
        intro = []
        if self.names.get(1) == TREE_NODE:
            intro.append([{"t": "One result per tree: no line of the main section names a node."}])
        elif self.names:
            anchor = {"node": 1, "name": self.names[1]}
            intro.append([{"t": "One result per "}, anchor,
                          {"t": ": every way of finding the other nodes counts as the same result."}])
        for attr, pattern, negated, line in q.where:
            if isinstance(pattern, TreePattern):
                quote = "'" if pattern.nocase else ""
                intro.append([{"t": f"line {line}: only trees whose {'ID' if pattern.what == 'id' else pattern.what} "
                                    f"{'does not match' if negated else 'matches'} "},
                              {"val": f"{quote}{pattern.text}{quote}"}])
                continue
            intro.append([{"t": f"line {line}: only texts whose {attr} "
                                f"{'does not match' if negated else 'matches'} "}, {"val": pattern}])
        if intro:
            blocks.append({"title": "Results", "items": intro})
        blocks.append({"title": "Main section", "items": self.block(q.main, ("main",))})
        for j, b in enumerate(q.none):
            blocks.append({"title": "Ruled out (none:)",
                           "intro": [{"t": "No result has nodes for which all of these hold (the new nodes "
                                           "differ from the main section's):"}],
                           "items": self.block(b, ("none", j))})
        for var in q.hidden:                                    # either:/or: groups
            items = []
            for i, val in enumerate(q.values[var], 1):
                sub = self.block(q.blocks[(var, val)], ("values",))
                items.append([{"t": f"alternative {i}: "}] + _join(sub))
            blocks.append({"title": "Either/or", "intro": [{"t": "At least one alternative must hold:"}],
                           "items": items})
        for var in q.coding:
            items = []
            for val in q.values[var]:
                exprs = q.blocks[(var, val)]
                sub = self.block(exprs, ("values",))
                items.append([{"t": f"{var}:{val}: "}] + (_join(sub) if exprs else [{"t": "every other result"}]))
            items += self.shared_items(var)
            blocks.append({"title": f"Coding: {var}",
                           "intro": [{"t": "Each result gets the first value whose lines all hold:"}],
                           "items": items})
        for lv in q.logic:
            blocks.append(self.logic_block(lv))
        for f in q.filters:
            blocks.append(self.filter_block(f))
        # in the order of the columns; a column name chosen in the query is
        # given after it
        columns = node_columns(q, keys=True)
        if columns or q.tree_meta or q.text_meta:
            def ref(n):
                return self.ref(n, ("values",) if n in self.values else ("main",))

            def named(key):
                return [{"t": f" (column {q.meta_names[key]})"}] if key in q.meta_names else []
            plain = {"lemmastring": "the lemmas of the words of ",
                     "firstwordposition": "the position of the first word of ",
                     "lastwordposition": "the position of the last word of "}
            items = []
            for what, n, _column, key in columns:
                if what == "wordsbetween":
                    items.append([{"t": "the number of words between "}, ref(n[0]), {"t": " and "}, ref(n[1])]
                                 + named(key))
                else:
                    items.append([{"t": plain.get(what, f"{what} of ")}, ref(n)] + named(key))
            items += [[{"t": TREE_NAMES.get(w, f"the tree's {w}")}] + named(("tree", w)) for w in q.tree_meta]
            items += [[{"t": f"the text's {w}"}] + named(("text", w)) for w in q.text_meta]
            blocks.append({"title": "Listed for each result", "items": items})
        if len([x for x in self.names.values() if x != TREE_NODE]) > 1:
            pair = self.maybe_one()
            blocks.append({"title": "", "intro": [{"t": "Nodes with different numbers are always different nodes."}]
                           if pair is None else
                           [{"t": "Nodes with different numbers are different nodes, but two that no section names "
                                  "together can be the same node, here for example "},
                            {"node": self.node_of(*pair[0]), "name": pair[0][0]}, {"t": " and "},
                            {"node": self.node_of(*pair[1]), "name": pair[1][0]}, {"t": "."}],
                           "items": []})
        for (_, val), exprs in q.blocks.items():           # roles for lines not read above
            for e in exprs:
                if e.line not in self.roles:
                    self.mark(e, ("values",))
        for e in q.main:
            if e.line not in self.roles:
                self.mark(e, ("main",))
        return {
            "roles": {str(line): sorted(r.values(), key=lambda x: x["k"]) for line, r in self.roles.items()},
            "nodes": [{"node": n, "name": name, "lines": self.node_lines.get(n, [])}
                      for n, name in self.names.items() if name != TREE_NODE],
            "reading": blocks,
        }


MAX_TABLE = 24      # rows of a logic variable's table in "How it is read"


def _logic_block(self, lv) -> dict:
    """A logic variable in plain words, and (when it uses only coding
    values) the table of which coding values give which value."""
    from .logic import describe, logic_codes, uses
    q = self.q
    items = []
    for value, exprs, line in lv.values:
        if exprs:
            text = " and ".join(describe(e, 2 if len(exprs) > 1 else 0) for e in exprs)
            items.append([{"t": f"?{lv.name}:{value} (line {line}) if "}, {"val": text}])
        else:
            items.append([{"t": f"?{lv.name}:{value} (line {line}): every other result"}])
    if not any(not exprs for _, exprs, _ in lv.values):
        items.append([{"t": "otherwise: no value (empty)"}])
    if not lv.uses_text:
        # the coding variables it depends on, also through logic variables above it
        by_name = {x.name: x for x in q.logic}
        need, todo = [], [lv]
        while todo:
            x = todo.pop()
            for _, exprs, _ in x.values:
                for e in exprs:
                    for kind, name in uses(e):
                        if name in by_name and by_name[name] is not x:
                            todo.append(by_name[name])
                        elif name in q.values and name not in need:
                            need.append(name)
        need = [v for v in q.coding if v in need]
        rows = {}
        for sq in q.subqueries:
            base = {k: v for k, v in sq.codes.items() if k in q.coding}
            key = tuple(base[v] for v in need)
            if key not in rows:
                rows[key] = logic_codes(q.logic, base)[lv.name]
        table = [[{"t": ", ".join(f"{v}:{k}" for v, k in zip(need, key)) + " \u2192 "},
                  {"val": val if val else "(empty)"}] for key, val in list(rows.items())[:MAX_TABLE]]
        if len(rows) > MAX_TABLE:
            table.append([{"t": f"... and {len(rows) - MAX_TABLE} more combinations"}])
        if need:
            items += [[{"t": "Which coding values give which value:"}]] + table
    intro = [{"t": "Worked out from the coding values" + (" and the text's attributes or the tree's ID" if lv.uses_text else "")
                   + " after the search; the first value whose lines hold:"}]
    return {"title": f"Logic variable: {lv.name}", "intro": intro, "items": items}


_Reader.logic_block = _logic_block


def _filter_block(self, f) -> dict:
    """A filter ('?!:') in plain words, and (when it uses
    only coding values) which combinations of them it removes."""
    from .logic import describe, evaluate, logic_codes
    q = self.q
    text = " and ".join(describe(e, 2 if len(f.exprs) > 1 else 0) for e in f.exprs)
    items = [[{"t": f"?!: (line {f.line}) removes a result if "}, {"val": text}]]
    if not f.uses_text and q.coding:
        rows, gone = {}, 0
        for sq in q.subqueries:
            base = {k: v for k, v in sq.codes.items() if k in q.coding}
            key = tuple(base[v] for v in q.coding)
            if key not in rows:
                rows[key] = all(evaluate(e, logic_codes(q.logic, base)) for e in f.exprs)
        removed = [key for key, hit in rows.items() if hit]
        if removed and len(removed) < len(rows):
            items.append([{"t": "Results with these coding values are removed:"}])
            items += [[{"t": ", ".join(f"{v}:{k}" for v, k in zip(q.coding, key))}]
                      for key in removed[:MAX_TABLE]]
            if len(removed) > MAX_TABLE:
                items.append([{"t": f"... and {len(removed) - MAX_TABLE} more combinations"}])
    intro = [{"t": "After the search, with the values each result has; a removed result does not move on "
                   "to a later value of a coding variable:" if q.coding else "After the search:"}]
    return {"title": "Filter", "intro": intro, "items": items}


_Reader.filter_block = _filter_block


def _join(sentences: list[list[dict]]) -> list[dict]:
    out: list[dict] = []
    for i, s in enumerate(sentences):
        if i:
            out.append({"t": "; "})
        out.extend(s)
    return out


def read_query(text: str, text_attributes=(), text_key: str | None = None) -> dict:
    """The roles of the words and the query in plain words (see the module
    docstring). Raises PacqlError for a query that cannot be read."""
    return _Reader(parse(text, DEFAULT, text_attributes, text_key)).read()
