"""annotald2 --reformat WHAT FILES: correct one thing in many files, without
the browser.

Only the trees that change are written anew, in the layout of their file;
everything else in a file stays byte for byte, also IDs and coindices that
saving in the browser would renumber. Before a file is written, the new text is
read again and compared with the old one. A file that cannot be read in full is
left alone.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .errors import reason
from .formatcheck import _base, is_punctuation, low_punctuation, shown
from .psd import Layout, PsdError, Tree, canon, format_tree, id_on_last_line, parse, walk
from .server import disk_sig, main_newline, read_text, write_text

WHAT = ("punctuation",)


@dataclass
class Result:
    text: str  # the file's new text
    marks: int = 0
    trees: int = 0  # how many changed


def raise_punctuation(t: Tree, labels: set[str]) -> None:
    """Move every mark that low_punctuation is certain of as high as it goes
    (in place): what model.js's raisePunctuation does to one mark."""
    def look(n: Tree, top: bool) -> tuple[list[Tree], list[Tree]]:
        """Raise the marks below n; take off and return those at its edges."""
        kids: list[Tree] = []
        for c in n.children:
            before, after = ([], []) if c.is_leaf else look(c, False)
            kids += [*before, c, *after]
        i, j = 0, len(kids)
        if not top and _base(n.label) != "META" and not all(is_punctuation(c, labels) for c in kids):
            while is_punctuation(kids[i], labels):
                i += 1
            while is_punctuation(kids[j - 1], labels):
                j -= 1
        n.children = kids[i:j]
        return kids[:i], kids[j:]

    for c in [t] if t.label else t.children:
        if not c.is_leaf:
            look(c, True)


def _leaves(t: Tree) -> list[tuple[str, str]]:
    return [(n.label, n.text) for n in walk(t) if n.is_leaf]


def _without_punctuation(t: Tree, labels: set[str]) -> str:
    def bare(n: Tree) -> Tree:
        return n if n.is_leaf else Tree(n.label, [bare(c) for c in n.children if not is_punctuation(c, labels)])
    return canon(bare(t))


def only_punctuation_moved(old: str, new: str, labels: set[str]) -> bool:
    """The same words, marks and empty categories in the same order, and the
    same trees but for where the punctuation is attached."""
    before, after = parse(old), parse(new)
    return len(before) == len(after) and all(
        _leaves(a) == _leaves(b) and _without_punctuation(a, labels) == _without_punctuation(b, labels)
        for a, b in zip(before, after))


def punctuation(src: str, labels: set[str]) -> Result:
    """The text of a file with its punctuation attached high."""
    layout = None
    out, pos = [], 0
    marks = changed = 0
    for t in parse(src):
        n = sum(1 for *_, certain in low_punctuation(t, labels) if certain)
        if not n:
            continue
        if layout is None:
            layout, newline = Layout.detect(re.sub(r"\r\n?", "\n", src)), main_newline(src)
        raise_punctuation(t, labels)
        text = format_tree(t, layout.tabs, layout.inline)
        if layout.id_inline:
            text = id_on_last_line(text)
        out += [src[pos:t.span[0]], text.replace("\n", newline)]
        pos = t.span[1]
        marks += n
        changed += 1
    return Result("".join(out) + src[pos:], marks, changed)


def _count(n: int, what: str) -> str:
    return f"{n:,} {what}{'s' * (n != 1)}"


def run(files: list[Path], labels: set[str], dry_run: bool = False) -> int:
    """Correct the files, and say what changed in each. Returns 1 if there is
    one that could not be corrected."""
    done: list[tuple[Path, Result]] = []
    failed: list[tuple[Path, str]] = []
    progress = sys.stderr.isatty() and len(files) > 1
    for i, path in enumerate(files, 1):
        if progress:
            print(f"\rFile {i:,} of {len(files):,} ", end="", file=sys.stderr, flush=True)
        try:
            sig = disk_sig(path)
            src = read_text(path)
            result = punctuation(src, labels)
            if not result.trees:
                continue
            if not only_punctuation_moved(src, result.text, labels):
                raise PsdError("more than punctuation would change; please report this")
            if not dry_run:
                if disk_sig(path) != sig:
                    raise PsdError("it was changed by another program at the same time")
                write_text(path, result.text)
        except RecursionError:
            failed.append((path, "a tree has too many levels (are closing brackets missing?)"))
        except PsdError as e:
            failed.append((path, str(e)))
        except OSError as e:
            failed.append((path, reason(e)))
        else:
            done.append((path, result))
    if progress:
        print("\r" + " " * 40 + "\r", end="", file=sys.stderr, flush=True)

    width = max((len(shown(p)) for p, _ in done), default=0)
    for path, r in done:
        print(f"{shown(path):{width}}  {_count(r.marks, 'mark')} in {_count(r.trees, 'tree')}")
    if done:
        marks, trees = (sum(getattr(r, x) for _, r in done) for x in ("marks", "trees"))
        print(f"\n{_count(marks, 'punctuation mark')} {'would be ' if dry_run else ''}moved up, in "
              f"{_count(trees, 'tree')} of {len(done):,} of {_count(len(files), 'file')}.")
        print("Nothing was written. To see each mark: --format-check --list --all --only low-punctuation" if dry_run else
              "Each of these files is kept as it was, with .bak after its name.")
    else:
        print(f"No punctuation to move up in {_count(len(files) - len(failed), 'file')}.")
    if failed:
        print(f"\nNot changed, because of an error ({_count(len(failed), 'file')}):")
        for path, why in failed:
            print(f"  {shown(path)}: {why}")
    return 1 if failed else 0
