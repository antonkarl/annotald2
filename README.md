# Annotald 2

Annotald is an editor for Penn-style phrase-structure treebanks that uses
a combination of efficient keyboard commands and mouse actions. It edits
`.psd` files, the labeled bracketing of the Penn parsed corpora
of historical English, IcePaHC and their relatives. It runs in your browser,
on your own computer, and shows the trees as text: labels and words,
indented, and while editing you can keep your left hand on the keyboard
to swiftly give keyboard commands, while your right hand is free to
stay on the mouse to select nodes and move them around.

Annotald 2 works together with **Treebank Studio**, a search engine for
these corpora with the PaCQL query language. The download installs both.

- **Fast, keyboard-first editing.** Label keys cycle through a project's
  labels, one key inserts a trace or coindexes two nodes, and a right-click
  moves a node. Settings files written for Annotald 1.x work unchanged.
- **The text is safe.** No edit can change or reorder the words of the
  corpus. Saving checks the bracketing first, keeps the previous version,
  and rewrites only the trees you changed, so a `git diff` shows just your
  edits.
- **Live checks.** A project's sanity checks, written as PaCQL queries, run
  on the trees as you edit, unsaved. Problems are marked in the tree and
  listed at the side.
- **Edit what a query finds.** Give a query and a folder: Annotald opens only
  the trees with a match, from all the files, and saving writes each tree
  back into its own file.
- **Files as CorpusSearch writes them.** Changed trees keep the file's
  layout, byte for byte what CorpusSearch writes, and tree IDs are kept
  right when trees are split or merged.

## Install

Download `annotald-tbs-v<version>.zip` from the
[releases](../../releases), unzip it, and run the installer for your system:

- **Windows:** double-click `install-windows.cmd`.
- **Linux and macOS:** `sh install-linux-mac.sh` in a terminal.

The installer uses [uv](https://docs.astral.sh/uv/), which brings its own
Python, so nothing else is needed. `annotald-guide.html` in the download
takes you from there, and `annotald-manual.html`
([source](packaging/annotald-manual.html)) describes everything.

## A first file

```bash
annotald2 mytext.psd
```

Annotald opens the file in your browser. Save with Ctrl-S; stop Annotald
with Ctrl-C in the terminal. Checks and settings for a corpus go in an
`annotald.toml` at the top of its folder (see
[configuration](docs/configuration.md)).

## Documentation

- [Editing](docs/editing.md): selecting, moving, splitting and merging,
  coindexing, saving. The default keys are listed in the download's
  manual, `annotald-manual.html` ([source](packaging/annotald-manual.html#keys))
- [Checks and queries](docs/checks-and-queries.md)
- [Format check](docs/format-check.md): finding and correcting problems with brackets, IDs,
  indexes and punctuation in many files
- [Configuration](docs/configuration.md): options, settings files,
  `annotald.toml`
- [File format](docs/file-format.md): layout, tree IDs, comments
- [Development](docs/development.md): running from a checkout, tests,
  building the download

## From a checkout

Annotald needs Python 3.11 or newer and nothing else:

```bash
./annotald2 mytext.psd
```

Checks and query mode need Treebank Studio (`--tbs`, see
[configuration](docs/configuration.md)). The copy in this repository runs
with `./annotald2 --tbs treebankstudio mytext.psd` (it needs
[uv](https://docs.astral.sh/uv/)).

## Treebank Studio in this repository

`treebankstudio/` holds the code of Treebank Studio that the download
installs, under the same licence. It is developed in its own repository and
copied here at each version (`treebankstudio/EXPORTED-FROM.txt`), so it is
not edited here: report problems with it as issues here, and they are fixed
there and arrive with the next version.

## Use of AI tools
The current development of Annotald builds on the version that was used in the
IcePaHC project (released 2011) and the upgraded Treebank Studio builds on
the 2015 version of Treebank Studio. The upgrades in 2026 and ongoing 
programming of these systems use Claude Code (Anthropic) for development.

## Licence

Annotald 2 is free software under the GNU General Public License, version 3
or later ([LICENSE](LICENSE)). Copyright © 2026 Anton Karl Ingason.

Annotald began as the annotation tool of the Icelandic Parsed Historical
Corpus (IcePaHC). Annotald 2 is a new line of development from that version.
Some years ago, 1.x versions were developed by Aaron Ecay and Jana Beck and 
these can be found on github. The current version independently reimplements 
some features that were added in these versions along with several new 
features. Several forks of the other versions of Annotald have been created
for use in other projects.
