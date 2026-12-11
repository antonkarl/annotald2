"""annotald2 --save: keep what was found or given at start-up with the files,
so that later runs need no options. Nothing is ever overwritten.

- how Treebank Studio reads the files, when it was guessed (or read from a
  file's header): treebankstudio.toml in the .psd file's folder, holding
  only [format], which `tbs check` and `tbs query` then use too;
- the checks folder given with --checks: annotald.toml in the .psd file's
  folder, or a line added to the annotald.toml that applies to the file;
- a manifest line in that annotald.toml naming a file that is not there is
  commented out, since the settings are now found without it.
"""
from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

from .config import find_project_file

PROJECT_HEADER = """\
# Annotald finds this file when it opens a .psd file in this folder (or
# below it). Paths are relative to this folder.

"""
CHECKS_COMMENT = "# a folder: the checks, one .pacql file each; they run while you edit\n"


def _relative(target: Path, folder: Path) -> str:
    """target as written in a config file in folder: relative when it is in
    that folder or next to it (so the two can be moved together), else the
    full path, with ~ for the home folder."""
    try:
        rel = Path(os.path.relpath(target, folder))
    except ValueError:  # another drive (Windows)
        rel = None
    if rel is not None and rel.parts.count("..") <= 1:
        return rel.as_posix()
    try:
        return "~/" + target.relative_to(Path.home()).as_posix()
    except ValueError:
        return target.as_posix()


def save(psd: Path, reading: dict | None, checks_dir: Path | None, checks_given: bool,
         missing_manifest_in: Path | None) -> list[str]:
    """Write what can be kept; the lines to print, saying what was done.
    missing_manifest_in: the annotald.toml whose manifest line names a file
    that is not there."""
    out: list[str] = []
    folder = psd.resolve().parent
    if reading and reading.get("toml"):
        target = folder / "treebankstudio.toml"
        if target.exists():
            out.append(f"Not saved: {target} is there already (it is not for these files: "
                       f"Treebank Studio did not read them with it)")
        else:
            target.write_text(reading["toml"], encoding="utf-8")
            out.append(f"Saved: {target} (how Treebank Studio reads the files in this folder; "
                       f"`tbs check` and `tbs query` use it too)")
    elif reading:
        out.append(f"Reading settings: nothing to save, they are read {reading['how']}")

    project = find_project_file(psd.resolve())
    if checks_given and checks_dir is not None:
        checks = checks_dir.resolve()
        if project is None:
            project = folder / "annotald.toml"
            project.write_text(PROJECT_HEADER + CHECKS_COMMENT + f'checks = "{_relative(checks, folder)}"\n',
                               encoding="utf-8")
            out.append(f"Saved: {project} (the checks folder, for the .psd files in this folder and below)")
        else:
            text = project.read_text(encoding="utf-8-sig")
            named = tomllib.loads(text).get("checks")
            if named is None:
                sep = "" if text.endswith("\n") or not text else "\n"
                project.write_text(text + sep + "\n" + CHECKS_COMMENT
                                   + f'checks = "{_relative(checks, project.parent)}"\n', encoding="utf-8")
                out.append(f"Saved: the checks folder in {project}")
            elif (project.parent / Path(str(named)).expanduser()).resolve() == checks:
                out.append(f"The checks folder is in {project} already")
            else:
                out.append(f"Not saved: {project} names other checks ({named}); change it there if you mean to")
    if missing_manifest_in is not None and missing_manifest_in.is_file():
        project = missing_manifest_in
        text = project.read_text(encoding="utf-8-sig")
        new, n = re.subn(r"(?m)^(manifest\s*=.*)$",
                         r"# \1\n# (not there; the files are read as Treebank Studio finds them)", text)
        if n == 1 and new != text:
            project.write_text(new, encoding="utf-8")
            out.append(f"Commented out the manifest line in {project}: its file is not there")
    return out
