# Editing

The download's manual, `annotald-manual.html`
([source](../packaging/annotald-manual.html#keys)), lists what each key does. A project's settings file can change any of them
(see [configuration](configuration.md)).

## Selecting and moving

- **Click** a node to select it; click a second node to select two (a span
  of sisters, or a trace and its antecedent). Clicking a selected node
  unselects it; space clears the selection.
- **Right-click** a node to move the selected node (or two sisters and
  everything between them) there.
- **Right-click** with nothing selected opens the menu of labels, of leaves
  to insert, and of dash tags to switch on or off.
- **Ctrl-click** wraps a node in an `XP`; with one node selected, ctrl-click
  a sister of it, and the new `XP` spans both and everything between them.

- **`p`** pushes the selected node high: to the highest attachment possible
  within its tree, without passing any other node. It is most useful for
  punctuation, hence the letter, but works for any first or last daughter,
  also an empty category or CODE. With two sisters selected, they move
  together, with everything between them. It never splits a tree; the mouse
  does that (below).

## The text is never changed

A move that would reorder the words is refused, with a message at the side.
Only empty categories and comments can be deleted; deleting a phrase removes
the node and keeps its daughters.

## Splitting and joining words

- **Split:** select a word and press `@`. Type an `@` where it should be
  split; in a file with lemmas, give each part its lemma. The parts are marked
  as in the rest of the file, `mál$ $inu` or `zu@ @m` (see
  [file format](file-format.md)). A part of a split word can be split again:
  the dialog shows it without its marks, which stay on the outer ends, so
  that `zu@` split after `z` gives `z@ @u@`, a word in three parts.
- **Join:** select two neighbouring parts of a split word and press `@`
  again; in a word of three or more parts they become one part (`z@ @u@`
  becomes `zu@`). The
  word gets the place and the label of the first part. In a file with lemmas,
  the first part's lemma is suggested, and you can change it.

Joining is refused if the parts are not marked as the file marks split words,
if something stands between them (also an empty category or a comment), if the
second part has an index, or if it is the only daughter of its phrase, which
would be left empty.

To change a label or a lemma, select the word and press `l`.

## Splitting and merging trees

- **Split:** select a tree's first or last daughter, then right-click the
  area between and around the trees: the daughter becomes a tree of its own. 
  With two sisters selected at the start or end of a tree, each of them and
  those between becomes a tree of its own.
- Deleting a tree's top node (`d`), such as an `IP-MAT` over two conjoined
  clauses, splits the tree into one tree per daughter.
- **Merge:** move one tree's top node into the tree next to it. Clashing
  coindices are shifted. The tree you move into keeps its ID; if it has
  none, such as one you just split off, it takes the other tree's. To move
  several trees into another at once, select the top nodes of the first and
  last, then right-click a node in the tree before or after them.

## Coindexing

`c` with two nodes selected gives both a new index, `-1`. Pressing `c`
again goes on:

1. gapping on the later node (or, for a node and one inside it, on the
   embedded one): `NP-2 … NP=2`, the usual case;
2. on the earlier node: `=2 … -2`;
3. on both;
4. no index.

Which node was clicked first does not matter. A trace gets its index on its
text (`*T*-1`); an expletive subject on its label, `(NP-SBJ-1 *exp*)`. With
one node selected, `c` removes its index.

Deleting a trace or another empty category (`d`) also removes its index from
the node it was linked to, if no other node has that index: without its
`*T*-1`, `WNP-1` becomes `WNP`, and a message says so. A trace that is left
alone keeps its index, since it still needs an antecedent.

An index that nothing else in the tree has is shown in red: a `-2` with no
other `-2` or `=2`. It is usually a mistake, but nothing is changed, and it can
be saved. `0` and `00` are different indexes here too, and the letters `o`,
`oo` of IPCHG (`IP-MAT-o` with `IPX-MAT=o`) are marked in the same way.

A new index is the next after the tree's largest of the 1, 2, 3 series. Trees
in YCOE and HeliPaD also have a second series, 0, 00, 000 (`IP-0` with
`IPX=0`); linking a node to one of those gives it the same index, and a new
one of that series is typed into the label with `l` ([file
format](file-format.md), Coindices).

## Format checks: what is red in a tree

Two things are marked in red as you edit, with a pale pink flag that names
them, `lone-index` and `low-punctuation`. (The red flags are those of the
[checks](checks-and-queries.md).) Nothing is changed, and both can be saved.

- **An index that nothing else in the tree has** (above).
- **Punctuation that could be attached higher**: at the start or end of a
  phrase below the top one, as the comma in `(NP (N boat) (, ,))`. The
  annotation guidelines of the Penn corpora attach punctuation as high as
  possible. `p` moves it there. It is not marked if anything stands between it
  and the edge of the phrase, even an empty category or CODE, nor in a `META`
  phrase, where it may belong to a speaker's name.

`format_checks` in a [config file](configuration.md#config-files) turns one
or both off. Punctuation labels are `PUNC`, labels without a letter or digit,
such as `.` and `,` (but not `$`, the possessive of the Penn corpora), and those
that the corpus's Treebank Studio settings name. To find them in many files, and
other problems with the format, or to move them all up at once, see [format check](format-check.md).

## Label keys

A label key cycles through its list. On a label that is not in its list, it
starts at the list's first label and keeps only the coindex: with the
defaults, `NP-SBJ` with `2` gives `NP`, and `NP-SBJ-3` gives `NP-3`.

## Reading and copying

While a node is selected, the tree's text is shown at the bottom of the
window: its ID, then the words without lemmas, empty categories or CODE. It
can be selected and copied. Words in the trees can be selected with the
mouse and copied too; lemmas are left out.

For corpora with lemmas (`kom-koma`, `kam=kommen`), the **Lemmas** checkbox shows
or hides the lemmas (also the `` ` `` key).

## Big files

A big file, or a query that finds many trees, is shown a page at a time
(about 50,000 nodes per page). Edits are kept when you go to another page,
and Save writes them all, from any page. Undo works within the page. The
checks and search (`/`) work on the page you are on.

## Saving

Save with the **Save** button or Ctrl-S. The button is blue while there is
something unsaved, and the browser warns you before you close the tab.

- The bracketing is checked first: a malformed file is never written.
- Only the trees you changed are rewritten, in the file's own layout. Every
  other tree is written back exactly as it was.
- The previous version is kept as `mytext.psd.bak`.
- If the file changed on disk after Annotald read it (another program, a
  `git pull`), saving is refused, so nothing is overwritten. Reload the
  page to edit the new version.

See [file format](file-format.md) for layouts, tree IDs and comments.
