# Treebank Studio

Search for Penn-style parsed corpora (the Penn Parsed Corpora of Historical
English, IcePaHC, the Penn Parsed Corpus of Historical Yiddish and others in
the same tradition) with the PaCQL query language. A corpus is a folder of
`.psd` files; Treebank Studio indexes it once and then answers queries in a
web page on your own computer: highlighted trees, coding, summaries by
century or any other text attribute, and results to download as TSV.

Treebank Studio comes with [Annotald](https://github.com/antonkarl/annotald2),
which uses it to run its checks and to search the corpus being annotated.
The two are installed together by Annotald's download.

## Use

Add a corpus (a folder of `.psd` files), then start Treebank Studio, which
opens in the browser:

```bash
treebankstudio corpus add path/to/corpus
treebankstudio
```

`tbs` is a short name for the same command. Other commands:

- `tbs corpus list`, `tbs corpus reindex <id>` (after the files changed),
  `tbs corpus remove <id>`; `tbs corpus add --fresh <folder>` to have its
  settings guessed again (the old ones are kept, renamed with the date)
- `tbs corpus export <id>` writes the corpus as one `.corpus` file for
  someone else; `tbs corpus import <file>` installs one
- `tbs stop`, `tbs status`
- `tbs query -c <id> query.pacql > results.psd`: a query from the command
  line, each result's anchor as a tree (`-f trees`: each tree once, whole, with
  its results listed; `-f treematches`: the whole tree for each result; `-f tsv`:
  a table of the same results, `> results.tsv`)
- `tbs check --checks <folder> <files>`: run a folder of `.pacql` queries as
  checks on annotated files (`*.psd` works on Windows too)

`tbs --help` and `tbs <command> --help` list the options.

## Documentation

The query language and the relations are documented at
<https://treebankstudio.org/docs>, where the open corpora can also be
searched online.

PaCQL was introduced in Ingason, Anton Karl. 2016. PaCQL: A new type of
treebank search for the digital humanities. *Italian Journal of
Computational Linguistics* 2(2): 51–66. doi:10.4000/ijcol.391.

## Licence

GPL-3.0-or-later (`LICENSE`). The Junicode font in `web/static/fonts` is
under the SIL Open Font License (`Junicode-OFL.txt`).
