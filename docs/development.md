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
- `src/annotald2/ids.py`: tree IDs
- `src/annotald2/align.py`: which tree is which after editing, so that saving
  puts texts and comments back in their place
- `src/annotald2/checks.py`: runs a project's checks through Treebank
  Studio's `check-server`
- `src/annotald2/query.py`: editing the trees a query finds, across files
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
python3 tests/browser/run.py      # also run_query.py, run_paging.py, run_toggles.py, run_tips.py, run_settings.py, run_lemmas.py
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
