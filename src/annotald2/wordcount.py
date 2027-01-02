"""annotald2 --wordcount FILES: how many words and punctuation marks there are in
files of trees. What counts as a word is in psd.count: the number in the title
of Annotald's page is the same."""

from __future__ import annotations

import sys
from pathlib import Path

from .errors import reason
from .formatcheck import shown
from .psd import Counts, PsdError, count, parse
from .server import read_text


def run(files: list[Path], plain: bool = False) -> int:
    """Print the report, or with `plain` only the total. Returns 1 if a file
    cannot be read; it is not counted."""
    found: list[tuple[Path, Counts]] = []
    failed: list[tuple[Path, str]] = []
    total, trees = Counts(), 0
    progress = sys.stderr.isatty() and len(files) > 1
    for i, path in enumerate(files, 1):
        if progress:
            print(f"\rFile {i:,} of {len(files):,} ", end="", file=sys.stderr, flush=True)
        try:
            roots = parse(read_text(path))
            n = count(roots)
        except RecursionError:
            failed.append((path, "a tree has too many levels (are closing brackets missing?)"))
        except PsdError as e:
            failed.append((path, str(e)))
        except OSError as e:
            failed.append((path, reason(e)))
        else:
            found.append((path, n))
            total.add(n)
            trees += len(roots)
    if progress:
        print("\r" + " " * 40 + "\r", end="", file=sys.stderr, flush=True)

    if plain:
        print(total.words + total.punctuation)
    elif found:
        _report(found, total, trees)
    if failed:
        out = sys.stderr if plain else sys.stdout
        print(f"{'' if plain else chr(10)}Not counted, because of an error ({len(failed):,} file{'s' * (len(failed) != 1)}):", file=out)
        for path, why in failed:
            print(f"  {shown(path)}: {why}", file=out)
    return 1 if failed else 0


def _report(found: list[tuple[Path, Counts]], total: Counts, trees: int) -> None:
    rows = [(shown(p), n.words + n.punctuation, n.words, n.punctuation) for p, n in found]
    both = total.words + total.punctuation
    width = max(len("file"), *(len(r[0]) for r in rows))
    w = max(len(f"{both:,}"), len("total"))
    print(f"{'file':{width}}  {'total':>{w}}  {'words':>{w}}  punctuation")
    for name, *n in rows:
        print(f"{name:{width}}  {n[0]:{w},}  {n[1]:{w},}  {n[2]:11,}")
    print(f"\nTotal: {both:,} words and punctuation marks in {len(found):,} file{'s' * (len(found) != 1)} "
          f"({trees:,} tree{'s' * (trees != 1)})")
    for name, n in (("words", total.words), ("punctuation", total.punctuation)):
        print(f"  {name:11}  {n:{w},}")
    print("Not counted:")
    for name, n in (("empty categories", total.empty), ("CODE nodes", total.code),
                    ("line breaks and notes", total.other)):
        if n or name != "line breaks and notes":
            print(f"  {name:21}  {n:{w},}")
