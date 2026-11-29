"""Helpers for writing CorpusSearch queries as PaCQL: label patterns,
definitions files, negated children. For converters that turn a
project's CorpusSearch sanity checks into PaCQL checks for Annotald (the
queries themselves are best translated one by one, with these helpers)."""
import re
from pathlib import Path


def cs_pattern(cs: str) -> str:
    """A CorpusSearch label pattern as a regular expression (whole label).

    * at the start or after a letter, digit, - = _ or ) is "anything"; after
    ] it is "one or more" of the bracket (tested with CS 2.003.04:
    MD[PF]* matches MDP, MDF, MDPF, not MD or MDP-DBL). \\* is a star.
    . $ + ? are literal."""
    alts = []
    for alt in cs.split("|"):
        out, i = "", 0
        while i < len(alt):
            ch = alt[i]
            if ch == "\\" and i + 1 < len(alt):
                out += "\\" + alt[i + 1]
                i += 2
                continue
            if ch == "[":
                j = alt.index("]", i)
                out += alt[i:j + 1]
                i = j + 1
                if i < len(alt) and alt[i] == "*":
                    out += "+"
                    i += 1
                continue
            if ch == "*":
                out += ".*"
            elif ch in ".$+?^()":
                out += "\\" + ch
            else:
                out += ch
            i += 1
        alts.append(out)
    return "|".join(alts)


def load_defs(path: Path) -> dict[str, str]:
    """A CorpusSearch definitions file ('name: pattern'), patterns converted."""
    defs = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z_][\w]*):\s*(\S+)\s*$", line.strip())
        if m:
            pat = m.group(2)
            # CS's '!a|b' (a label other than these) is PaCQL's '!(a|b)'
            defs[m.group(1)] = "!(" + cs_pattern(pat[1:]) + ")" if pat.startswith("!") else cs_pattern(pat)
    return defs


def write_defs(defs: dict[str, str], path: Path, header: list[str]) -> None:
    lines = [f"# {h}" if h else "#" for h in header] + [
        "# CorpusSearch's * is .* here, except after ] where it means one or more",
        "# (MD[PF]* matches MDP and MDF, not MD or MDP-DBL, as in CorpusSearch).", ""]
    lines += [f"{name} {pat}" for name, pat in defs.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def negated_children(name: str, alts: list[str], defs: dict[str, str]) -> list[str]:
    """CS's 'X iDoms !a|b|c' (X has no child a, b or c) as PaCQL lines: one
    for each defined name (define: replaces only whole words), one for traces
    (\\** is a terminal), one for the rest."""
    lines, rest = [], []
    for a in alts:
        if a in defs:
            lines.append(f"{name} !idoms {a}")
        elif a == "\\**":
            lines.append(f"{name} !idomsleaf \\*.*")
        else:
            rest.append(a)
    if rest:
        lines.append(f"{name} !idoms {cs_pattern('|'.join(rest))}")
    return lines
