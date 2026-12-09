# File format

Annotald reads and writes Penn-style `.psd` files: one tree per top-level
bracket, `( (IP-MAT ...) (ID TEXT,1.2))`, in UTF-8. A file in another
encoding is not opened, and not converted either, since a wrong guess would
change its words; save it as UTF-8 in your editor first. A byte order mark at
the start of a file is kept.

The files may also be called `.txt`. When a folder is searched with `--query`,
its `.psd` files are used, or, if it has none, the `.txt` files that hold
trees. Files that cannot be read are left out, and Annotald says which.

If a tree's brackets don't match, Annotald says where that tree starts and
where the next one does: the missing bracket is between them.

## What a save writes

Trees that were not changed are written back exactly as they were, so a
save shows up in a diff only where something was edited (or an ID changed).
Changed trees are written in the file's own layout:

- **CorpusSearch layout:** daughters that are all words share a line. The
  output is byte for byte what CorpusSearch 2.003.04 writes.
- **Expanded layout:** every daughter on its own line, as Annotald 1.x
  wrote it.

Indentation (tabs or spaces) follows the file. So does the place of a
tree's ID: on its own line, as CorpusSearch writes it, or at the end of the
last line, `)) (ID X,.1))`. The coindices of a changed tree are renumbered
1, 2, 3 … as CorpusSearch does (`--no-renumber` turns this off).

Line endings follow the file too, Windows ones (CRLF) included. Trees
without the outer bracket, `(IP-MAT ...)`, are shown with one but written
without it; if only a few of a file's trees are like that, those get the
bracket when they are edited.

## Lemmas and split words

Lemmas are written `word-lemma` or `word=lemma`. Annotald finds out which
from the words of the file: files with lemmas have them on most of their words.
In a file without lemmas, a hyphen is part of the word. In query mode, what
most of the files with lemmas do counts for all of them. `--lemma-separator`
or `lemma_separator` in a config file overrides this.

A word split in two is marked with `@` or `$` on both parts: `zu@ @m`, or with
lemmas `zu@=zu @m=der`. When you split a word, Annotald writes the mark that
the file's other split words have. In the dialog you always type `@` to show
where to split. In a file without split words it writes `@`; in query mode, the
mark that most of the files searched have. `split_word_marker = "$"` in a
config file, or `--split-word-marker`, overrides this.

## Tree IDs

In a file whose IDs follow the reid scheme, `NAME,PAGE.N`, Annotald gives
every tree its ID on each save:

- NAME is the text name the file's IDs already use;
- PAGE is the last `<P_...>` page code so far;
- N is the tree's position in the file, counting every tree.

Trees that hold only a word-level node, such as `( (CODE {...}))`, get no
ID. So splitting and merging trees never leaves stale or repeated IDs. A
file counts as reid-style when at least half of its IDs are what this scheme
gives.

Files with IDs of another scheme, such as parser output's `TEXT,5.3`
(page 5, sentence 3), keep them exactly as they are; only missing and
repeated IDs are reported. Files without IDs stay without them.

When a file opens, trees with missing, repeated or out-of-order IDs are
marked in red under the tree.

## Comments

CorpusSearch comments, `/* ... */` and `/~* ... *~/`, may stand before,
between and after the trees. (CorpusSearch's output, and the trees that
Treebank Studio's `tbs query` writes, give each tree's sentence in a
`/~* ... *~/` comment.) They are kept. A comment between trees stays in front of the tree
that followed it, or, if that tree was edited away, in front of the tree
now in its place.

Comments inside a tree are `(CODE {COM:some_words})` nodes, edited as text
with `l`.
