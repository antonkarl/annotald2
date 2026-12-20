"""Citations of corpora, from the [corpus.citation] section of a manifest:

    [corpus.citation]
    authors = ["Kroch, Anthony", "Taylor, Ann"]      # "Family, Given"
    year = "2000"
    title = "The Penn-Helsinki Parsed Corpus of Middle English (PPCME2)"
    publisher = "Department of Linguistics, University of Pennsylvania"
    edition = "CD-ROM, second edition, release 4"
    url = "http://www.ling.upenn.edu/ppche-release-2016/PPCME2-RELEASE-4"
    website = "..."     # optional link shown in the interface (default: url)
    note = "..."        # optional, appended

    [[corpus.citation.papers]]                       # optional, any number:
    type = "article"                                 # papers describing the
    authors = ["Walkden, George"]                    # corpus, cited as their
    year = "2016"                                    # own entries
    title = "The HeliPaD: A parsed corpus of Old Saxon"
    journal = "International Journal of Corpus Linguistics"
    volume = "21"
    number = "4"
    pages = "559-571"
    doi = "10.1075/ijcl.21.4.05wal"

  type "inproceedings" takes booktitle, editors, pages, publisher, address
  and url instead of journal, volume and number.

The fields follow the corpus creators' own recommended citation; this module
only formats them as APA (7th ed., data set) and BibTeX.
"""
from __future__ import annotations

import re
import unicodedata


def _initials(given: str) -> str:
    parts = re.split(r"[\s]+", given.strip())
    out = []
    for p in parts:
        if not p:
            continue
        if re.fullmatch(r"[A-ZÀ-Þ]\.", p):          # already an initial
            out.append(p)
        else:
            out.append("-".join(s[0] + "." for s in p.split("-") if s))
    return " ".join(out)


def _apa_name(name: str) -> str:
    family, _, given = name.partition(",")
    return f"{family.strip()}, {_initials(given)}" if given.strip() else family.strip()


def family_names(c: dict, limit: int = 4) -> str:
    """Short author line for the interface: 'Kroch & Taylor', 'Taylor et al.'."""
    fam = [a.split(",")[0].strip() for a in c.get("authors", [])]
    if not fam:
        return ""
    if len(fam) > limit:
        return f"{fam[0]} et al."
    return fam[0] if len(fam) == 1 else ", ".join(fam[:-1]) + " & " + fam[-1]


def apa(c: dict, html: bool = False) -> str:
    names = [_apa_name(a) for a in c.get("authors", [])]
    if len(names) == 1:
        authors = names[0]
    elif len(names) == 2:
        authors = f"{names[0]}, & {names[1]}"
    else:
        authors = ", ".join(names[:-1]) + ", & " + names[-1]
    title = c["title"]
    title = f"<i>{_esc(title)}</i>" if html else title
    out = f"{_esc(authors) if html else authors} ({_esc(c['year']) if html else c['year']}). {title}"
    if c.get("edition"):
        out += f" ({_esc(c['edition']) if html else c['edition']})"
    out += " [Data set]."
    if c.get("publisher"):
        out += f" {_esc(c['publisher']) if html else c['publisher']}."
    if c.get("url"):
        out += f" {_esc(c['url']) if html else c['url']}"
    if c.get("note"):
        out += f" {_esc(c['note']) if html else c['note']}"
    return out


def _esc(s) -> str:          # a year may be a number
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def bibtex_key(c: dict, corpus_id: str) -> str:
    fam = c["authors"][0].split(",")[0] if c.get("authors") else "corpus"
    fam = unicodedata.normalize("NFKD", fam).encode("ascii", "ignore").decode().lower()
    fam = re.sub(r"[^a-z]", "", fam)
    short = re.sub(r"[^a-z0-9]", "", corpus_id.lower().split("-")[0])
    return f"{fam}{c['year']}{short}"


