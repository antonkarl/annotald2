"""Tree IDs.

The projects number trees by position, as the reid scripts (rm-id.prl +
add-id.prl) do: a tree's ID is ``NAME,PAGE.N`` where

* NAME is the text name, the first three dot-separated parts of the file
  name in capitals (1150.FIRSTGRAMMAR.SCI-LIN), or the name already used
  by the IDs in the file;
* PAGE is the last page code ``<P_388>`` seen so far in the file, or empty;
* N is the tree's position in the file, counting every tree, including
  those that get no ID.

Trees whose only content is a word-level node, such as ``( (CODE {...}))``,
get no ID.  Annotald renumbers on every save, so that splits and merges never
leave stale or duplicate IDs.

Only files whose IDs already follow this scheme are renumbered (at least
half of their IDs are what reid would give; in IcePaHC, 62%
and more in every finished file, 0% in every file of other schemes).  Files
straight from a parser often have IDs of another kind, e.g. ``TEXT,5.3``
(page 5, sentence 3, numbered per page): those are kept exactly as they are.
"""

from __future__ import annotations

import collections
import re
from dataclasses import dataclass
from pathlib import Path

from .psd import Tree

_PAGE = re.compile(r"<P_([^>]+)>")
_ID = re.compile(r"^(.*),([^,]*)\.(\d+)$")


def id_leaf(t: Tree) -> Tree | None:
    for c in t.children:
        if c.is_leaf and c.label == "ID":
            return c
    return None


def id_text(t: Tree) -> str | None:
    leaf = id_leaf(t)
    return leaf.text if leaf else None


def wants_id(t: Tree) -> bool:
    return any(not c.is_leaf for c in t.children)


def name_from_filename(path: Path) -> str:
    parts = path.name.split(".")
    return ".".join(parts[:3]).upper() if len(parts) >= 4 else path.stem.upper()


def text_name(trees: list[Tree], path: Path) -> str:
    """The NAME the file's IDs use (the most common one), else from the
    file name."""
    names = collections.Counter()
    for t in trees:
        leaf = id_leaf(t)
        m = leaf and _ID.match(leaf.text)
        if m:
            names[m.group(1)] += 1
    return names.most_common(1)[0][0] if names else name_from_filename(path)


def uses_ids(trees: list[Tree]) -> bool:
    return any(id_leaf(t) for t in trees)


def _first_page(t: Tree) -> str | None:
    stack = [t]
    while stack:
        n = stack.pop()
        for s in (n.label, n.text or ""):
            m = _PAGE.search(s)
            if m:
                return m.group(1)
        stack.extend(reversed(n.children))
    return None


def expected_ids(trees: list[Tree], name: str) -> list[str | None]:
    page = ""
    out: list[str | None] = []
    for i, t in enumerate(trees, 1):
        p = _first_page(t)
        if p is not None:
            page = p
        out.append(f"{name},{page}.{i}" if wants_id(t) else None)
    return out


def reid(trees: list[Tree], name: str) -> None:
    """Give every tree its positional ID (in place)."""
    assign(trees, expected_ids(trees, name))


def assign(trees: list[Tree], new_ids: list[str | None]) -> None:
    """Give each tree its ID, or none (in place)."""
    for t, new in zip(trees, new_ids):
        leaf = id_leaf(t)
        if new is None:
            if leaf:
                t.children.remove(leaf)
        elif leaf:
            leaf.text = new
        else:
            t.children.append(Tree("ID", text=new))


def positional(trees: list[Tree], name: str) -> bool:
    """Do the file's IDs follow the reid scheme (so that renumbering on save
    keeps them, and only fixes what editing changed)?"""
    have = [(id_leaf(t).text if id_leaf(t) else None) for t in trees]
    n = sum(1 for h in have if h)
    same = sum(1 for h, e in zip(have, expected_ids(trees, name)) if h and h == e)
    return n > 0 and same * 2 >= n


def mode(trees: list[Tree], name: str) -> str | None:
    """"positional": renumbered on save (reid); "kept": another scheme, left
    exactly as it is; None: the file has no IDs."""
    if not uses_ids(trees):
        return None
    return "positional" if positional(trees, name) else "kept"


