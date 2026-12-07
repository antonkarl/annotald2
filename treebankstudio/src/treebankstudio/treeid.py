"""Matching trees by their ID, or by their number in the corpus.

Four places, one meaning:

    where:                     tree id PATTERN        tree treeid PATTERN
    a line of any section      PATTERN inid           PATTERN !inid
    a logic line or filter     tree.id == PATTERN     tree.treeid < 100
    meta:                      tree id                (the column)

``id`` is the string in the tree's ID node ('1150.FIRSTGRAMMAR.SCI-LIN,.53');
a tree without one has the empty string. ``treeid`` is the tree's number in
the index, counted through the whole corpus (the treeid column), not the
number inside the ID.

A pattern is a regular expression for the whole string, as everywhere. An ID
written out also matches itself, character by character, whatever it would
mean as a regular expression: YCOE's IDs have '+' and square
brackets ('coaelhom,+AHom_1:1.2' as a regular expression does not match that ID).
The same for IDs separated by '|'.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

COLUMNS = ("id", "treeid")
NAMES = {"id": "the tree's ID", "treeid": "the tree's treeid"}


@dataclass(frozen=True)
class TreePattern:
    what: str               # 'id' or 'treeid'
    text: str               # without quotes and '!'
    nocase: bool = False

    def error(self) -> str | None:
        """Why the text is no regular expression, or None. Not yet a
        mistake: it can still be an ID written out."""
        try:
            re.compile(self.text)
        except re.error as e:
            return str(e)
        return None

    def matcher(self):
        """value -> bool."""
        fold = str.lower if self.nocase else str
        literal = {fold(x) for x in [self.text, *self.text.split("|")] if x}
        if self.error() is not None:
            return lambda v: fold(v) in literal
        rx = re.compile(f"(?:{self.text})", re.I if self.nocase else 0).fullmatch
        return lambda v: rx(v) is not None or fold(v) in literal


def ranges(hits: bytes | bytearray) -> list[tuple[int, int]]:
    """The runs of 1s, as (first, last)."""
    out = []
    i = hits.find(1)
    while i >= 0:
        j = hits.find(0, i)
        j = len(hits) if j < 0 else j
        out.append((i, j - 1))
        i = hits.find(1, j)
    return out


MAX_RUNS = 30


def trees_sql(column: str, hits: bytes | bytearray) -> str:
    """SQL condition: the tree number in ``column`` is one of those marked in
    ``hits``. A plain expression, not a subquery: the database then tests it
    while it reads the nodes, wherever it stands in the query. As a subquery
    after the other conditions it was left for last, and one query with four
    IDs and 'ccommands' filled the disk. Many runs of trees go in as a
    string of bits (as a list of constants, 85,000 trees took 0.6 s to plan)."""
    runs = ranges(hits)
    if not runs:
        return "FALSE"
    if len(runs) <= MAX_RUNS:
        return "(" + " OR ".join(f"{column} BETWEEN {a} AND {b}" for a, b in runs) + ")"
    lo, hi = runs[0][0], runs[-1][1]
    bits = hits[lo:hi + 1].translate(b"01" + bytes(254)).decode("ascii")
    # CASE: get_bit is an error outside the string
    return (f"({column} BETWEEN {lo} AND {hi} AND CASE WHEN {column} BETWEEN {lo} AND {hi} "
            f"THEN get_bit('{bits}'::BIT, ({column} - {lo})::INTEGER) = 1 ELSE FALSE END)")
