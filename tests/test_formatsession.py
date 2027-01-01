import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from annotald2 import cli, formatcheck
from annotald2.formatsession import FormatSession
from annotald2.psd import canon

GOOD = "( (IP-MAT (NP-SBJ (D the) (N cat))\n\t  (VBD sat)\n\t  (. .))\n  (ID T,.%d))\n\n"
LOW = "( (IP-MAT (NP-SBJ (D the) (N cat) (, ,))\n\t  (VBD sat))\n  (ID T,.%d))\n\n"


class SessionTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def put(self, name, text):
        (self.dir / name).write_text(text, encoding="utf-8")

    def text(self, name):
        return (self.dir / name).read_text(encoding="utf-8")

    def open(self, only=None, **kw):
        files = sorted(self.dir.glob("*.psd"))
        report = formatcheck.check_files(files, only=only, **kw)
        return FormatSession("x", report, None, set(), only, **kw)

    def page(self, s, edit=lambda text: text):
        """(payload, form) as the browser sends them."""
        trees = [canon(t) for g in s.groups for t in g.pending]
        groups = [i for i, g in enumerate(s.groups) for _ in g.pending]
        return edit("\n\n".join(trees)), {"page": ["0"], "groups": [json.dumps(groups)]}

    def kinds(self, result):
        return [(h["tree"], h["check"]) for h in result["hits"]]

    def test_only_the_trees_with_problems(self):
        self.put("a.psd", GOOD % 1 + LOW % 2 + GOOD % 3)
        self.put("b.psd", GOOD % 1)
        s = self.open()
        self.assertEqual([(g.doc.path.name, g.first_position) for g in s.groups], [("a.psd", 2)])
        data = s.page_data(0)
        self.assertEqual(data["mode"], "format")
        self.assertEqual(data["found"]["hits"], [{"tree": 0, "path": [0, 0, 2], "check": "low-punctuation",
                                                  "text": ", at the end of NP-SBJ",
                                                  "fix": {"do": "push", "say": "move it up"}}])
        self.assertIn("1 tree with problems in 1 of 2 files", data["summary"])

    def test_the_same_problems_as_the_list(self):
        self.put("a.psd", LOW % 1 + LOW % 1 + "( (IP (NP-1 (N a)) (NP *T*))\n  (ID T,x))\n\n( (IP (NP ) ( (N b))))\n\n"
                 "( (IP (N c$)) (ID T,7))\n\n( (IP (N d) (ID T,8)) (ID T,9) (ID T,10))\n\n(IP (N e) (ID T,11))\n\n"
                 "( (IP (N $f)) (ID T,12))\n")
        s = self.open()
        listed = sorted((p.tree, p.kind, p.text) for p in s.report.problems if p.tree)
        shown = sorted((s.groups[h["tree"]].first_position, h["check"], h["text"])
                       for h in s.page_data(0)["found"]["hits"])
        self.assertEqual(shown, listed)
        self.assertEqual({k for _, k, _ in shown}, {
            "low-punctuation", "repeated-id", "lone-index", "no-index", "no-id", "empty-node", "no-label",
            "misplaced-id", "no-wrapper"})
        self.assertEqual(self.kinds(s.check_trees(*self.page(s))), [(h["tree"], h["check"])
                                                                   for h in s.page_data(0)["found"]["hits"]])

    def test_an_edit_and_saving(self):
        other = "( (IP-MAT (NP-SBJ (D the)   (N cat)) (VBD odd))\n(ID T,.1))\n\n"
        self.put("a.psd", other + LOW % 2)
        self.put("b.psd", LOW % 1)
        s = self.open()
        before = self.text("b.psd")
        up = lambda text: text.replace("(, ,))", ") (, ,)", 1)
        self.assertEqual(self.kinds(s.check_trees(*self.page(s))), [(0, "low-punctuation"), (1, "low-punctuation")])
        self.assertEqual(self.kinds(s.check_trees(*self.page(s, up))), [(1, "low-punctuation")])
        self.assertEqual(self.text("a.psd"), other + LOW % 2)  # checking keeps nothing
        self.assertFalse(s.staged)
        s.save(*self.page(s, up))
        self.assertTrue(self.text("a.psd").startswith(other))
        self.assertIn("(N cat))\n\t  (, ,)\n", self.text("a.psd"))
        self.assertEqual(self.text("b.psd"), before)
        self.assertEqual(self.kinds(s.page_data(0)["found"]), [(1, "low-punctuation")])

    def test_wrapper(self):
        bare = "(IP-MAT (NP (N a) (, ,))\n\t(VB b)\n\t(ID T,.%d))\n\n"
        self.put("a.psd", GOOD % 1 + GOOD % 2 + bare % 3)
        s = self.open()
        hits = s.page_data(0)["found"]["hits"]
        self.assertEqual([(h["check"], h["path"]) for h in hits], [("no-wrapper", [0]), ("low-punctuation", [0, 0, 1])])
        s.save(*self.page(s, lambda x: x.replace("(, ,))", ") (, ,)")))
        self.assertIn("( (IP-MAT (NP (N a))", self.text("a.psd"))
        self.assertNotIn("no-wrapper", [k for _, k in self.kinds(s.page_data(0)["found"])])
        # where most trees are so, it is the file's way of writing them
        self.put("a.psd", bare % 1 + bare.replace(" (, ,)", "") % 2)
        self.assertEqual([g.first_position for g in self.open().groups], [1])

    def fixes(self, result):
        return [(h["tree"], h["check"], h.get("fix", {}).get("do"), h.get("fix", {}).get("id")) for h in result["hits"]]

    def test_fix_wrapper(self):
        bare = "(IP-MAT (NP (N a))\n\t(VB b)\n\t(ID T,.%d))\n\n"
        rest = GOOD % 1 + "/* a note */\n\n" + GOOD % 2
        self.put("a.psd", rest + bare % 3 + bare % 4)
        s = self.open()
        self.assertEqual(self.fixes(s.page_data(0)["found"]), [(0, "no-wrapper", "wrap", None), (1, "no-wrapper", "wrap", None)])
        payload, form = self.page(s)
        form["wrapped"] = ["[0]"]
        self.assertEqual(self.kinds(s.check_trees(payload, form)), [(1, "no-wrapper")])
        self.assertFalse(s.staged)
        s.stage(payload, form)
        self.assertTrue(s.staged)
        self.assertEqual(s.page_data(0)["wrapped"], [0])
        s.save(payload, form)
        self.assertEqual(self.text("a.psd"), rest + "( (IP-MAT (NP (N a))\n\t  (VB b))\n  (ID T,.3))\n\n" + bare % 4)
        self.assertFalse(s.staged)
        s.save(*self.page(s))
        self.assertIn(bare % 4, self.text("a.psd"))

    def test_fix_ids_numbered_by_annotald(self):
        no_id = "( (IP (N a)))\n\n"
        self.put("a.psd", GOOD % 1 + no_id + GOOD % 3 + GOOD % 3 + GOOD % 5 + "( (IP (N a) (ID T,.6)))\n\n")
        s = self.open()
        self.assertEqual(self.fixes(s.page_data(0)["found"]), [
            (0, "no-id", "id", "T,.2"), (1, "repeated-id", "id", "T,.4"), (2, "misplaced-id", "lift", None),
            (2, "no-id", None, None)])
        payload, form = self.page(s, lambda x: x.replace("( (IP (N a)))", "( (IP (N a)) (ID T,.2))"))
        self.assertEqual([t for t, _ in self.kinds(s.check_trees(payload, form))], [1, 2, 2])
        s.save(payload, form)
        self.assertEqual(self.text("a.psd").count("(ID T,.4)"), 1)

    def test_the_other_tree_has_the_wrong_id(self):
        self.put("a.psd", GOOD % 1 + GOOD % 3 + GOOD % 3 + GOOD % 4)
        hit, = self.open().page_data(0)["found"]["hits"]
        self.assertNotIn("fix", hit)
        self.assertIn("the other tree", hit["note"])

    def test_fix_ids_that_are_kept(self):
        tree = "( (IP (N a))\n  (ID %s))\n\n"
        no_id = "( (IP (N a)))\n\n"
        self.put("a.psd", "".join(tree % f"Text.,{i}" if i else no_id for i in (7, 8, 0, 10, 11, 0, 12, 13, 0)))
        s = self.open()
        hits = s.page_data(0)["found"]["hits"]
        self.assertEqual([h.get("fix", {}).get("id") for h in hits], ["Text.,9", "Text.,12", "Text.,14"])
        self.assertEqual([h["fix"]["do"] for h in hits], ["id", "ids", "id"])  # no number is free for the second
        self.assertFalse(hits[0]["fix"]["ask"])
        payload, form = self.page(s, lambda x: x.replace("( (IP (N a)))", "( (IP (N a)) (ID Text.,9))", 1))
        self.assertEqual(self.kinds(s.check_trees(payload, form)), [(1, "no-id"), (2, "no-id")])
        before = self.text("a.psd")
        s.save(payload, form)
        self.assertEqual(self.text("a.psd"), before.replace(no_id, tree % "Text.,9", 1))

    def numbered(self, name, src):
        """A file of small trees with these IDs; '?': none."""
        self.put(name, "\n\n".join(f"( (IP (N w{i}))" + ("" if x == "?" else f"\n  (ID T.,{x})") + ")"
                                   for i, x in enumerate(src.split())) + "\n")

    def ids_in(self, name):
        return " ".join("?" if "(ID" not in t else t.split("T.,")[1].split(")")[0]
                        for t in self.text(name).strip().split("\n\n"))

    def choice(self, s, *kinds):
        """The form with these choices, and the problems then."""
        payload, form = self.page(s)
        form["newids"] = [json.dumps([k and {"kind": k} for k in kinds])]
        return payload, form, s.check_trees(payload, form)

    def test_reid_the_whole_file(self):
        self.numbered("a.psd", "7 8 ? 9 10 11")
        was = self.text("a.psd")
        s = self.open()
        hit = s.page_data(0)["found"]["hits"][0]
        self.assertEqual({k: hit["fix"][k] for k in ("do", "kind", "id", "changes", "example")},
                         {"do": "ids", "kind": "file", "id": "T.,9", "changes": 3, "example": ["T.,9", "T.,10"]})
        payload, form, now = self.choice(s, "file")
        self.assertEqual((now["hits"], now["newIds"]), ([], {"0": "T.,9"}))
        self.assertEqual(self.text("a.psd"), was)
        result = s.save(payload, form)
        self.assertEqual((result["ids"], result["newids"]), (["T.,9"], [None]))
        self.assertEqual(self.ids_in("a.psd"), "7 8 9 10 11 12")
        self.assertFalse(s.staged)

    def test_letters(self):
        self.numbered("a.psd", "1 2a 2b 3 ? 4 5")
        s = self.open()
        fix = s.page_data(0)["found"]["hits"][0]["fix"]
        self.assertEqual([x["say"] for x in fix["choices"]], [
            "Same sentence as the tree before: 3 → 3a, this tree 3b",
            "Same sentence as the tree after: 4 → 4b, this tree 4a",
            "Reid the whole file: 2 other IDs, this tree 4 …"])
        payload, form, _ = self.choice(s, "before")
        s.save(payload, form)
        self.assertEqual(self.ids_in("a.psd"), "1 2a 2b 3a 3b 4 5")

    def test_a_repeated_id(self):
        self.numbered("a.psd", "1a 1b 2 2 3 4 5 6 7 8 9 10 11")
        s = self.open()
        payload, form, now = self.choice(s, "before")
        self.assertEqual((now["hits"], now["newIds"]), ([], {"0": "T.,2b"}))
        s.save(payload, form)
        self.assertEqual(self.ids_in("a.psd"), "1a 1b 2a 2b 3 4 5 6 7 8 9 10 11")

    def test_only_the_ids_change(self):
        odd = "( (IP   (N a)\n(N b))\n (ID T.,%d))"  # not as Annotald would write it
        self.put("a.psd", "\n\n".join([odd % 1, "( (IP (N c)))", odd % 2, odd % 3]) + "\n")
        s = self.open()
        payload, form, _ = self.choice(s, "file")
        s.save(payload, form)
        self.assertEqual(self.text("a.psd").split("\n\n")[2:], [odd % 3, odd % 4 + "\n"])

    def test_a_choice_on_another_page_holds(self):
        self.numbered("a.psd", "1 2 ? 3 ? 4")
        s = self.open()
        payload, form, now = self.choice(s, "file", None)
        # a number is free for the other tree now
        self.assertEqual([h["fix"]["id"] for h in now["hits"]], ["T.,5"])
        s.stage(payload, form)
        self.assertTrue(s.staged)
        self.assertEqual(s.page_data(0)["newids"], [{"kind": "file", "like": None}, None])

    def test_ids_in_another_file(self):
        self.numbered("a.psd", "1 2 ? 3")
        self.numbered("b.psd", "4 5 6")
        hit = self.open().page_data(0)["found"]["hits"][0]
        self.assertNotIn("fix", hit)
        self.assertIn("b.psd", hit["note"])

    def test_bad_choices(self):
        self.numbered("a.psd", "1 2 ? 3")
        s = self.open()
        for bad in ('[1]', '[{"kind": "x"}]', "[]", "{", '[{"kind": "file", "like": 3}]'):
            payload, form = self.page(s)
            form["newids"] = [bad]
            if bad != "[]":
                self.assertIn("error", s.check_trees(payload, form), bad)

    def test_bare_file_with_ids_inside(self):
        bare = "(IP-MAT (NP (N a) %s)\n\t(VB b)\n\t(ID T,.%d))\n\n"
        self.put("a.psd", bare % ("(, ,)", 1) + bare % ("(N c)", 2))
        s = self.open()
        self.assertEqual(self.kinds(s.page_data(0)["found"]), [(0, "low-punctuation")])
        s.save(*self.page(s, lambda x: x.replace("(, ,))", ") (, ,)")))
        self.assertEqual(self.kinds(s.page_data(0)["found"]), [])
        self.assertEqual(self.text("a.psd").count("(ID"), 2)

    def test_split_word_in_the_next_tree(self):
        self.put("a.psd", "( (IP (N zu@) (N c) (N b@))\n  (ID T,1))\n\n( (IP (N @m) (P x@) (D @y))\n  (ID T,2))\n")
        self.assertEqual(self.kinds(self.open().page_data(0)["found"]), [(0, "lone-split-word")])

    def test_split_tree(self):
        self.put("a.psd", GOOD % 1 + "( (IP (NP (N a)) (NP-1 (N b)))\n  (ID T,9))\n\n" + GOOD % 3)
        s = self.open()
        payload = "( (NP (N a)))\n\n( (IP (NP-1 (N b))) (ID T,9))"
        form = {"page": ["0"], "groups": ["[0, 0]"]}
        self.assertEqual(self.kinds(s.check_trees(payload, form)), [(0, "no-id"), (1, "lone-index")])

    def test_broken_file(self):
        self.put("a.psd", LOW % 1 + "( (IP (N a)\n  (ID T,2))\n")
        self.put("b.psd", LOW % 1)
        s = self.open()
        self.assertEqual([g.doc.path.name for g in s.groups], ["b.psd"])
        note, = s.page_data(0)["notes"]
        self.assertRegex(note, r"a\.psd is not opened.*line 5: .*text editor")

    def test_only_and_empty_trees(self):
        self.put("a.psd", LOW % 1 + "( )\n\n( (IP-1 (N a) (NP ))\n  (ID T,3))\n")
        s = self.open()
        self.assertEqual([g.first_position for g in s.groups], [1, 3])
        s.save(*self.page(s, lambda x: x.replace("(N a)", "(N b)")))
        self.assertIn("( )", self.text("a.psd"))
        self.assertIn("(N b)", self.text("a.psd"))
        s = self.open({"lone-index"})
        self.assertEqual(self.kinds(s.page_data(0)["found"]), [(0, "lone-index")])
        self.assertEqual(s.format_checks, ["indexes"])