def check_kept(trees: list[Tree]) -> dict[int, str]:
    """Problems with IDs that are kept as they are (another scheme)."""
    problems: dict[int, str] = {}
    seen: dict[str, int] = {}
    for i, t in enumerate(trees):
        leaf = id_leaf(t)
        if leaf is None:
            if wants_id(t):
                problems[i] = "no ID"
        elif leaf.text in seen:
            problems[i] = f"duplicate ID (also tree {seen[leaf.text] + 1})"
        else:
            seen[leaf.text] = i
    return problems


def check(trees: list[Tree], name: str) -> dict[int, str]:
    """Problems with the IDs as they are in the file, by tree index."""
    problems: dict[int, str] = {}
    seen: dict[str, int] = {}
    for i, (t, want) in enumerate(zip(trees, expected_ids(trees, name))):
        leaf = id_leaf(t)
        have = leaf.text if leaf else None
        if have and have in seen:
            problems[i] = f"duplicate ID (also tree {seen[have] + 1}); will be renumbered"
        elif want and not have:
            problems[i] = "no ID; will get one when saved"
        elif have and not want:
            problems[i] = "ID on a tree that gets none; will be removed when saved"
        elif have != want:
            problems[i] = f"out of order; will become {want} when saved"
        if have:
            seen.setdefault(have, i)
    return problems


# --------------------------------------------------------------------------
# an ID for one tree, in a file whose IDs are kept as they are. Each scheme
# has a number that goes up by one; where it stands, and what is around it
# (a page, a recording time, the lines of a poem), differs.

_DIGITS = re.compile(r"\d+")
_LETTER = re.compile(r"[a-z]$")  # 72a, 72b: a sentence that became two trees


def _number(text: str, which: int) -> re.Match | None:
    found = list(_DIGITS.finditer(text))
    return found[which] if -len(found) <= which < len(found) else None


def _around(text: str, which: int) -> tuple[str, str]:
    m = _number(text, which)
    return text[:m.start()], text[m.end():]


@dataclass(frozen=True)
class Scheme:
    which: int  # of the numbers in an ID: -1 the last, 0 the first, ...
    by_tree: bool  # it counts every tree, also those that get no ID


def scheme(have: list[str | None]) -> Scheme | None:
    """Which number goes up by one from tree to tree, if one does nearly
    always. `have`: the ID of each tree of the file."""
    places = [(i, x) for i, x in enumerate(have) if x]
    for which in (-1, 0, 1, 2, 3):
        numbers = [(i, int(m.group()), x[m.end():]) for i, x in places if (m := _number(x, which))]
        if not numbers or len(numbers) < len(places) * 0.9:
            continue
        steps = [(b - a, j - i) for (i, a, x), (j, b, y) in zip(numbers, numbers[1:])
                 if not (a == b and x != y and _LETTER.fullmatch(y))]
        if len(steps) * 3 < len(numbers) - 1:
            continue
        if sum(up == 1 or up == trees for up, trees in steps) >= len(steps) * 0.9:
            apart = [(up, trees) for up, trees in steps if trees > 1]
            return Scheme(which, sum(up == trees for up, trees in apart) > sum(up == 1 for up, trees in apart))
    return None


def suggest(have: list[str | None], wants: list[bool], at: int, how: Scheme) -> tuple[str | None, bool]:
    """(an ID for the tree `at` that changes no other, whether the part
    around its number is only a guess), or (None, False) if no number is free."""
    def near(places):
        return next((i for i in places if have[i] and _number(have[i], how.which)), None)

    def steps(a: int, b: int) -> int:
        return b - a if how.by_tree else sum(wants[i] for i in range(a + 1, b + 1) if i != b) + 1

    before, after = near(range(at - 1, -1, -1)), near(range(at + 1, len(have)))
    value = lambda i: int(_number(have[i], how.which).group())
    if before is not None:
        like, number = before, value(before) + steps(before, at)
        m = _number(have[before], how.which)
        if after is not None and number >= value(after) >= value(before):
            return None, False
        other = after if after is not None else near(range(before - 1, -1, -1))
    elif after is not None:
        like, number = after, value(after) - steps(at, after)
        if number < 1:
            return None, False
        other = near(range(after + 1, len(have)))
    else:
        return None, False
    m = _number(have[like], how.which)
    around = lambda i: _without_letter(_around(have[i], how.which))
    new = _with_number(have[like], m, number, around(like)[1])
    if new in have:
        return None, False
    return new, other is not None and around(other) != around(like)


def _without_letter(around: tuple[str, str]) -> tuple[str, str]:
    return (around[0], "") if _LETTER.fullmatch(around[1]) else around


