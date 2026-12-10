"""Write the manual's list of options from the command line itself
(cli.build_parser), so that the two cannot drift apart.

    python3 tools/manual_options.py           rewrite the list
    python3 tools/manual_options.py --check   exit 1 if it is out of date

The list is the part of packaging/annotald-manual.html between
<!-- options:begin --> and <!-- options:end -->. Options hidden from --help
are left out.
"""
from __future__ import annotations

import argparse
import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANUAL = ROOT / "packaging" / "annotald-manual.html"
BEGIN, END = "<!-- options:begin -->", "<!-- options:end -->"


def rows(p: argparse.ArgumentParser) -> list[tuple[str, str]]:
    out = []
    for a in p._actions:
        if a.help == argparse.SUPPRESS:
            continue
        if a.option_strings:
            name = ", ".join(a.option_strings)
            if a.nargs != 0:
                name += f" {a.metavar or a.dest.upper()}"
        else:
            name = (a.metavar or a.dest.upper()) + " ..."
        out.append((name, (a.help or "").replace("%%", "%")))
    return out


def options() -> str:
    sys.path.insert(0, str(ROOT / "src"))
    from annotald2.cli import build_parser
    lines = ['<table class="options">']
    for name, what in rows(build_parser()):
        lines.append(f"<tr><td><code>{html.escape(name)}</code></td><td>{html.escape(what)}</td></tr>")
    return "\n".join(lines + ["</table>"])


def updated(text: str) -> str:
    a, b = text.index(BEGIN) + len(BEGIN), text.index(END)
    return text[:a] + "\n" + options() + "\n" + text[b:]


def main() -> None:
    text = MANUAL.read_text(encoding="utf-8")
    new = updated(text)
    if "--check" in sys.argv:
        if new != text:
            sys.exit(f"{MANUAL.name}: the list of options is out of date: python3 tools/manual_options.py")
        return
    MANUAL.write_text(new, encoding="utf-8")


if __name__ == "__main__":
    main()
