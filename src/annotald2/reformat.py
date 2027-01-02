"""annotald2 --reformat WHAT FILES: correct one thing in many files, without
the browser.

Only the trees that change are written anew, in the layout of their file;
everything else in a file stays byte for byte, also what saving in the browser
would renumber (IDs, but with "reid", and coindices). Before a file is written, the new text is
read again and compared with the old one. A file that cannot be read in full is
left alone.
"""

from __future__ import annotations

import collections
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import ids
from .errors import reason
from .formatcheck import _base, is_punctuation, low_punctuation, shown
from .psd import Layout, PsdError, Tree, canon, format_tree, id_on_last_line, parse, walk
from .server import disk_sig, main_newline, read_text, write_text


@dataclass
class Result:
    text: str  # the file's new text
    trees: int = 0  # how many changed
    marks: int = 0  # punctuation moved
    says: str = ""  # what is said about the file
    new: tuple[str, ...] = ()  # its IDs, if they were given anew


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
    text = "".join(out) + src[pos:]
    if changed and not only_punctuation_moved(src, text, labels):
        raise PsdError("more than punctuation would change; please report this")
    return Result(text, changed, marks, f"{_count(marks, 'mark')} in {_count(changed, 'tree')}")


def _count(n: int, what: str) -> str:
    return f"{n:,} {what}{'s' * (n != 1)}"


# --------------------------------------------------------------------------
# new IDs for a whole file


def _wrapped(t: Tree) -> Tree:
    """The tree with the outer bracket; an ID in its phrase moves up to it."""
    if not t.label:
        return t
    own = None if t.is_leaf else ids.id_leaf(t)
    top = t if own is None else Tree(t.label, [c for c in t.children if c is not own])
    return Tree("", [top, own] if own else [top])


def new_ids(trees: list[Tree], path: Path) -> list[str | None]:
    """The ID of each tree when the whole file is numbered anew.

    NAME,PAGE.N, as saving gives it, in a file without IDs and in one whose
    IDs have that form, also if their numbers are now wrong throughout, as when
    parts that were numbered each by itself have been joined. NAME is the one the IDs
    have; if they have several, or none, it comes from the file name. In a file
    with IDs of another form, only the numbers change (ids.renumbered)."""
    have = [ids.id_text(t) for t in trees]
    found = [(m, page) for x, page in zip(have, ids.pages(trees)) if x and (m := ids.parts(x))]
    known = sum(1 for x in have if x)
    # the page must be the one in the text, or it would be lost
    good = sum(m[1] in ("", page) for m, page in found)
    if good >= known * 0.9:
        names = {m[0] for m, _ in found}
        return ids.expected_ids(trees, names.pop() if len(names) == 1 else ids.name_from_filename(path))
    new = ids.renumbered(have, [ids.wants_id(t) for t in trees])
    if new is None:
        raise PsdError("its IDs are not numbered in a way that Annotald knows")
    return new


def _own_id_at(src: str, t: Tree, own: Tree) -> tuple[int, int]:
    """Where the tree's ID node is in the text."""
    for n, m in zip(walk(t), re.compile(r"\(").finditer(src, *t.span)):
        if n is own:
            return m.start(), src.index(")", m.start()) + 1
    raise AssertionError("the tree does not have this node")