def _with_number(like: str, m: re.Match, number: int, last: str | None = None) -> str:
    width = len(m.group()) if m.group()[0] == "0" else 1
    return f"{like[:m.start()]}{number:0{width}d}{like[m.end():] if last is None else last}"


def short(text: str, how: Scheme) -> str:
    """The number of an ID, with its letter: 72b."""
    m = _number(text, how.which)
    return text if m is None else m.group() + (text[m.end():] if _LETTER.fullmatch(text[m.end():]) else "")


def around(text: str, how: Scheme) -> tuple[str, str] | None:
    """What is before and after the number (not its letter)."""
    return _without_letter(_around(text, how.which)) if _number(text, how.which) else None


# --------------------------------------------------------------------------
# new IDs for more than one tree of such a file

@dataclass(frozen=True)
class Choice:
    """What a tree without an ID of its own gets: "before", "after": a letter,
    as a part of the same sentence as the tree before or after it (72 and this
    become 72a and 72b); "file": a number, and the whole file is numbered
    through. `like`: for "file", an ID with what goes around the number."""
    kind: str
    like: str | None = None


def uses_letters(have: list[str | None]) -> bool:
    """Is there a sentence of several trees in it, 72a and 72b?"""
    known = [x for x in have if x]
    return any(x[-1:] == "a" and y[-1:] == "b" and x[:-1] == y[:-1] and x[-2:-1].isdigit()
               for x, y in zip(known, known[1:]))


@dataclass
class _Place:
    """A tree whose ID has the number."""
    tree: int
    number: int
    first: str
    last: str

    def same_sentence(self, other: "_Place") -> bool:
        """For two that follow each other."""
        letters = [bool(_LETTER.fullmatch(x.last)) for x in (self, other)]
        return (self.number == other.number and self.first == other.first and any(letters)
                and all(letter or not x.last for letter, x in zip(letters, (self, other))))


def _places(have: list[str | None], which: int) -> list[_Place]:
    return [_Place(i, int(m.group()), x[:m.start()], x[m.end():])
            for i, x in enumerate(have) if x and (m := _number(x, which))]


def _sentences(places: list[_Place]) -> list[list[_Place]]:
    out: list[list[_Place]] = []
    for p in places:
        if out and out[-1][-1].same_sentence(p):
            out[-1].append(p)
        else:
            out.append([p])
    return out


def _same_sentence(have: list[str | None], wants: list[bool], at: int, how: Scheme, kind: str) -> dict[int, str]:
    """{tree: new ID} if the tree `at` is a part of the sentence before or
    after it; {} if that cannot be."""
    groups = _sentences(_places(have, how.which))
    inside = next((g for g in groups if g[0].tree < at < g[-1].tree), None)
    if inside:
        group = inside if kind == "before" else None
    elif kind == "before":
        group = next((g for g in reversed(groups) if g[-1].tree < at), None)
    else:
        group = next((g for g in groups if g[0].tree > at), None)
    if not group:
        return {}
    near = max((p.tree for p in group if p.tree < at), default=group[0].tree)
    if any(wants[i] and not have[i] for i in range(min(near, at) + 1, max(near, at))):
        return {}  # another tree without an ID is between them
    letters = [p.last for p in group]
    alphabet = "abcdefghijklmnopqrstuvwxyz"
    stem = lambda p: _with_number(have[p.tree], _number(have[p.tree], how.which), p.number, "")
    if letters == [""] or letters == list(alphabet[:len(letters)]):
        if len(group) == len(alphabet):
            return {}
        trees = sorted([*(p.tree for p in group), at])
        stems = {p.tree: stem(p) for p in group}
        new = {i: stems.get(i, stem(group[0])) + letter for i, letter in zip(trees, alphabet)}
    elif kind == "after" and re.fullmatch("[b-z]", letters[0]):  # 72b, whose 72a is this tree
        new = {at: stem(group[0]) + chr(ord(letters[0]) - 1)}
    elif kind == "before" and all(x == "" or _LETTER.fullmatch(x) for x in letters):
        # 34a 34b 34b, or 31 31b: the others stay as they are
        last = next(p.last for p in group if p.tree == near)
        then = next((p.last for p in group if p.tree > at), "{")  # comes after z
        free = [x for x in alphabet if last < x < then and x not in letters]
        new = {at: stem(group[0]) + free[0]} if free else {}
    else:
        return {}
    rest = {x for i, x in enumerate(have) if x and i not in new}
    return {} if rest & set(new.values()) else {i: x for i, x in new.items() if x != have[i]}


