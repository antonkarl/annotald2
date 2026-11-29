"""Corpus manifests: a small TOML file per corpus that says where its files
are and how to read them. Everything corpus-specific lives here, not in code.

Example (manifests/icepahc-v2024.03.toml)::

    [corpus]
    id = "icepahc-v2024.03"
    name = "Icelandic Parsed Historical Corpus (IcePaHC)"
    version = "2024.03"
    license = "CC BY 4.0"
    files = "../corpora/icepach-v2024.03/psd/*.psd"   # relative to this file; any suffix
    exclude = ["../corpora/x/old/*.psd"]   # optional: matched files to leave out

    [format]
    lemma_separator = "-"    # leaves are word-lemma; omit if no lemmas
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


class ManifestError(ValueError):
    pass


@dataclass
class Manifest:
    path: Path
    id: str
    name: str
    version: str
    license: str
    files_glob: str
    # globs (relative to the manifest) of files matched by files_glob but left out
    files_exclude: list[str] = field(default_factory=list)
    lemma_separator: str | None = None
    # marker of a word the annotation split in two (``mál$ $inu``); IPCHG: "@"
    split_word_marker: str = "$"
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
        with open(path, "rb") as f:
            data = tomllib.load(f)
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
                files_glob=c["files"],
                files_exclude=list(c.get("exclude", [])),
                lemma_separator=fmt.get("lemma_separator") or None,
                split_word_marker=fmt.get("split_word_marker", "$"),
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

    def files(self) -> list[Path]:
        pattern = self.files_glob
        if not Path(pattern).is_absolute():
            pattern = str(self.path.parent / pattern)
        found = sorted(Path(p) for p in glob.glob(pattern))
        if self.files_exclude:
            skip = set()
            for ex in self.files_exclude:
                if not Path(ex).is_absolute():
                    ex = str(self.path.parent / ex)
                skip.update(Path(p) for p in glob.glob(ex))
            found = [p for p in found if p not in skip]
        if not found:
            raise ManifestError(f"{self.path}: no files match {pattern}")
        return found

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
