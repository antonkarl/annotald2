# Checks and queries

Both use Treebank Studio and its query language, PaCQL. Treebank Studio's
own documentation (in its search page's menu) describes PaCQL; a query that
works in a search works as a check.

## Checks

A project can keep **checks**: queries for things its guidelines rule out,
such as a clause with two subjects or a relative clause without a gap.

- A checks folder holds one `.pacql` file per check. The file name is the
  check's name, and the first line starting with `# ` describes it. `@`
  marks the node that gets the red frame:

  ```
  # Two subjects in one clause
  IP.* idoms @[1]NP-SBJ.*
  IP.* idoms [2]NP-SBJ.*
  [1]NP-SBJ.* prec [2]NP-SBJ.*
  ```

  (`[1]` and `[2]` name two different nodes; the last line flags each such
  clause once.)

- Annotald runs every check on the trees as they are in the browser,
  unsaved, about half a second after each edit. A file of a few hundred
  trees takes well under a second.
- Flagged nodes get a **red frame and the check's name**. The side panel
  lists the problems; click one to go to it, or use **Next problem** (`n`).
  The problem you are on has its note in dark red and bold, with ▶, and
  **Current** brings it back into view.
- The checkbox in front of "Checks" turns them off and on.
- Only the checks directly in the folder are run, not those in subfolders:
  a subfolder such as `inactive/` is a place for checks being worked on.

Definitions shared by several checks go in a `.def` file, used with
`define: myproject.def` at the top of a check.

The same checks run on whole files from the command line, one line per
problem:

```bash
treebankstudio check --checks checks -m treebankstudio.toml texts/*.psd
```

`treebankstudio.toml` is the corpus's manifest: its punctuation and CODE
labels, the ID label and lemmas, so that a check means what the same query
means in a search. `treebankstudio corpus add` writes it into the corpus's
folder; without one, checks still run, but punctuation counts as words.

Checks written for CorpusSearch can be translated to PaCQL by hand, one by
one; `tools/cs_to_pacql.py` has helpers for label patterns and definitions.

## Editing what a query finds

```bash
annotald2 --query checks/missing-subject.pacql texts/
annotald2 --query 'IP-SUB idoms @NP-SBJ\nNP-SBJ idoms PRO' texts/ more-texts/
```

Annotald searches the files you give, and the folders as Treebank Studio
reads a corpus's folder: the `.psd` files in the folder itself or, if it has
none, in its subfolders, down to the first folder with trees in each branch
and not below it (`--recursive` goes all the way down). It opens only the
trees with a match. The query is a `.pacql` file or the query
itself, with `\n` between lines.

- Each tree has its file and tree number above it, and the node the query
  found is highlighted. **Next match** goes from match to match (a
  settings file can bind it to a key: `nextQueryMatch`).
- **Show context**, above each tree, shows the three trees before it and
  the three after it in its file, with their full annotation, in a framed
  area of their own; **Hide context** closes it. The context is to read (and
  copy from), not to edit. It shows the file as last saved: a tree there that
  is also a result says so, and is edited in its own place in the list. The
  key `k` shows and hides the context of the tree you are on (in a settings
  file of your own: `addCommand({ keycode: 75 }, toggleContext)`).
- The results are in the order of the files, which is the same on every
  computer, whether you give a folder, `*.psd` or a list of files: folder by
  folder, then by name, character by character, with capitals before small
  letters (`Beta`, `Zeta`, `alpha`). The system, its language settings and the
  order in which you type the files make no difference.
- Saving writes each tree back into its own file. Files you did not edit
  are not touched. If one of the files cannot be saved, because it changed
  on disk or is locked by another program, the others are, and Annotald says
  which one was not. A locked file can be saved again later; to edit a file
  that changed on disk, start Annotald again.
- A tree can be split (the new tree stays next to it in its file), but not
  merged with a tree from another place.
- The list is made when Annotald starts. To see what is left after a round
  of corrections, start it again.

A check as the query gives one list of every tree with that problem, across
the whole corpus: a quick way to work through one kind of error.

The search reads the files as they are, so no index needs to be up to date.
For the 73,000 trees of IcePaHC most queries take about 5 seconds. A query
that finds thousands of trees, or counts words, can take half a minute.