def _whole_file(have: list[str | None], wants: list[bool], how: Scheme, given: dict[int, str | None]) -> list[str | None] | None:
    """Every number new, one up from sentence to sentence, from the file's
    own first number. `given`: trees that get an ID now, and what is around the
    number in it. A number is left free for the others without one. Where the numbers of the file
    start again (at another text in it), they still do."""
    groups = _sentences(_places(have, how.which))
    if not groups:
        return None
    inside = {i for g in groups for i in range(g[0].tree + 1, g[-1].tree)}
    if inside & set(given):
        return None
    of_tree = {p.tree: (g, k) for k, g in enumerate(groups) for p in g}

    def starts_again(k: int) -> bool:
        if not 0 < k < len(groups) - 1:
            return False
        before, this, after = groups[k - 1][-1], groups[k][0], groups[k + 1][0]
        return this.number < before.number and after.number == this.number + 1 and this.first != before.first

    # the place of each in the count
    slot, count, slots = {}, -1, {}
    for i in range(len(have)):
        if i in of_tree:
            g, _ = of_tree[i]
            if g[0].tree == i or how.by_tree:
                count += 1
                slot[id(g)] = count
            slots[i] = slot[id(g)]
        elif how.by_tree or i in given or (wants[i] and not have[i] and i not in inside):
            count += 1
            slots[i] = count
    first = groups[0][0]
    base = max(first.number - slots[first.tree], min(first.number, 1))
    out = list(have)
    like = None
    for i in range(len(have)):
        if i in of_tree:
            g, k = of_tree[i]
            if g[0].tree == i and starts_again(k):
                base = g[0].number - slots[i]
            out[i] = _with_number(have[i], _number(have[i], how.which), base + slots[i])
            like = have[i]
        elif i in given:
            x = given[i] or like or have[first.tree]
            m = _number(x, how.which)
            if not m:
                return None
            last = x[m.end():]
            out[i] = _with_number(x, m, base + slots[i], "" if _LETTER.fullmatch(last) else last)
    twice = lambda xs: len([x for x in xs if x]) - len({x for x in xs if x})
    return out if twice(out) <= twice(have) else None


def choose(have: list[str | None], wants: list[bool], how: Scheme,
           choices: dict[int, Choice]) -> tuple[list[str | None], set[int]]:
    """The ID of every tree with these choices made, and which of them could
    be. `have`: the IDs as they are; those of the trees that choose do not count."""
    out = [None if i in choices else x for i, x in enumerate(have)]
    wants = [x or i in choices for i, x in enumerate(wants)]
    made = set()
    for at in sorted(choices):
        if choices[at].kind != "file" and (new := _same_sentence(out, wants, at, how, choices[at].kind)):
            for i, x in new.items():
                out[i] = x
            made.add(at)
    given = {i: c.like for i, c in choices.items() if c.kind == "file"}
    if given and (new := _whole_file(out, wants, how, given)):
        out = new
        made |= set(given)
    for i in set(choices) - made:
        out[i] = have[i]
    return out, made


def parts(text: str) -> tuple[str, str] | None:
    """NAME and PAGE of an ID of the form NAME,PAGE.N."""
    m = _ID.match(text)
    return (m.group(1), m.group(2)) if m else None


def renumbered(have: list[str | None], wants: list[bool]) -> list[str | None] | None:
    """Every ID of a file with a scheme of its own, numbered through: only the
    numbers change. A tree without an ID gets one if the IDs before and after it
    have the same around the number (with only one of them: as that). None if
    the file has no such scheme."""
    how = scheme(have)
    if how is None:
        return None
    given: dict[int, str | None] = {}
    known = [(i, x) for i, x in enumerate(have) if x and _number(x, how.which)]
    for i, x in enumerate(have):
        if x or not wants[i]:
            continue
        before = next((y for j, y in reversed(known) if j < i), None)
        after = next((y for j, y in known if j > i), None)
        if len({around(y, how) for y in (before, after) if y}) == 1:
            given[i] = before or after
    return _whole_file(have, wants, how, given)


def pages(trees: list[Tree]) -> list[str]:
    """The page that the positional ID of each tree has."""
    out, page = [], ""
    for t in trees:
        page = _first_page(t) or page
        out.append(page)
    return out
