"""Manuscript pages next to the trees.

An alignment file, manuscripts/<name>.json (made with tools/msalign), says
where each tree of a text starts on photos of the manuscript. This module
reads those files once at startup and answers, for one tree, which pages
show it and the stretch of each page from its start to where the next tree
starts. The photos themselves (WebP) are in the folder named by `images` in
manuscripts/<name>.toml, served under /manuscripts/<name>/<file>.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

REF = re.compile(r"^(?P<text>.+),\.(?P<n>\d+)$")


class Manuscripts:
    def __init__(self, root: Path):
        self.sets: dict[str, dict] = {}            # name -> alignment
        self.images: dict[str, Path] = {}          # name -> image folder
        self.index: dict[tuple[str, str], str] = {}   # (corpus, text id) -> name
        folder = Path(root) / "manuscripts"
        for path in sorted(folder.glob("*.json")):
            if path.name.endswith(".log.jsonl"):
                continue
            conf = path.with_suffix(".toml")
            if not conf.exists():
                continue
            images = Path(root) / tomllib.loads(conf.read_text(encoding="utf-8"))["images"]
            d = json.loads(path.read_text(encoding="utf-8"))
            if not all((images / p["image"]).is_file() for p in d["pages"]):
                continue             # photos not here (e.g. a checkout without them)
            name = path.stem
            d.pop("words", None)
            d["order"] = [p["page"] for p in d["pages"]]
            self.sets[name] = d
            self.images[name] = images
            self.index[(d["corpus"], d["text"].upper())] = name

    def find(self, corpus: str, ref: str | None) -> tuple[str, int] | None:
        """(alignment name, tree number) for a tree reference, if aligned."""
        m = REF.match(ref or "")
        if not m:
            return None
        name = self.index.get((corpus, m["text"].upper()))
        if name is None or m["n"] not in self.sets[name]["trees"]:
            return None
        return name, int(m["n"])

    def has(self, corpus: str, ref: str | None) -> bool:
        return self.find(corpus, ref) is not None

    def corpora(self) -> set[str]:
        return {c for c, _ in self.index}

    def view(self, corpus: str, ref: str) -> dict | None:
        """The pages that show one tree, each with the stretch to mark:
        [{page, image, width, height, pitch, lines, from: [line, x],
        to: [line, x]}], plus the manuscript's name and the photos' source."""
        found = self.find(corpus, ref)
        if found is None:
            return None
        name, n = found
        d = self.sets[name]
        pages = {p["page"]: p for p in d["pages"]}
        order = d["order"]
        start = d["trees"][str(n)]
        # where the next tree starts, or where the text ends ("end", e.g.
        # before the alphabet after the First Grammatical Treatise), or the
        # end of the last page
        nxt = next((d["trees"][str(k)] for k in range(n + 1, n + 50) if str(k) in d["trees"]), None)
        if nxt is None:
            nxt = d.get("end")
        if nxt is None:
            last = pages[order[-1]]
            nxt = {"page": last["page"], "line": len(last["lines"]) - 1, "x": last["lines"][-1]["x1"]}
        a, b = order.index(start["page"]), order.index(nxt["page"])
        out = []
        for i in range(a, max(a, b) + 1):
            p = pages[order[i]]
            fr = [start["line"], start["x"]] if i == a else [0, p["lines"][0]["x0"]]
            to = [nxt["line"], nxt["x"]] if i == b else [len(p["lines"]) - 1, p["lines"][-1]["x1"]]
            if i > a and to[0] == 0 and to[1] <= p["lines"][0]["x0"] + 5:
                continue        # the next tree starts at the top of this page
            out.append({
                "page": p["page"], "image": f"/manuscripts/{name}/{p['image']}",
                "width": p["width"], "height": p["height"], "pitch": p["pitch"],
                "lines": [[round(l["y"]), round(l["x0"]), round(l["x1"])] for l in p["lines"]],
                "from": fr, "to": to,
            })
        return {"manuscript": d["manuscript"], "name": d.get("name", ""),
                "holder": d.get("holder", ""), "link": d.get("link", ""),
                "source": d.get("source", ""),
                "status": start.get("status"), "pages": out}

    def image(self, name: str, file: str) -> Path | None:
        folder = self.images.get(name)
        if folder is None or "/" in file or "\\" in file or not file.endswith(".webp"):
            return None
        f = folder / file
        return f if f.is_file() else None
