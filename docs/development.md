# Development

## Running from a checkout

```bash
./annotald2 mytext.psd
```

Annotald needs Python 3.11 or newer and no other packages: its server is
the standard library's. For checks and query mode, point it at Treebank
Studio with `--tbs` (a command, or a source checkout run through `uv`).

## Layout

- `src/annotald2/psd.py`: the parser and the CorpusSearch-style printer
- `src/annotald2/server.py`: the local HTTP server, documents and saving
- `src/annotald2/files.py`: the order of files, the same on every system (sort
  files with `file_order`, not as paths), and `*.psd` on Windows
- `src/annotald2/ids.py`: tree IDs: numbering them, and an ID for one tree in
  a file that has a scheme of its own
- `src/annotald2/align.py`: which tree is which after editing, so that saving
  puts texts and comments back in their place
- `src/annotald2/checks.py`: runs a project's checks through Treebank
  Studio's `check-server`
- `src/annotald2/formatcheck.py`: `--format-check`. Its rules for indexes and
  punctuation are also in `model.js`; `tests/fixtures/format_cases.json` tests both
- `src/annotald2/formatsession.py`: editing the trees with format problems
- `src/annotald2/formatfix.py`: what the Fix button offers for indexes, split
  words and lemmas
- `src/annotald2/reformat.py`: `--reformat`. Its rule for moving punctuation is also
  in `model.js`, with the same test cases as the format check's
- `src/annotald2/wordcount.py`: `--wordcount`; what a word is, is in `psd.count`
- `src/annotald2/query.py`: editing the trees a query finds
- `src/annotald2/results.py`: what those two share: trees from several files,
  their pages, and saving each into its own file
- `src/annotald2/textfile.py`: how query mode reads files: as text, with only
  the trees found as objects. A file that is in any way unusual is read in
  full, and a file that is saved always is, so `psd.py` alone decides what is
  an error and `server.py` alone how files are written. What it finds out
  about a file must be what `Document` finds out (`tests/test_textfile.py`)
- `src/annotald2/config.py`: config files
- `src/annotald2/errors.py`: messages about bad input, and the log of
  unexpected errors
- `src/annotald2/tips.py`: corpus tips (experimental, not available yet:
  how a reference corpus analyses the selected words)
- `src/annotald2/default_settings.js`: the built-in keys
- `src/annotald2/static/model.js`: the tree model, labels, coindices
- `src/annotald2/static/annotald.js`: the editor, commands, the settings API
- `tests/`: unit tests; `tests/browser/`: tests of the editor in a headless
  browser
- `packaging/`: the installers and guides of the download
- `tools/release.py`: builds the download
- `treebankstudio/`: Treebank Studio's code, exported from its own
  repository at a tagged version (`EXPORTED-FROM.txt`). Change it there,
  not here; each update arrives as one commit, "Treebank Studio X.Y.Z"

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
python3 tests/browser/run.py      # also run_query.py, run_format.py, run_paging.py, run_toggles.py, run_tips.py, run_settings.py, run_lemmas.py
```

The browser tests need Chrome, Chromium or Edge. They drive the editor with
synthetic events and read the page; a stand-in for Treebank Studio
(`tests/fixtures/fake_tbs.py`) answers their checks and queries.

## Building the download

```bash
python3 tools/release.py
```

This builds `dist/annotald-tbs-v<version>.zip`: Annotald's wheel, Treebank
Studio's wheel (built from `treebankstudio/`, with its own version number),
the installers, the guides, the manuals and an example. It needs
[uv](https://docs.astral.sh/uv/). An existing download is never
overwritten without `--force`. The version is Annotald's, in
`src/annotald2/__init__.py`.

## Release notes

Each release's notes are in `release-notes/v<version>.md`, in Markdown, the
newest added when the release is made. The first line is an HTML comment
with the date and the version of Treebank Studio in the download:

```markdown
<!-- date: 2026-12-10; Treebank Studio 1.0.0b3 -->
```

The same file is the text of the GitHub release (`gh release create
v<version> ... --notes-file release-notes/v<version>.md`; GitHub does not
show the comment), and the website's release notes page is made from the
folder. The notes use only paragraphs, lists, bold, code, code blocks and
links.

## Release order

The download carries Treebank Studio's package, and that package carries
the website's release notes page and both manuals for an installed copy.
So these must be made for the coming release before Treebank Studio is
tagged, and Annotald's part comes first:

1. **Here:** the code, the manual (`packaging/annotald-manual.html`) and
   `release-notes/v<version>.md` are final, `__version__` in
   `src/annotald2/__init__.py` is raised, and all of it is pushed to `main`;
   not tagged. The notes' first line names the date and the version
   Treebank Studio's release will have.
2. **In Treebank Studio:** raise its version, then `tools/release_notes.py
   --upcoming <version>` and `tools/manuals.py --upcoming <version>` (this
   repository's version). They read `main` here and refuse unless its
   version is `<version>`, not yet tagged, and the notes name Treebank
   Studio's version; a test there refuses a package whose pages are of
   another version.
3. **In Treebank Studio:** build, commit and tag it, then `tools/export_core.py
   --tag v<its version> --verify` writes it into `treebankstudio/` here,
   committed as "Treebank Studio <its version>".
4. **Here:** `python3 tools/release.py --force`, the tests and a practice
   install; commit, rebuild the zip from that commit, tag `v<version>`, push
   `main` and the tag, and `gh release create v<version>
   dist/annotald-tbs-v<version>.zip --title "Annotald <version>" --notes-file
   release-notes/v<version>.md` (`--prerelease` for a beta).
5. **The website** is then deployed from Treebank Studio, whose pages are
   already the release's, and the download page's link is updated.

Between steps 1 and 4, change nothing here but the export: Treebank
Studio's package already holds the manual and notes from step 1. A
correction after step 3 reaches the website (both scripts take `--ref
origin/main` when only documentation changed since the tag) but not the
package already built. A local Treebank Studio server shows, in place of
the download link on its download page, which versions are installed and
where to find the newest.