def bibtex(c: dict, corpus_id: str) -> str:
    def b(s):          # protect capitalization of the title
        return "{" + s + "}"
    fields = [("author", " and ".join(a.strip() for a in c.get("authors", []))),
              ("title", b(c["title"])),
              ("year", c["year"])]
    if c.get("edition"):
        fields.append(("edition", c["edition"]))
    if c.get("publisher"):
        fields.append(("publisher", c["publisher"]))
    if c.get("url"):
        fields.append(("url", c["url"]))
    note = "Data set" + (f". {c['note']}" if c.get("note") else "")
    fields.append(("note", note))
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
    return f"@misc{{{bibtex_key(c, corpus_id)},\n{body}\n}}\n"


def _authors_apa(names: list[str]) -> str:
    names = [_apa_name(a) for a in names]
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]}, & {names[1]}"
    return ", ".join(names[:-1]) + ", & " + names[-1]


def _editors_apa(names: list[str]) -> str:
    """'N. Calzolari, M.-Y. Kan, & N. Xue (Eds.)': initials first."""
    out = []
    for n in names:
        family, _, given = n.partition(",")
        out.append(f"{_initials(given)} {family.strip()}".strip())
    s = out[0] if len(out) == 1 else (" & ".join(out) if len(out) == 2
                                      else ", ".join(out[:-1]) + ", & " + out[-1])
    return s + (" (Ed.)" if len(out) == 1 else " (Eds.)")


def paper_apa(p: dict, html: bool = False) -> str:
    """A paper about a corpus, APA 7th ed. (journal article or proceedings)."""
    e = _esc if html else (lambda x: x)
    i = (lambda x: f"<i>{x}</i>") if html else (lambda x: x)
    pages = p.get("pages", "").replace("--", "-").replace("-", "–")
    out = f"{e(_authors_apa(p['authors']))} ({e(p['year'])}). {e(p['title'])}."
    if p.get("type") == "article":
        out += f" {i(e(p['journal']))}"
        if p.get("volume"):
            out += f", {i(e(p['volume']))}"
            if p.get("number"):
                out += f"({e(p['number'])})"
        if pages:
            out += f", {e(pages)}"
        out += "."
    else:
        out += " In"
        if p.get("editors"):
            out += f" {e(_editors_apa(p['editors']))},"
        out += f" {i(e(p['booktitle']))}"
        if pages:
            out += f" (pp. {e(pages)})"
        out += "."
        if p.get("publisher"):
            out += f" {e(p['publisher'])}."
    if p.get("doi"):
        out += f" https://doi.org/{e(p['doi'])}"
    elif p.get("url"):
        out += f" {e(p['url'])}"
    return out


def paper_bibtex(p: dict, key: str) -> str:
    def b(s):
        return "{" + s + "}"
    kind = "article" if p.get("type") == "article" else "inproceedings"
    fields = [("author", " and ".join(p["authors"])), ("title", b(p["title"]))]
    if kind == "article":
        fields += [(k, p[k]) for k in ("journal", "volume", "number") if p.get(k)]
    else:
        if p.get("editors"):
            fields.append(("editor", " and ".join(p["editors"])))
        fields.append(("booktitle", b(p["booktitle"])))
    fields.append(("year", p["year"]))
    if p.get("pages"):
        fields.append(("pages", p["pages"].replace("--", "-").replace("-", "--")))
    for k in ("publisher", "address", "doi", "url"):
        if p.get(k):
            fields.append((k, p[k]))
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
    return f"@{kind}{{{key},\n{body}\n}}\n"


def describe(c: dict | None, corpus_id: str) -> dict | None:
    """Everything the interface needs about a corpus's citation: the corpus
    itself, then any papers describing it, as separate entries."""
    if not c or "title" not in c:
        return None
    papers = c.get("papers", [])
    keys, apas, htmls, bibs = [bibtex_key(c, corpus_id)], [apa(c)], [apa(c, html=True)], [bibtex(c, corpus_id)]
    for p in papers:
        key = bibtex_key(p, corpus_id)
        while key in keys:
            key += "a"
        keys.append(key)
        apas.append(paper_apa(p))
        htmls.append(paper_apa(p, html=True))
        bibs.append(paper_bibtex(p, key))
    return {"authors": family_names(c), "authors_full": c.get("authors", []), "year": c["year"],
            "website": c.get("website") or c.get("url", ""),
            "apa": "\n\n".join(apas), "apa_html": "".join(f"<p>{h}</p>" for h in htmls),
            "bibtex": "\n".join(bibs)}
