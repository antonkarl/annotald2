"""Summary tables for a result set: per text and per period (e.g. century).

Port of the 2015 site's "Display Summary", generalized: any text attribute
can be the grouping, and every coding variable is tabulated (not only the
first 0/1 variable).
"""
from __future__ import annotations

from collections import defaultdict

import pyarrow as pa

from .indexer import column_name
from .pacql import searched

STATS = {"texttrees", "totalwords", "meantreewords", "mediantreewords",
         "meanwordletters", "lexicaldiversity"}


def _sort_key(v):
    s = str(v)
    try:
        return (0, float(s), s)
    except ValueError:
        return (1, 0.0, s)


def summarize(rs, group_by: str | None = None) -> dict:
    corpus = rs.corpus
    texts = corpus.texts_legacy if rs.dialect.legacy_words else corpus.texts
    attrs = corpus.text_attributes
    if group_by is None:
        # as on the 2015 site: by century; corpora dated only by period
        # (e.g. YCOE o1-o4) fall back to the period
        group_by = next((a for a in ("century", "period") if a in attrs), None)
    if group_by is not None and (group_by not in attrs or group_by in STATS):
        raise ValueError(f"unknown text attribute {group_by!r}")
    coding = list(rs.query.columns)         # coding variables, then logic variables
    values = {v: [] for v in coding}
    for sq in rs.query.subqueries:
        for var, val in sq.codes.items():
            if val not in values[var]:
                values[var].append(val)
    if rs.query.logic_text:
        # logic variables that use text attributes get their values per
        # result: the declared values, and '' (no value held) if it occurs
        for lv in rs.query.logic:
            values[lv.name] = [v for v, _, _ in lv.values]

    # a query with where: lines, or inid lines in the main section, counts
    # only the texts and trees it searched
    kept = corpus.where_trees(searched(rs.query))
    if kept is not None:
        texts = {no: t for no, t in texts.items() if no in kept}
    per_text = {no: {"results": 0, "trees": 0, "codes": {v: defaultdict(int) for v in coding}}
                for no in texts}
    # straight from the arrays of rows: no object per result; the results of
    # a tree are next to each other
    tree_text, last = corpus.tree_texts(), None
    for tree_id, codes, _ in _coded_rows(rs):
        row = per_text[tree_text[tree_id]]
        row["results"] += 1
        if tree_id != last:
            row["trees"] += 1
            last = tree_id
        for var, val in codes:
            if val not in values[var]:
                values[var].append(val)
            row["codes"][var][val] += 1

    key = corpus.info.get("text_key") or "file"
    year = "year" if "year" in attrs else None

    def finish(results, result_trees, trees, words, codes):
        return {"results": results, "result_trees": result_trees, "trees": trees,
                "words": words, "per1000": round(1000 * results / words, 2) if words else None,
                "codes": {v: {val: codes[v].get(val, 0) for val in values[v]} for v in coding}}

    text_rows = []
    groups: dict[str, dict] = {}
    for no, t in sorted(texts.items(), key=lambda kv: (_sort_key(kv[1].get(year, "")) if year else (0, 0, ""),
                                                        str(kv[1].get(key, "")))):
        row = per_text[no]
        trees, words = (kept[no] if kept is not None
                        else (int(t["texttrees"] or 0), int(t["totalwords"] or 0)))
        text_rows.append({"text": t.get(key) or t["file"], "year": t.get(year, "") if year else "",
                          "group": t.get(group_by, "") if group_by else "",
                          **finish(row["results"], row["trees"], trees, words, row["codes"])})
        g = groups.setdefault(t.get(group_by, "") if group_by else "all", {
            "results": 0, "result_trees": 0, "trees": 0, "words": 0, "texts": 0,
            "codes": {v: defaultdict(int) for v in coding}})
        g["results"] += row["results"]
        g["result_trees"] += row["trees"]
        g["trees"] += trees
        g["words"] += words
        g["texts"] += 1
        for v in coding:
            for val, n in row["codes"][v].items():
                g["codes"][v][val] += n

    if group_by in corpus.tree_attributes:
        # the attribute belongs to single trees (e.g. the year of a PCEEC
        # letter): count trees, words and results per tree, not per text
        groups = _groups_by_tree(rs, group_by, coding, values, kept is not None)
    group_rows = [{"group": k, "texts": g["texts"],
                   **finish(g["results"], g["result_trees"], g["trees"], g["words"], g["codes"])}
                  for k, g in sorted(groups.items(), key=lambda kv: _sort_key(kv[0]))]
    options = [a for a in attrs if a not in STATS]
    return {"group_by": group_by, "group_options": options, "coding": values,
            "total": len(rs), "groups": group_rows, "texts": text_rows}


