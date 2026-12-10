"""Corpus manifests: a small TOML file per corpus that says where its files
are and how to read them. Everything corpus-specific lives here, not in code.

Example (manifests/icepahc-v2024.03.toml)::

    [corpus]
    id = "icepahc-v2024.03"
    name = "Icelandic Parsed Historical Corpus (IcePaHC)"
    version = "2024.03"
    license = "CC-BY-4.0"    # an SPDX identifier (https://spdx.org/licenses/), or the license's name
    license_url = "https://creativecommons.org/licenses/by/4.0/"   # optional: where its terms are
    license_file = "../corpora/icepach-v2024.03/cc-by-4.0.txt"     # optional: its text; relative to this file
    files = "../corpora/icepach-v2024.03/psd/*.psd"   # relative to this file; any suffix
    # or several: files = ["texts-MHG/*.txt", "texts-NHG/*.txt"]; with subfolders: "**/*.psd"
    exclude = ["../corpora/x/old/*.psd"]   # optional: matched files to leave out
    trees_only = true        # optional: leave out matched files without trees (notes among .txt files)

    [format]
    lemma_separator = "-"    # leaves are word-lemma; omit if no lemmas
    split_word_marker = "@"  # a word split in two: tsu@ @m; omit: "@" or "$", as the files show it
    id_label = "ID"
    punctuation_labels = [",", ".", "\\"", ":", ";", "-", "LB"]   # not words
    code_labels = ["CODE"]   # not words either
    # ignore_labels = [...]  # default: punctuation_labels + code_labels

    [metadata]
    # named groups become text attributes, in this order
    filename_pattern = '^(?P<year>\\d+)\\.(?P<textid>[^.]+)\\.(?P<genre>[^-.]+)-(?P<subgenre>[^.]+)\\.psd$'
    text_key = "textid"

    [[metadata.derived]]
    name = "century"
    rule = "century"         # floor(year / 100) + 1
    from = "year"

    [[metadata.derived]]
    name = "postnt"
    rule = "threshold"       # "1" if year >= at else "0"
    from = "year"
    at = 1540
"""
from __future__ import annotations

import glob
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import UserError, os_message
from .files import file_order
from .psd import has_trees, split_word_marker


class ManifestError(UserError, ValueError):
    pass


