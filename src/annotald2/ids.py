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
        letter = have[before][m.end():]
        if not _LETTER.fullmatch(letter):
            letter = ""
        if after is not None and number >= value(after) >= value(before):
            # after 72b comes 72c, if 73 is taken
            new = have[before][:-1] + chr(ord(letter) + 1) if letter and letter < "z" else None
            return (new, True) if new and new not in have else (None, False)
        if letter:
            new = have[before][:m.start()] + str(number)
            return (new, True) if new not in have else (None, False)
        other = after if after is not None else near(range(before - 1, -1, -1))
    elif after is not None:
        like, number = after, value(after) - steps(at, after)
        if number < 1:
            return None, False
        other = near(range(after + 1, len(have)))
    else:
        return None, False
    m = _number(have[like], how.which)
    first, last = _around(have[like], how.which)
    new = f"{first}{number:0{len(m.group()) if m.group()[0] == '0' else 1}d}{last}"
    if new in have:
        return None, False
    return new, other is not None and _around(have[other], how.which) != (first, last)


def pages(trees: list[Tree]) -> list[str]:
    """The page that the positional ID of each tree has."""
    out, page = [], ""
    for t in trees:
        page = _first_page(t) or page
        out.append(page)
    return out