def reid(src: str, path: Path) -> Result:
    """The text of a file with every ID new."""
    trees = parse(src)
    whole = [_wrapped(t) for t in trees]
    new = new_ids(whole, path)
    layout, newline = Layout.detect(re.sub(r"\r\n?", "\n", src)), main_newline(src)
    out, pos = [], 0
    changed = 0
    for t, w, x in zip(trees, whole, new):
        own = ids.id_leaf(w)
        if x == (own and own.text):
            continue
        changed += 1
        if t.label:  # the ID needs the outer bracket
            a, b = t.span
            ids.assign([w], [x])
            text = format_tree(w, layout.tabs, layout.inline)
            text = (id_on_last_line(text) if layout.id_inline else text).replace("\n", newline)
        elif own:
            a, b = _own_id_at(src, t, own)
            text = f"(ID {x})" if x else ""
            if not x:
                a = len(src[:a].rstrip())
        else:
            a = b = len(src[:t.span[1] - 1].rstrip())
            text = (" " if layout.id_inline else newline + "  ") + f"(ID {x})"
        out += [src[pos:a], text]
        pos = b
    text = "".join(out) + src[pos:]
    after = [_wrapped(t) for t in parse(text)]
    if [ids.id_text(t) for t in after] != new or ([canon(t, skip_id=True) for t in after]
                                                  != [canon(t, skip_id=True) for t in whole]):
        raise PsdError("more than the IDs would change; please report this")
    known = [x for x in new if x]
    says = f"{changed:,} of {_count(len(known), 'ID')} new" + (f", {known[0]} to {known[-1]}" if known else "")
    if without := sum(1 for t, x in zip(after, new) if not x and ids.wants_id(t)):
        says += f"; {_count(without, 'tree')} still without (the page or time in the ID is not known)"
    if twice := len(known) - len(set(known)):
        says += f"; {_count(twice, 'ID')} still repeated"
    return Result(text, changed, says=says, new=tuple(known))


# --------------------------------------------------------------------------

WHAT = ("punctuation", "reid")


def run(what: str, files: list[Path], labels: set[str], dry_run: bool = False) -> int:
    """Correct the files, and say what changed in each. Returns 1 if there is
    one that could not be corrected."""
    done: list[tuple[Path, Result]] = []
    failed: list[tuple[Path, str]] = []
    in_file: dict[str, list[Path]] = collections.defaultdict(list)  # an ID, and the files that have it
    progress = sys.stderr.isatty() and len(files) > 1
    for i, path in enumerate(files, 1):
        if progress:
            print(f"\rFile {i:,} of {len(files):,} ", end="", file=sys.stderr, flush=True)
        try:
            sig = disk_sig(path)
            src = read_text(path)
            result = reid(src, path) if what == "reid" else punctuation(src, labels)
            if result.trees and not dry_run:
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
            for x in set(result.new):
                in_file[x].append(path)
            if result.trees:
                done.append((path, result))
    if progress:
        print("\r" + " " * 40 + "\r", end="", file=sys.stderr, flush=True)

    width = max((len(shown(p)) for p, _ in done), default=0)
    for path, r in done:
        print(f"{shown(path):{width}}  {r.says}")
    if done:
        would = "would be " if dry_run else ""
        trees = sum(r.trees for _, r in done)
        if what == "reid":
            print(f"\n{_count(trees, 'ID')} {would}changed, in {len(done):,} of {_count(len(files), 'file')}.")
        else:
            print(f"\n{_count(sum(r.marks for _, r in done), 'punctuation mark')} {would}moved up, in "
                  f"{_count(trees, 'tree')} of {len(done):,} of {_count(len(files), 'file')}.")
        if not dry_run:
            print("Each of these files is kept as it was, with .bak after its name.")
        else:
            print("Nothing was written." + (" To see each mark: --format-check --list --all --only low-punctuation"
                                            if what == "punctuation" else ""))
    else:
        nothing = "No IDs to change" if what == "reid" else "No punctuation to move up"
        print(f"{nothing} in {_count(len(files) - len(failed), 'file')}.")
    changed = {p for p, _ in done}
    shared = [(x, where) for x, where in in_file.items() if len(where) > 1 and changed & set(where)]
    if shared:
        x, where = shared[0]
        print(f"\nWarning: {_count(len(shared), 'ID')} {'is' if len(shared) == 1 else 'are'} in more than one of the files, such as "
              f"{x} in {shown(where[0])} and {shown(where[1])}.")
    if failed:
        print(f"\nNot changed, because of an error ({_count(len(failed), 'file')}):")
        for path, why in failed:
            print(f"  {shown(path)}: {why}")
    return 1 if failed else 0
