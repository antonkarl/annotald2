"""Links from trees to the pages of their edition online.

An edition file, editions/<name>.toml (made with tools/edalign), names the
edition, the URL of a page ({id}), and for each page that holds the text,
in reading order: its id, printed number, the first tree that starts on
it (none if it has only the end of a tree) and whether it begins inside a
tree. Nothing of the edition is copied: the site only links to the pages.

A text file, editions/<corpus>-texts.toml (a list `texts`), describes each
text and the edition it was taken from, for the "About this text" panel;
only entries with status "read" or "ok" are shown.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

REF = re.compile(r"^(?P<text>.+),\.(?P<n>\d+)$")


def tree_pages(pages: list[dict], last: int) -> dict[int, list[int]]:
    """Tree number -> indexes (into pages) of the pages it is on; ``last``
    is the text's last tree."""
    out: dict[int, list[int]] = {}
    starts = [(i, p["first"]) for i, p in enumerate(pages) if p.get("first")]
    # a tree starts on the page with the highest first tree not above it
    for k, (i, first) in enumerate(starts):
        for n in range(first, starts[k + 1][1] if k + 1 < len(starts) else last + 1):
            out[n] = [i]
    # a page that begins inside a tree carries the tree just before the
    # next tree that starts (on that page, or a later one)
    for j, p in enumerate(pages):
        if p.get("carry"):
            nxt = next((q["first"] for q in pages[j:] if q.get("first")), None)
            carried = (nxt - 1) if nxt else last
            if carried in out:
                out[carried].append(j)
    return out


SHOWN = ("read", "ok")
# what the panel gets of an entry (not status, changes, issues)
PUBLIC = ("title", "author", "date", "edition", "also", "notes", "sample", "links")


class Editions:
    def __init__(self, root: Path):
        self.sets: dict[tuple[str, str], dict] = {}     # (corpus, TEXT ID) -> edition
        self.texts: dict[tuple[str, str], dict] = {}    # (corpus, file stem) -> text entry
        for path in sorted((Path(root) / "editions").glob("*.toml")):
            d = tomllib.loads(path.read_text(encoding="utf-8"))
            if "texts" in d:
                for t in d["texts"]:
                    if t.get("status") in SHOWN:
                        self.texts[(d["corpus"], t["file"])] = {k: t[k] for k in PUBLIC if k in t}
                continue
            d["trees"] = tree_pages(d["pages"], d["last"])
            self.sets[(d["corpus"], d["text"].upper())] = d

    @staticmethod
    def _stem(file: str) -> str:
        return file[:-4] if file.endswith(".psd") else file

    def has_text(self, corpus: str, file: str) -> bool:
        return (corpus, self._stem(file)) in self.texts

    def text(self, corpus: str, file: str) -> dict | None:
        """The "About this text" entry of a text (by its file name), if shown."""
        return self.texts.get((corpus, self._stem(file)))

    def link(self, corpus: str, ref: str | None) -> dict | None:
        """{"label", "title", "pages": [{"page", "url"}]} for one tree, or None."""
        m = REF.match(ref or "")
        if not m:
            return None
        d = self.sets.get((corpus, m["text"].upper()))
        if d is None:
            return None
        found = d["trees"].get(int(m["n"]))
        if not found:
            return None
        pages = [{"page": d["pages"][i]["page"], "url": d["url"].format(id=d["pages"][i]["id"])} for i in found]
        nums = [p["page"] for p in pages]
        where = f"p. {nums[0]}" if len(nums) == 1 else f"pp. {nums[0]}–{nums[-1]}"
        return {"label": f"Edition {where}", "short": d["short"], "source": d.get("source", ""),
                "title": f"{d['short']}, {where}, on {d.get('source', 'the web')} (opens in a new tab)",
                "pages": pages}