@dataclass
class Manifest:
    path: Path
    id: str
    name: str
    version: str
    license: str
    files_glob: str | list[str]
    license_url: str = ""
    license_file: str = ""                     # as written: relative to the manifest
    # globs (relative to the manifest) of files matched by files_glob but left out
    files_exclude: list[str] = field(default_factory=list)
    trees_only: bool = False
    lemma_separator: str | None = None
    # marker of a word the annotation split in two (``mál$ $inu``); IPCHG: "@"
    split_word_marker: str | None = None      # None: see split_marker()
    id_label: str = "ID"
    skip_root_labels: list[str] = field(default_factory=list)
    punctuation_labels: list[str] = field(default_factory=list)
    code_labels: list[str] = field(default_factory=lambda: ["CODE"])
    # nodes skipped by idomsfirst/idomslast/idomsonly and not matched by
    # patterns that also match other labels (CorpusSearch's ignore_nodes);
    # default: punctuation + code labels
    ignore_labels: list[str] = field(default_factory=list)
    filename_pattern: re.Pattern | None = None
    text_key: str | None = None
    raw: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: str | Path) -> "Manifest":
        path = Path(path).resolve()
        if path.is_dir():
            raise ManifestError(f"{path} is a folder, not a corpus description (.toml); to add a folder of "
                                f".psd files: treebankstudio corpus add {path}")
        try:
            with open(path, "rb") as f:
                data = tomllib.loads(f.read().decode("utf-8-sig"))
        except OSError as e:
            raise ManifestError(os_message(e)) from None
        except ValueError as e:                # not TOML, or not UTF-8
            raise ManifestError(f"{path} is not a valid corpus description (.toml): {e}") from None
        try:
            c = data["corpus"]
            fmt = data.get("format", {})
            meta = data.get("metadata", {})
            pattern = meta.get("filename_pattern")
            return cls(
                path=path,
                id=c["id"],
                name=c.get("name", c["id"]),
                version=str(c.get("version", "")),
                license=c.get("license", ""),
                license_url=c.get("license_url", ""),
                license_file=c.get("license_file", ""),
                files_glob=c["files"],
                files_exclude=list(c.get("exclude", [])),
                trees_only=bool(c.get("trees_only", False)),
                lemma_separator=fmt.get("lemma_separator") or None,
                split_word_marker=fmt.get("split_word_marker"),
                id_label=fmt.get("id_label", "ID"),
                skip_root_labels=list(fmt.get("skip_root_labels", [])),
                punctuation_labels=list(fmt.get("punctuation_labels", [])),
                code_labels=list(fmt.get("code_labels", ["CODE"])),
                ignore_labels=list(fmt.get("ignore_labels",
                                           fmt.get("punctuation_labels", [])
                                           + fmt.get("code_labels", ["CODE"]))),
                filename_pattern=re.compile(pattern) if pattern else None,
                text_key=meta.get("text_key"),
                raw=data,
            )
        except KeyError as e:
            raise ManifestError(f"{path}: missing required key {e}") from None
        except re.error as e:
            raise ManifestError(f"{path}: filename_pattern is not a valid regular expression: {e}") from None
        except (TypeError, AttributeError) as e:         # e.g. corpus = "x" instead of a [corpus] section
            raise ManifestError(f"{path}: a value of the wrong kind: {e}") from None

    def split_marker(self) -> str:
        """The marker of split words: as the manifest says, else as the files
        show it."""
        if not self.split_word_marker:
            self.split_word_marker = split_word_marker(self.files())
        return self.split_word_marker

    def files(self) -> list[Path]:
        folder = glob.escape(str(self.path.parent))     # its name is no pattern, also with '[' in it

        def matches(patterns) -> set[Path]:
            full = [p if Path(p).is_absolute() else f"{folder}/{p}" for p in patterns]
            return {Path(f) for p in full for f in glob.glob(p, recursive=True)}
        patterns = [self.files_glob] if isinstance(self.files_glob, str) else self.files_glob
        pattern = ", ".join(patterns)
        found = sorted(matches(patterns) - matches(self.files_exclude), key=file_order)
        if not found:
            raise ManifestError(f"{self.path}: no files match {pattern}")
        if self.trees_only:
            found = [p for p in found if has_trees(p)]
            if not found:
                raise ManifestError(f"{self.path}: none of the files that match {pattern} has trees")
        return found

    def license_path(self) -> Path | None:
        """The file with the license's text, if the manifest names one."""
        if not self.license_file:
            return None
        p = Path(self.license_file).expanduser()
        return p if p.is_absolute() else (self.path.parent / p).resolve()

    def relative(self, path: Path) -> str:
        """A file's path from the manifest's folder (texts-MHG/x.txt), or its
        name if it is elsewhere."""
        try:
            return path.relative_to(self.path.parent).as_posix()
        except ValueError:
            return path.name

    def filename_attributes(self, filename: str) -> dict[str, str]:
        """Attributes of a text from its file name, in pattern order. Other
        sources and derived attributes: see metadata.py."""
        attrs: dict[str, str] = {}
        if self.filename_pattern:
            m = self.filename_pattern.match(filename)
            if not m:
                raise ManifestError(
                    f"file name {filename!r} does not match filename_pattern of {self.id}")
            # every group is an attribute of every text, empty if it did not match
            attrs.update({k: v or "" for k, v in m.groupdict().items()})
        # the text id may also come from a table of texts (texts.tsv), which
        # is checked when the index is built
        text_tables = [t for t in self.raw.get("metadata", {}).get("tables", []) if t.get("level", "text") == "text"]
        if self.text_key and self.text_key not in attrs and not text_tables:
            raise ManifestError(f"text_key {self.text_key!r} is not a group in filename_pattern")
        return attrs
