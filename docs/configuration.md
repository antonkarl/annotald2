# Configuration

## Command line

```
annotald2 [options] FILE.psd
annotald2 --query QUERY [options] FILES-OR-FOLDERS ...
annotald2 --format-check [options] FILES-OR-FOLDERS ...
annotald2 --reformat WHAT [options] FILES-OR-FOLDERS ...
annotald2 --wordcount [--plain] FILES-OR-FOLDERS ...
```

| option | what it does |
|---|---|
| `-s FILE`, `--settings FILE` | a settings file (keys, label lists, menus); give it again to add your own after a project's |
| `-q`, `--query QUERY` | edit only the trees a PaCQL query finds (a `.pacql` file, or the query with `\n` between lines) |
| `--format-check` | edit the trees with problems in their format, or list them with `--list`: see [format check](format-check.md) for its options |
| `--reformat punctuation` | attach low punctuation high in all the files, without the browser; `--dry-run` only says what would change: see [format check](format-check.md#correcting-many-files-at-once) |
| `--reformat reid` | give every tree in the files a new ID, for example after joining parts: see [format check](format-check.md#new-ids-reid) |
| `--wordcount` | count words and punctuation: see [below](#counting-words) |
| `--checks DIR` | the folder of `.pacql` checks |
| `--manifest FILE` | the corpus's format settings for Treebank Studio |
| `--tbs TBS` | how to run Treebank Studio: a command, or a source checkout (run through `uv`) |
| `--lemmas` | show the Lemmas checkbox (corpora written word-lemma) |
| `--lemma-separator SEP` | how lemmas are written: `=` for word=lemma, `-` for word-lemma, `''` for none |
| `--split-word-marker MARK` | what marks the parts of a word you split: `@` or `'$'` |
| `-p PORT` | the port (default 8484; a free one is picked if it is taken) |
| `--no-browser` | don't open a browser window |
| `--no-renumber` | don't renumber coindices when saving |
| `--debug` | show the Python traceback of an unexpected error |

`.psd` or `.txt` may be left out (`annotald2 mytext`), and so may a query
file's `.pacql`. A query given on the command line needs quotes around it.
`*.psd` works on Windows too, where Annotald finds the files itself.

Without `--tbs`, Annotald runs the command in `$ANNOTALD_TBS`, or else
`tbs` (installed with Treebank Studio). Without Treebank Studio, Annotald works,
and says that checks are off.

### Counting words

```bash
annotald2 --wordcount texts/           # each file, and the totals
annotald2 --wordcount --plain texts/   # only the total, as one number
```

The report has the words and the punctuation marks of each file, then the total of both, each
by itself, and what was not counted: empty categories, `CODE` nodes with everything in them
(headings too, where they are `CODE`), line breaks and notes in braces. A split word
(`mál$ $inu`) counts once. The number of words is the one in the title of Annotald's page.
Signs such as `§` count as punctuation.

A folder's files are found as with [`--query`](checks-and-queries.md), and `--recursive` takes every subfolder.
A file that cannot be read is not counted: it is named, and the exit status is then 1. With
`--plain`, that goes to the error output, so the number stands alone.

## Config files

Instead of giving options every time, put them in a config file.

**A project's `annotald.toml`**, at the top of a corpus's folder: it
applies to every `.psd` file in that folder and below, for everyone who
works on the corpus. Paths are relative to its folder.

```toml
settings = "settings.js"        # or a list, read in order
checks = "checks"
manifest = "treebankstudio.toml"   # how Treebank Studio reads the files
lemmas = true                   # show the Lemmas checkbox
lemma_separator = "="           # words are written word=lemma
split_word_marker = "$"         # a word you split is written mál$ $inu
format_checks = ["indexes"]     # what is marked red in the trees
```

`lemma_separator` and `split_word_marker` are rarely needed: without them,
Annotald goes by the words of the file, and for lemmas first by the manifest
(see [file format](file-format.md)).

`format_checks` says which [format checks](editing.md#format-checks-what-is-red-in-a-tree)
mark the trees: `"indexes"` (an index that nothing else in the tree has) and
`"punctuation"` (punctuation that could be attached higher). Both are on by
default; `false` turns them off.

**Your own `~/.config/annotald2/config.toml`** (on Windows
`%USERPROFILE%\.config\annotald2\config.toml`), with a `[[project]]`
section per folder; the deepest folder that holds the file wins:

```toml
tbs = "tbs"

[[project]]
folder = "~/corpora/mycorpus"
settings = ["settings.js", "~/my-keys.js"]
checks = "checks"
```

Options on the command line come first, then a project's `annotald.toml`,
then your own config file. When Annotald starts, it prints which settings
and checks it uses, and where each came from.

A key that Annotald doesn't know, such as `setings`, is reported when it
starts. If the `checks` folder or the `manifest` a config file names is not
there, Annotald says that checks are off and opens the file; if an option
on the command line names it, Annotald stops.

## Settings files

A settings file is JavaScript, as in Annotald 1.x. Annotald's built-in
defaults are the IcePaHC keys. A settings file replaces them, so start from
a copy of `src/annotald2/default_settings.js` (in the download, as
`example-settings.js`). What it can set:

- keys: `addCommand({keycode: 65}, leafAfter)`, with `shift`, `ctrl`;
- label lists that a key cycles through: `setLabel, ["NP-SBJ", "NP-OB1"]`;
- dash tags switched on and off (`extensions`), clause labels shown with
  their own colour (`ipnodes`), comment types, the case menu;
- the right-click menu: `addConMenuGroup`, `addConLeafBefore`;
- colours: `styleTag`, `styleDashTag`.

Settings files written for Annotald 1.x, and for the IcePaHC version of
Annotald (`addCommand(65, "leafafter")`), work unchanged. Several files can
be given: later ones override earlier ones, so your own changes can go in a
file of their own after the project's. Reload the page after changing one. If
there is an error in a settings file, the page says where.

## When something goes wrong

An error that Annotald did not expect is shown as one line, and the details
are added to `error.log` in the folder of your own config file
(`~/.config/annotald2/`). Please report it with those details, but look
through them first: they name your files and may quote your trees.
