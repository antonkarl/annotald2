"""Summary tables for a result set: per text and per period (e.g. century).

Port of the 2015 site's "Display Summary", generalized: any text attribute
can be the grouping, and every coding variable is tabulated (not only the
first 0/1 variable).
"""
from __future__ import annotations

from collections import defaultdict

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
    codes_of_row = _row_codes(rs)

    # a query with where: lines, or inid lines in the main section, counts
    # only the texts and trees it searched
    kept = corpus.where_trees(searched(rs.query))
    if kept is not None:
        texts = {no: t for no, t in texts.items() if no in kept}
    per_text = {no: {"results": 0, "trees": set(), "codes": {v: defaultdict(int) for v in coding}}
                for no in texts}
    # straight from the arrays of rows: no object per result
    tree_text = corpus.tree_texts()
    for tree_id, combo in zip(rs.results.t, rs.results.c):
        row = per_text[tree_text[tree_id]]
        row["results"] += 1
        row["trees"].add(tree_id)
        for var, val in codes_of_row(tree_id, combo):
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
                          **finish(row["results"], len(row["trees"]), trees, words, row["codes"])})
        g = groups.setdefault(t.get(group_by, "") if group_by else "all", {
            "results": 0, "result_trees": 0, "trees": 0, "words": 0, "texts": 0,
            "codes": {v: defaultdict(int) for v in coding}})
        g["results"] += row["results"]
        g["result_trees"] += len(row["trees"])
        g["trees"] += trees
        g["words"] += words
        g["texts"] += 1
        for v in coding:
            for val, n in row["codes"][v].items():
                g["codes"][v][val] += n

    if group_by in corpus.tree_attributes:
        # the attribute belongs to single trees (e.g. the year of a PCEEC
        # letter): count trees, words and results per tree, not per text
        groups = _groups_by_tree(rs, group_by, coding, values, kept is not None, codes_of_row)
    group_rows = [{"group": k, "texts": g["texts"],
                   **finish(g["results"], g["result_trees"], g["trees"], g["words"], g["codes"])}
                  for k, g in sorted(groups.items(), key=lambda kv: _sort_key(kv[0]))]
    options = [a for a in attrs if a not in STATS]
    return {"group_by": group_by, "group_options": options, "coding": values,
            "total": len(rs), "groups": group_rows, "texts": text_rows}


def _row_codes(rs):
    """(tree, combination) -> [(variable, value)] of a result: per combination,
    or, when logic variables use text attributes or the tree's ID, with the
    tree, its text and attributes (ResultSet.codes)."""
    q = rs.query
    if not q.logic_text:
        per_combo = [list(sq.codes.items()) for sq in q.subqueries]
        return lambda tree_id, combo: per_combo[combo]
    corpus = rs.corpus
    tree_text = corpus.tree_texts()
    attrs = corpus.tree_attrs(sorted(set(rs.results.t))) if corpus.tree_attributes else {}
    return lambda tree_id, combo: list(rs.codes(combo, tree_text[tree_id], attrs.get(tree_id), tree_id).items())


def _groups_by_tree(rs, group_by, coding, values, restricted=False, codes_of_row=None):
    corpus = rs.corpus
    legacy = rs.dialect.legacy_words
    where = (" WHERE " + corpus.where_sql(searched(rs.query), "tr.tree_id")) if restricted else ""
    cur = corpus.con.cursor()
    try:
        trees = cur.execute(
            f"SELECT tr.tree_id, tr.text_no, tr.{'treewords_legacy' if legacy else 'treewords'}, "
            f'ta."{group_by}" FROM trees tr LEFT JOIN tree_attrs ta USING (tree_id){where}').fetchall()
    finally:
        cur.close()
    group_of = {}
    groups: dict[str, dict] = {}
    texts_in = defaultdict(set)
    for tree_id, text_no, words, value in trees:
        g = value if value not in (None, "") else str(corpus.texts[text_no].get(group_by, "") or "")
        group_of[tree_id] = g
        e = groups.setdefault(g, {"results": 0, "result_trees": 0, "trees": 0, "words": 0, "texts": 0,
                                  "codes": {v: defaultdict(int) for v in coding}})
        e["trees"] += 1
        e["words"] += words or 0
        texts_in[g].add(text_no)
    seen = set()
    codes_of_row = codes_of_row or _row_codes(rs)
    for tree_id, combo in zip(rs.results.t, rs.results.c):
        e = groups[group_of[tree_id]]
        e["results"] += 1
        if tree_id not in seen:
            seen.add(tree_id)
            e["result_trees"] += 1
        for var, val in codes_of_row(tree_id, combo):
            if val not in values[var]:
                values[var].append(val)
            e["codes"][var][val] += 1
    for g, e in groups.items():
        e["texts"] = len(texts_in[g])
    return groups
