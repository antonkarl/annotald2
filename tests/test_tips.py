import json
import os
import tempfile
import unittest
from pathlib import Path

from annotald2 import tips
from annotald2.psd import parse

CORPUS = """( (IP-MAT (NP-SBJ (PRO-N Hann-hann))
          (VBDI kom-koma)
          (PP (P í-í)
              (ADVP (ADV gær-gær)))
          (. .-.))
  (ID T,.1))

( (CODE {COM:x}))

( (IP-MAT (NP-SBJ (PRO-N Hún-hún))
          (VBDI fór-fara)
          (PP (P í-í)
              (NP (N-A gær-gær))))
  (ID T,.3))

( (IP-MAT (NP-SBJ (NP-SBJ *pro*))
          (PP-TMP (PP (P Í-í)
                      (NP (N-A gær-gær))))
          (VBDI rigndi-rigna))
  (ID T,.4))
"""


class FakeLive:
    """Answers like Treebank Studio: places with label and penn (the matched
    node's subtree as written). 'í gær' as in CORPUS; 'þar' with its word
    node and the phrase over it; 'á móti .*' for the open slot."""

    ROWS = {
        ".* spansstring 'í gær'": [
            ("t.psd", 1, [2], "PP", "(PP (P í-í) (ADVP (ADV gær-gær)))"),
            ("t.psd", 3, [2], "PP", "(PP (P í-í) (NP (N-A gær-gær)))"),
            # tree 4: the PP-TMP holds only the PP (same words): both match
            ("t.psd", 4, [1], "PP-TMP", "(PP-TMP (PP (P Í-í) (NP (N-A gær-gær))))"),
            ("t.psd", 4, [1, 0], "PP", "(PP (P Í-í) (NP (N-A gær-gær)))"),
        ],
        ".* spansstring 'þar'": [
            ("t.psd", 5, [1], "ADVP-LOC", "(ADVP-LOC (ADV þar-þar))"),
            ("t.psd", 5, [1, 0], "ADV", "(ADV þar-þar)"),
            ("t.psd", 6, [0, 1], "ADV", "(ADV þar-þar)"),          # no phrase of its own
            ("t.psd", 7, [2], "ADVP-LOC-1", "(ADVP-LOC-1 (ADV þar-þar))"),
            ("t.psd", 7, [2, 0], "ADV", "(ADV þar-þar)"),
        ],
        ".* spansstring 'á móti öðrum'": [],
        tips.daughters_query(["NP-SBJ", "VBDI", "NP-OB1"]): [
            ("t.psd", 20, [], "IP-MAT", "(IP-MAT (NP-SBJ (PRO-N hann-hann)) (VBDI sá-sjá) (NP-OB1 (N-A mann-maður)))"),
            ("t.psd", 21, [], "IP-MAT", "(IP-MAT (NP-SBJ (PRO-N hún-hún)) (VBDI las-lesa) (NP-OB1 (N-A bók-bók)))"),
            ("t.psd", 22, [1, 2], "IP-SUB", "(IP-SUB (NP-SBJ (PRO-N þau-það)) (VBDI sáu-sjá) (NP-OB1 (PRO-A það-það)))"),
        ],
        ".* spansstring 'hann sá mann'": [],
        ".* spansstring 'sögu ríkari'": [
            ("t.psd", 10, [1], "ADJP", "(ADJP (NP-CMP (N-A sögu-saga)) (ADJR ríkari-ríkur))"),
        ],
        tips.tag_query(["N-A", "ADJR"]): [
            ("t.psd", 10, [1], "ADJP", "(ADJP (NP-CMP (N-A sögu-saga)) (ADJR ríkari-ríkur))"),
        ],
        tips.tag_query(["N-A", "ADJR"], True): [
            ("t.psd", 10, [1], "ADJP", "(ADJP (NP-CMP (N-A sögu-saga)) (ADJR ríkari-ríkur))"),
            ("t.psd", 11, [2], "ADJP", "(ADJP (NP-CMP (N-D gulli-gull)) (ADJR-A betra-góður))"),
            ("t.psd", 12, [0], "NP", "(NP (N-A fjárhlut-fjárhlutur) (ADJR-A ógnógan-ógnógur))"),
        ],
        tips.tag_query(["N-A", "ADJR"], True, 1): [
            ("t.psd", 10, [1], "ADJP", "(ADJP (NP-CMP (N-A sögu-saga)) (ADJR ríkari-ríkur))"),
            ("t.psd", 11, [2], "ADJP", "(ADJP (NP-CMP (N-D gulli-gull)) (ADJR-A betra-góður))"),
            ("t.psd", 12, [0], "NP", "(NP (N-A fjárhlut-fjárhlutur) (ADJR-A ógnógan-ógnógur))"),
            ("t.psd", 13, [1], "ADJP", "(ADJP (NP-CMP (Q-D mörgum-margur) (N-D gulli-gull)) (ADJR-N betra-góður))"),
        ],
        ".* spansstring 'á móti .*'": [
            ("t.psd", 8, [2], "PP", "(PP (P á-á) (NP (N-D móti-mót) (NP-COM (PRO-D þeim-það))))"),
            ("t.psd", 9, [2], "PP", "(PP (P á-á) (NP (N-D móti-mót) (NP-COM (N-D straum-straumur))))"),
            ("t.psd", 9, [3], "PP", "(PP (P á-á) (NP (N-D móti-mót) (NP-COM (PRO-A það-það))))"),  # accusative
        ],
    }

    def __init__(self):
        self.asked = []

    def search(self, corpus, query, base=None, progress=None, freshness=None, with_=None):
        self.asked.append((corpus, query, freshness))
        self.last = self.ROWS.get(query, [])
        return ([{"file": f, "position": p, "ref": None, "path": pa} for f, p, pa, _, _ in self.last],
                {"id": "job1", "index": {"index_as_of": "14:02"}})

    def places(self, job, with_=None, offset=0, count=None):
        rows = self.last[offset:None if count is None else offset + count]
        return [{"file": f, "position": p, "ref": None, "path": pa, "label": lab, "penn": penn}
                for f, p, pa, lab, penn in rows]


class TipsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        corp = self.tmp / "corp"
        corp.mkdir()
        (corp / "t.psd").write_text(CORPUS, encoding="utf-8")
        (corp / "treebankstudio.toml").write_text('[corpus]\nid = "t"\nfiles = "*.psd"\n', encoding="utf-8")
        home = self.tmp / "home"
        home.mkdir()
        (home / "corpora.json").write_text(json.dumps({"t": {"folder": str(corp),
                                                             "config": str(corp / "treebankstudio.toml")}}))
        self.old = os.environ.get("TBS_HOME")
        os.environ["TBS_HOME"] = str(home)

    def tearDown(self):
        if self.old is None:
            os.environ.pop("TBS_HOME", None)
        else:
            os.environ["TBS_HOME"] = self.old

    def test_words_of_a_selection(self):
        leaves = [["P", "Í-í"], ["NP-SBJ", "*pro*"], [".", ".-."], ["N-A", "gær-gær"], ["ID", "x"]]
        self.assertEqual(tips.selection_words(leaves, lemmas=True), ["Í", "gær"])
        self.assertEqual(tips.selection_words([["N", "mál$"], ["D", "$inu"], ["ADV", "þar"]], lemmas=False),
                         ["málinu", "þar"])
        self.assertEqual(tips.join_split(["אַרױס>", "<גײן"]), ["אַרױסגײן"])

    def test_query(self):
        self.assertEqual(tips.string_query(["í", "gær"]), ".* spansstring 'í gær'")
        self.assertEqual(tips.string_query(["o'clock", "a.m."]), ".* spansstring 'o.clock a.m.'")

    def test_analyses(self):
        t = parse("( (PP-LOC-SPE (P í-í) (NP-1 (N-A gær-gær))) (ID x))")[0].children[0]
        self.assertEqual(tips.shape(t), "(PP P (NP N-A))")
        self.assertEqual(tips.shape(t, case=False), "(PP P (NP N))")
        c = parse("( (CP-REL-SPE (C sem) (IP-SUB (VBDI kom))) (ID x))")[0].children[0]
        self.assertEqual(tips.category(c), "CP-REL")

    def test_has_lemmas(self):
        self.assertTrue(tips.has_lemmas(parse(CORPUS)))
        self.assertFalse(tips.has_lemmas(parse("( (IP-MAT (NP-SBJ (PRO I)) (VBD saw)) (ID x))")))

    def test_lookup_groups_lowest_nodes(self):
        live = FakeLive()
        tp = tips.Tipper(live, ["t"], lemmas=True)
        res = tp.lookup([["P", "í-í"], ["N-A", "gær-gær"]])
        self.assertEqual(live.asked[0], ("t", ".* spansstring 'í gær'", "any"))
        lv = res["results"][0]["levels"][0]
        self.assertEqual(lv["occurrences"], 3)  # tree 4's PP-TMP left out: the PP below it matches
        self.assertEqual([(a["shape"], a["count"]) for a in lv["analyses"]],
                         [("(PP P (NP N))", 2), ("(PP P (ADVP ADV))", 1)])
        self.assertEqual(lv["labels"], [["PP", 3]])
        ex = lv["analyses"][1]["examples"][0]
        self.assertEqual((ex["file"], ex["tree"], ex["penn"]), ("t.psd", 1, "(PP (P í) (ADVP (ADV gær)))"))
        self.assertEqual(ex["pretty"], "(PP (P í)\n    (ADVP (ADV gær)))")  # laid out as in the files, no lemmas
        self.assertEqual(len(res["results"][0]["levels"]), 1)  # the open slots found nothing here: not shown
        n = len(live.asked)
        tp.lookup([["P", "í-í"], ["N-A", "gær-gær"]])
        self.assertEqual(len(live.asked), n)  # cached

    def test_one_word_tags_and_labels(self):
        tp = tips.Tipper(FakeLive(), ["t"], lemmas=True)
        lv = tp.lookup([["ADV", "þar-þar"]])["results"][0]["levels"][0]
        self.assertEqual(lv["occurrences"], 3)
        self.assertEqual(lv["tags"], [["ADV", 3]])
        self.assertEqual(lv["labels"], [["ADVP-LOC", 2], ["(no phrase of its own)", 1]])
        self.assertEqual([(a["shape"], a["count"]) for a in lv["analyses"]], [("(ADVP-LOC ADV)", 2)])  # the function tag kept

    def test_open_slot_keeps_the_case(self):
        live = FakeLive()
        tp = tips.Tipper(live, ["t"], lemmas=True)
        res = tp.lookup([["P", "á-á"], ["N-D", "móti-mót"], ["OTHER-D", "öðrum-annar"]])
        levels = res["results"][0]["levels"]
        self.assertEqual([lv["level"] for lv in levels], ["exact", "slot"])
        self.assertEqual(levels[1]["description"], "á móti [a dative word]")
        self.assertEqual(levels[1]["occurrences"], 2)  # the accusative one left out
        self.assertEqual(levels[1]["analyses"][0]["shape"], "(PP P (NP N (NP-COM PRO)))")

    def test_the_selected_tree_is_marked(self):
        tp = tips.Tipper(FakeLive(), ["t"], lemmas=True)
        res = tp.lookup([["P", "í-í"], ["N-A", "gær-gær"]], where={"file": "t.psd", "tree": 1})
        lv = res["results"][0]["levels"][0]
        advp = next(a for a in lv["analyses"] if a["shape"] == "(PP P (ADVP ADV))")
        np_ = next(a for a in lv["analyses"] if a["shape"] == "(PP P (NP N))")
        self.assertTrue(advp["onlySame"])  # found only in tree 1, the one selected
        self.assertTrue(advp["examples"][0]["same"])
        self.assertFalse(np_["onlySame"])
        self.assertEqual([ex["same"] for ex in np_["examples"]], [False, False])
        # the cached result is not changed by marking
        again = tp.lookup([["P", "í-í"], ["N-A", "gær-gær"]])
        self.assertFalse(any(a.get("onlySame") for a in again["results"][0]["levels"][0]["analyses"]))

    def test_context_of_an_example(self):
        tp = tips.Tipper(FakeLive(), ["t"], lemmas=True)
        c = tp.context("t", "t.psd", 3, [2])   # tree 3, the PP (path from the IP-MAT)
        self.assertTrue(c["text"].startswith("( (IP-MAT (NP-SBJ (PRO-N Hún))"))
        self.assertEqual(c["text"][c["start"]:c["end"]], "(PP (P í)\n              (NP (N-A gær)))")
        self.assertEqual((c["before"], c["match"], c["after"]), ("Hún fór", "í gær", ""))
        self.assertIn("(ID T,.3)", c["text"])
        self.assertIn("error", tp.context("t", "t.psd", 99, [2]))
        self.assertIn("error", tp.context("other", "t.psd", 3, [2]))

    def test_tag_queries(self):
        self.assertEqual(tips.tag_query(["N-A", "ADJR"]),
                         ".* doms [1]N-A\n.* doms [2]ADJR\n.* domswords 2\n[1]N-A iprec [2]ADJR")
        self.assertEqual(tips.tag_query(["N-A", "ADJR"], True, 1),
                         ".* doms [1]N(-[NADG])?\n.* doms [2]ADJR(-[NADG])?\n.* domswords 3\n"
                         "[1]N(-[NADG])? iprec [2]ADJR(-[NADG])?")
        self.assertEqual(tips.tag_pattern("ADJ+N-A", True), "ADJ\\+N(-[NADG])?")

    def test_tag_levels_from_specific_to_general(self):
        tp = tips.Tipper(FakeLive(), ["t"], lemmas=True)
        res = tp.lookup([["N-A", "sögu-saga"], ["ADJR", "ríkari-ríkur"]], where={"file": "t.psd", "tree": 10})
        levels = res["results"][0]["levels"]
        # the exact tags find only the same tree again: left out, as is the empty open slot
        self.assertEqual([(lv["description"], lv["occurrences"]) for lv in levels],
                         [("sögu ríkari", 1), ("same tags, any case", 3),
                          ("same tags, any case, one more word", 4)])
        self.assertTrue(levels[0]["analyses"][0]["onlySame"])
        self.assertEqual(levels[1]["analyses"][0]["shape"], "(ADJP (NP-CMP N) ADJR)")
        self.assertEqual(levels[1]["analyses"][0]["count"], 2)

    def test_daughters_query(self):
        self.assertEqual(tips.daughters_query(["NP-SBJ", "VBDI", "NP-OB1-1"]),
                         ".* idoms [1]NP-SBJ\n.* idoms [2]VBDI\n.* idoms [3]NP-OB1\n.* idomstotal 3\n"
                         "[1]NP-SBJ isprec [2]VBDI\n[2]VBDI isprec [3]NP-OB1")

    def test_a_new_xp_gets_the_labels_of_its_daughters_first(self):
        tp = tips.Tipper(FakeLive(), ["t"], lemmas=True)
        leaves = [["PRO-N", "hann-hann"], ["VBDI", "sá-sjá"], ["N-A", "mann-maður"]]
        node = {"label": "XP", "daughters": ["NP-SBJ", "VBDI", "NP-OB1"]}
        levels = tp.lookup(leaves, node=node)["results"][0]["levels"]
        self.assertEqual(levels[0]["description"], "same daughters: NP-SBJ VBDI NP-OB1")
        self.assertEqual(levels[0]["labels"], [["IP-MAT", 2], ["IP-SUB", 1]])
        # not an XP: the words come first, the daughters after them (the words found little)
        levels = tp.lookup(leaves, node=dict(node, label="IP-MAT"))["results"][0]["levels"]
        self.assertEqual([lv["level"] for lv in levels][0], "exact")
        self.assertEqual(levels[-1]["level"], "daughters")

    def test_nothing_selected(self):
        live = FakeLive()
        res = tips.Tipper(live, ["t"], lemmas=True).lookup([["NP-SBJ", "*pro*"]])
        self.assertEqual(res["note"], "no words selected")
        self.assertEqual(live.asked, [])


if __name__ == "__main__":
    unittest.main()
