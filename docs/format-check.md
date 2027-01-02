# Format check

`--format-check` looks for problems with how files are written, not with the
analysis: brackets, IDs, indexes, punctuation, layout. It works on any number
of files and folders and needs no Treebank Studio:

```bash
annotald2 --format-check texts/          # edit the trees with problems
annotald2 --format-check --list texts/   # only list the problems in the terminal
```

## Editing the trees with problems

Without `--list`, the trees with problems open in the browser, from all the
files, as with [`--query`](checks-and-queries.md). Each problem has a pale flag
with its kind. The panel on the left lists them, and `n` (or the button "Next
problem") goes to the next one, also on the next page. Correct them with the
ordinary keys: the flags are updated after each edit. Saving writes each tree
back into its own file, and nothing is written before that.

- **A file with a bracket error** cannot be opened. The terminal and the panel
  name it, with the line and what is wrong: correct it in a text editor and start
  again. The other files are opened.
- **A missing outer bracket** is not flagged in a file where most trees are
  without it.
- **Only listed, not opened:** indentation, warnings, and a file where no tree
  has an ID.
- The corpus's own checks do not run here.

### The Fix button

Where Annotald knows how to correct a problem, there is a **Fix** button next to its flag.
Shift-F does the same for the current problem (the one that `n` went to). A fix is
an ordinary edit: undo takes it back, and nothing is written before you save.

| flag | what Fix does |
|---|---|
| `low-punctuation` | moves the mark as high as it goes, with the marks between it and the edge of the phrase |
| `no-wrapper` | writes the outer bracket |
| `misplaced-id` | makes an ID inside the tree the tree's own, if it has none |
| `no-id`, `repeated-id` | gives the tree an ID |

IDs depend on the file:

- If Annotald numbers the file's IDs, Fix shows the one that saving gives the
  tree. Saving any other edit to the file gives it, too.
- Other IDs are kept as they are, and Fix takes the number after that of the tree
  before, in the form that the file has (`TEXT.,148`, `TEXT,24.3.148`, or `72c` after
  `72b`). If the IDs around it differ in more than the number, such as a page, you can
  correct the new ID first.
- If no number is free between the trees around it, Fix offers to **reid the whole
  file**. Before you accept, it says how many IDs change. Only the numbers change,
  not a page or time next to them. They start from the file's first number, and gaps are
  closed. Papers and saved results may refer to the old IDs.
- Some corpora have **letters** for a sentence that is more than one tree: `72a`, `72b`. If
  one of the files does, Fix also offers to make the tree a part of the sentence before
  or after it: `72` and the new one become `72a` and `72b`. A reid keeps the letters.
- New IDs are written when you save. Until then, the trees say what they will get, and undo
  takes it back. An ID that another of the files has already is refused; files that you did
  not open are not looked at.

**Fix…** asks first. Where there is more than one answer, it opens a menu: click a
choice, press its number, or use the arrows and Enter; Esc closes it.

| flag | choices |
|---|---|
| `lone-index`, `malformed-index` | remove the index, or link to another node |
| `lone-index` on a trace, `no-index` | link to another node |
| `malformed-index` on a trace with two (`*T*-2-3`) | keep one or the other |
| `lone-split-word` | mark the word next to it (`haf $ið` becomes `haf$ $ið`), or remove the mark |
| `malformed-lemma`, `no-lemma` | a box with the word and the lemma |

- **To link,** click the other node in the same tree. If it has an index already, the
  flagged one gets the same, so other links stay as they are.
- **Words** keep their letters: a split word can only get or lose its mark, and in the
  lemma box only separators can be added to the word or taken away.

The other problems are corrected with the ordinary keys.

## The list

Each line has the file and the line in it, the tree's ID and what is wrong.
The counts of each kind come last. With more than 200 problems, only the first
10 of each kind are shown.

| option | what it does |
|---|---|
| `--list` | only list the problems, at most 10 of a kind if there are many |
| `--all` | list every problem |
| `-o FILE`, `--output FILE` | write every problem to `FILE`, and show only the counts |
| `--only KINDS` | only these kinds, such as `--only low-punctuation,no-id` |
| `--escape-dash` | also report hyphens in words and lemmas that are not written `<dash/>` |
| `--recursive` | every subfolder of a folder (otherwise as with [`--query`](checks-and-queries.md)) |

Everything is listed, too, when the output goes to another program
(`| less`) or to a file. The file that `--output` writes is a table with tabs
between the columns (file, line, tree, id, kind, description), which Excel
opens. It may replace an earlier list, but no other file.

The exit status of a list is 1 if there are problems, and 0 if there are none or only
warnings.

## Correcting many files at once

`--reformat` corrects one thing in all the files, without the browser:

```bash
annotald2 --reformat reid mytext.psd                # new IDs for every tree
annotald2 --reformat punctuation texts/             # low punctuation as high as it goes
annotald2 --reformat punctuation --dry-run texts/   # only say what would change
```

- Each file that changes is kept as it was, with `.bak` after its name (in place of an
  earlier `.bak`).
- Before a file is written, the new text is read and compared with the old: nothing else
  may have changed.
- A file with a bracket error, or one that is not UTF-8, is left alone and named at the
  end, and the exit status is then 1.
- If a file is open in Annotald at the same time, saving there refuses to overwrite the new
  version: reload the page, or start again. Save your edits first.
- Under version control, commit your other changes first, so that this is a commit of its own.
- `--recursive` works as for the list.

### New IDs: `reid`

For a file joined from parts that were annotated by themselves, for example:

```bash
cat part1.psd part2.psd > 1250.sturlunga.nar-sag.psd
annotald2 --reformat reid 1250.sturlunga.nar-sag.psd
```

- **IDs of the form `NAME,PAGE.N`, or none:** every tree gets the ID that saving gives in a
  [file numbered by position](file-format.md#tree-ids). `NAME` is the one that the IDs have. If
  they have several, or there are no IDs, it is the first three parts of the file name in
  capitals: `1250.STURLUNGA.NAR-SAG`.
- **IDs of another form** (`TEXT.,148`, or with a page that is not in the text): only the
  numbers change. They go on from the file's first number, without gaps, and `72a` and `72b`
  keep their letters. A tree without an ID gets one, unless the page or time beside the
  number would be a guess; the report counts those. A file without regular numbers is
  left alone.
- Only the IDs change in the text. A tree without the outer bracket gets it, since the ID
  stands there.
- Papers, saved results and alignments may refer to the old IDs.
- If two of the files have the same ID, a warning says so.

### Punctuation: `punctuation`

This moves low punctuation as high as it goes, as Fix does for one mark.

- **It changes the annotation**, not only the format. Ask first whether your project
  attaches punctuation as high as possible. To see each mark, use
  `--format-check --list --all --only low-punctuation`.
- **Only the trees with low punctuation are written again**, in their file's
  layout. Everything else stays byte for byte, also IDs and coindices. If a
  file's trees are indented in a way of their own, as in YCOE, those that change are
  indented as saving in the editor would.
- **Words, marks and empty categories keep their order.**
- Punctuation labels with letters (`PON`) are only recognized with the corpus's settings
  file (`--manifest`, or in `annotald.toml`).

## The kinds of problems

| kind | what it finds |
|---|---|
| `brackets` | text that cannot be read as trees |
| `no-wrapper` | trees without the outer bracket, (IP-MAT ...) for ( (IP-MAT ...)) |
| `no-label` | nodes without a label inside a tree |
| `empty-node` | nodes with nothing in them |
| `no-id` | trees without an ID |
| `repeated-id` | IDs that another tree in the file has too |
| `misplaced-id` | ID nodes that are not at the top of a tree, or a second one |
| `malformed-index` | indexes that are neither 1, 2, 3, ... nor 0, 00, 000, ..., and traces with two |
| `lone-index` | indexes that nothing else in the tree has |
| `no-index` | traces (*T*, *ICH*, *CL*) without an index |
| `low-punctuation` | punctuation that could be attached higher |
| `lone-split-word` | parts of a split word without the other part |
| `malformed-lemma` | words that cannot be divided into a word and its lemma |
| `no-lemma` | words without a lemma, in a file where nearly all words have one |
| `unescaped-dash` | hyphens in a word or lemma that are not written `<dash/>` (only with `--escape-dash`) |
| `indentation` | files with trees indented unlike the others |
| `possible-low-punctuation` | punctuation with only empty categories between it and the edge of its phrase (a warning) |
| `mixed-layouts` | files in different layouts (a warning) |

- **Brackets.** An error in one tree does not hide the others: the file is taken
  apart where a line starts as a tree does. A tree that cannot be read is not
  checked for anything else, and the counts say how many there are.
- **IDs.** A file where no tree has an ID is one problem, not one for each tree.
  IDs that are out of order are not reported, nor the same ID in two files.
- **Indexes and punctuation** follow the rules of the
  [red marks](editing.md#format-checks-what-is-red-in-a-tree) in the editor.
  `format_checks` in a config file does not turn them off here. For a corpus whose
  punctuation labels have letters, such as `PON`, name its Treebank Studio
  settings file with `--manifest` or in `annotald.toml`.
- **Lemmas.** In a file with lemmas (`word-lemma`, `word=lemma`), the separator
  must divide each word and its lemma evenly: `Ytri-Tungu-ytri-tunga` is a word and
  a lemma with a hyphen each, but `mynda--mynd` and `a=b=c` cannot be divided.
  `-` and `---` are accepted for a dash in the text. A word without a lemma is
  reported if at least 95% of the file's words have one.
- **`--escape-dash`** is for corpora that write a hyphen in a word as `<dash/>`, as
  in IcePaHC: `Ytri<dash/>Tungu-ytri<dash/>tunga`, so that the only hyphen is the one
  before the lemma. It reports every other hyphen, also `-` and `---`. It has no
  effect in files without `word-lemma`.
- **Warnings** may be as they should. Punctuation with CODE outside it is not
  reported at all.
