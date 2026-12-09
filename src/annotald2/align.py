"""Which tree of a file is which after editing.

Saving writes unchanged trees back as they were, and comments between trees
back in front of the tree they stood before. Most trees can be told apart by
their content, but a text may have the same one several times ("Amen."), so
they are matched in order, as in a diff.
"""

from __future__ import annotations

import bisect
import collections
from difflib import SequenceMatcher

SMALL = 1_000_000  # comparisons: stretches up to this size are compared in full


def _ordered(pairs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The most pairs (by their first member) whose second members ascend too."""
    ends: list[int] = []  # the last second member of the best run of each length
    where: list[int] = []  # and which pair it is in
    before: list[int | None] = []
    for k, (_, y) in enumerate(pairs):
        n = bisect.bisect_left(ends, y)
        before.append(where[n - 1] if n else None)
        ends[n:n + 1] = [y]
        where[n:n + 1] = [k]
    out = []
    k = where[-1] if where else None
    while k is not None:
        out.append(pairs[k])
        k = before[k]
    return out[::-1]


def match(old: list, new: list) -> list[tuple[int, int]]:
    """Pairs (index in old, index in new) of equal items, in ascending order
    on both sides."""
    out = []
    todo = [(0, len(old), 0, len(new))]
    while todo:
        a, b, c, d = todo.pop()
        while a < b and c < d and old[a] == new[c]:
            out.append((a, c))
            a, c = a + 1, c + 1
        while a < b and c < d and old[b - 1] == new[d - 1]:
            b, d = b - 1, d - 1
            out.append((b, d))
        if a == b or c == d:
            continue
        # items that occur once on both sides are fixed points
        n_old, n_new = collections.Counter(old[a:b]), collections.Counter(new[c:d])
        place = {x: j for j, x in enumerate(new[c:d], c) if n_new[x] == 1 and n_old.get(x) == 1}
        fixed = _ordered([(i, place[x]) for i, x in enumerate(old[a:b], a) if x in place])
        if not fixed and (b - a) * (d - c) > SMALL:
            # a long stretch where everything is repeated: the first with the
            # first, the second with the second ...
            places = collections.defaultdict(collections.deque)
            for j, x in enumerate(new[c:d], c):
                places[x].append(j)
            fixed = _ordered([(i, places[x].popleft()) for i, x in enumerate(old[a:b], a) if places.get(x)])
        if fixed:
            out.extend(fixed)
            i, j = a, c
            for x, y in [*fixed, (b, d)]:
                todo.append((i, x, j, y))
                i, j = x + 1, y + 1
        elif (b - a) * (d - c) <= SMALL:  # else they have nothing in common
            for i, j, n in SequenceMatcher(None, old[a:b], new[c:d], autojunk=False).get_matching_blocks():
                out.extend((a + i + k, c + j + k) for k in range(n))
    return sorted(out)


def match_trees(old: list[tuple[str, str | None]], new: list[tuple[str, str | None]]) -> dict[int, int]:
    """For the trees (content, ID) of a file before and after editing: new
    index -> old index of the same tree. Trees that also have the same ID
    come first; the others are matched between them."""
    sure = match(old, new)
    out = {j: i for i, j in sure}
    i, j = 0, 0
    for x, y in [*sure, (len(old), len(new))]:
        if x > i and y > j:
            for p, q in match([k for k, _ in old[i:x]], [k for k, _ in new[j:y]]):
                out[j + q] = i + p
        i, j = x + 1, y + 1
    return out


def place_comments(gaps: list[int], old_ids: list[str | None], new_ids: list[str | None],
                   same: dict[int, int]) -> dict[int, int]:
    """For comments in front of the old trees `gaps`: old index -> the index
    of the new tree they belong in front of (len(new_ids): after the last).
    If the tree was edited: the place after the tree before it, or where its
    ID is now, with the trees split off in front of it. They stay in order."""
    now = {i: j for j, i in same.items()}
    known = sorted(now)
    by_id = {x: j for j, x in enumerate(new_ids) if x}
    out: dict[int, int] = {}
    least = 0
    for i in gaps:
        if i in now:
            j = now[i]
        elif i - 1 in now:
            j = now[i - 1] + 1
        else:
            k = bisect.bisect_left(known, i)
            lo = now[known[k - 1]] + 1 if k else 0
            hi = now[known[k]] if k < len(known) else len(new_ids)
            j = by_id.get(old_ids[i], -1) if old_ids[i] else -1
            if lo <= j <= hi:
                while j > lo and j - 1 not in same and not new_ids[j - 1]:
                    j -= 1
            else:
                j = min(hi, lo + i - (known[k - 1] + 1 if k else 0))
        least = out[i] = max(least, j)
    return out