def _coded_rows(rs):
    """(tree, its (variable, value) pairs, its attributes) of each result, in
    order. The values are those of the combination, or, when logic variables
    use text attributes or the tree's ID, worked out with the tree, its text
    and attributes (ResultSet.codes); only then are there attributes."""
    q, res = rs.query, rs.results
    if not q.logic_text:
        per_combo = [list(sq.codes.items()) for sq in q.subqueries]
        yield from ((tree_id, per_combo[combo], None) for tree_id, combo in zip(res.t, res.c))
        return
    corpus = rs.corpus
    tree_text = corpus.tree_texts()
    for i in range(0, len(res), rs.CHUNK):       # the attributes of some trees at a time
        trees = res.t[i:i + rs.CHUNK]
        attrs = corpus.tree_attrs(set(trees)) if corpus.tree_attributes else {}
        for tree_id, combo in zip(trees, res.c[i:i + rs.CHUNK]):
            ta = attrs.get(tree_id)
            yield tree_id, list(rs.codes(combo, tree_text[tree_id], ta, tree_id).items()), ta


def _groups_by_tree(rs, group_by, coding, values, restricted=False):
    """The groups for an attribute of single trees. Counted in the database:
    a very large corpus has many millions of trees."""
    corpus, res = rs.corpus, rs.results
    words = "treewords_legacy" if rs.dialect.legacy_words else "treewords"
    where = (" WHERE " + corpus.where_sql(searched(rs.query), "tr.tree_id")) if restricted else ""
    groups: dict[str, dict] = {}

    def group(value, text_no):
        g = value if value not in (None, "") else str(corpus.texts[text_no].get(group_by, "") or "")
        return groups.setdefault(g, {"results": 0, "result_trees": 0, "trees": 0, "words": 0, "texts": set(),
                                     "codes": {v: defaultdict(int) for v in coding}})
    cur = corpus.con.cursor()
    try:
        for value, text_no, trees, n in cur.execute(
                f"SELECT ta.{column_name(group_by)}, tr.text_no, count(*), sum(tr.{words}) "
                f"FROM trees tr LEFT JOIN tree_attrs ta USING (tree_id){where} GROUP BY ALL "
                "ORDER BY min(tr.tree_id)").fetchall():
            e = group(value, text_no)
            e["trees"] += trees
            e["words"] += int(n or 0)
            e["texts"].add(text_no)
        cur.register("_results", pa.table({"t": res.column("t"), "c": res.column("c")}))

        def of_results(what, results):
            return (f"SELECT ta.{column_name(group_by)}, tr.text_no, {what} FROM {results} r JOIN trees tr ON tr.tree_id = r.t "
                    "LEFT JOIN tree_attrs ta ON ta.tree_id = r.t GROUP BY ALL")
        for value, text_no, n in cur.execute(
                of_results("count(*)", "(SELECT DISTINCT t FROM _results)")).fetchall():
            group(value, text_no)["result_trees"] += n
        if not rs.query.logic_text:
            for value, text_no, combo, n in cur.execute(of_results("r.c, count(*)", "_results")).fetchall():
                e = group(value, text_no)
                e["results"] += n
                for var, val in rs.query.subqueries[combo].codes.items():
                    e["codes"][var][val] += n
    finally:
        cur.close()
    if rs.query.logic_text:
        tree_text = corpus.tree_texts()
        for tree_id, codes, ta in _coded_rows(rs):
            e = group((ta or {}).get(group_by), tree_text[tree_id])
            e["results"] += 1
            for var, val in codes:
                if val not in values[var]:
                    values[var].append(val)
                e["codes"][var][val] += 1
    for e in groups.values():
        e["texts"] = len(e["texts"])
    return groups