class CommandTest(unittest.TestCase):
    setUp, put = SessionTest.setUp, SessionTest.put

    def run_it(self, *args):
        out = io.StringIO()
        with mock.patch.dict("os.environ", XDG_CONFIG_HOME=str(self.dir / "cfg")), \
                mock.patch.object(cli, "run_server", side_effect=lambda httpd, _: httpd.server_close()) as server, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.run(["--format-check", "--no-browser", "-p", "0", *map(str, args), str(self.dir)])
        return code, server.called, out.getvalue()

    def test_opens(self):
        self.put("a.psd", LOW % 1)
        self.put("b.psd", LOW % 1 + "( (IP (N a)\n")
        code, opened, text = self.run_it()
        self.assertEqual((code, opened), (0, True))
        self.assertIn("Warning: b.psd is not opened", text)
        self.assertIn("Editing the 1 tree with problems", text)
        self.assertFalse(self.run_it("--list")[1])

    def test_nothing_to_open(self):
        self.put("a.psd", GOOD % 1)
        self.assertEqual(self.run_it(), (0, False, "No problems in 1 file (1 tree).\n"))
        self.put("a.psd", LOW % 1 + "( (IP (N a)\n")
        code, opened, text = self.run_it()
        self.assertEqual((code, opened), (1, False))
        self.assertIn("no trees to open", text)
        self.assertIn("a.psd:5", text)


if __name__ == "__main__":
    unittest.main()
