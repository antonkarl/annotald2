"""Saving must not damage unusual files: trees without the outer bracket,
empty trees, files with only comments, Windows line endings."""
import tempfile
import unittest
from pathlib import Path

from annotald2.psd import PsdError, canon
from annotald2.server import Document

ONE = "( (IP-MAT (NP-SBJ (PRO he))\n          (VBD left)))"
BARE = "(IP-MAT (NP-SBJ (PRO he))\n        (VBD left))"


class FileSafetyTest(unittest.TestCase):
    def doc(self, text):
        self.path = Path(tempfile.mkdtemp()) / "c.psd"
        self.path.write_bytes(text.encode("utf-8"))
        return Document(self.path, None)

    def save(self, d, old="", new=""):
        """Save as the browser does, with `old` replaced in the bracketing;
        the file's text."""
        payload = "\n\n".join(canon(t) for t in d.trees)
        self.assertIn(old, payload)
        d.save(payload.replace(old, new, 1) if old else payload)
        return self.path.read_bytes().decode("utf-8")

    def assertUnchanged(self, text):
        self.assertEqual(self.save(self.doc(text)), text)

    # --- trees without the outer bracket

    def test_bare_trees_are_kept(self):
        for text in (f"{BARE}\n\n{BARE}\n", f"{BARE}\n\n{ONE}\n", "(N dog)\n", f"(N dog)\n\n{ONE}\n"):
            with self.subTest(text):
                self.assertUnchanged(text)

    def test_the_browser_gets_the_outer_bracket(self):
        d = self.doc(BARE + "\n")
        self.assertEqual(d.page_data(0)["trees"],
                         [["", [["IP-MAT", [["NP-SBJ", [["PRO", "he"]]], ["VBD", "left"]]]]]])

    def test_edited_bare_tree(self):
        out = self.save(self.doc(f"{BARE}\n\n{BARE}\n"), "VBD", "VBP")
        self.assertEqual(out, f"{BARE.replace('VBD', 'VBP')}\n\n{BARE}\n")

    def test_edited_bare_tree_among_others(self):
        rest = ONE.replace("he", "she")
        out = self.save(self.doc(f"{BARE}\n\n{rest}\n\n{rest}\n"), "VBD", "VBP")
        self.assertEqual(out, f"{ONE.replace('VBD', 'VBP')}\n\n{rest}\n\n{rest}\n")

    def test_bare_tree_with_its_id_inside(self):
        # among trees with the bracket: the ID goes with the bracket, and the tree gets no second one
        bare = BARE[:-1] + "\n        (ID T,.2))"
        rest = [ONE[:-1] + f"\n  (ID T,.{i}))" for i in (1, 3)]
        text = f"{rest[0]}\n\n{bare}\n\n{rest[1]}\n"
        self.assertUnchanged(text)
        new = ONE[:-1].replace("VBD", "VBP") + "\n  (ID T,.2))"
        out = self.save(self.doc(text), "(VBD left)) (ID T,.2)", "(VBP left)) (ID T,.2)")
        self.assertEqual(out, f"{rest[0]}\n\n{new}\n\n{rest[1]}\n")
        self.assertUnchanged(f"{bare}\n\n{bare.replace('T,.2', 'T,.3')}\n")  # a file of them: inside

    def test_bare_tree_with_two_daughters_gets_the_bracket(self):
        # two nodes at the top cannot be written without it
        out = self.save(self.doc(BARE + "\n"), "(IP-MAT (NP-SBJ (PRO he)) (VBD left))", "(NP-SBJ (PRO he)) (VBD left)")
        self.assertEqual(out, "( (NP-SBJ (PRO he))\n  (VBD left))\n")

    # --- empty trees

    def test_empty_tree_is_kept(self):
        self.assertUnchanged(f"( )\n\n{ONE}\n")
        out = self.save(self.doc(f"( )\n\n{ONE}\n"), "VBD", "VBP")
        self.assertEqual(out, f"( )\n\n{ONE.replace('VBD', 'VBP')}\n")

    def test_new_empty_tree_is_refused(self):
        d = self.doc(f"( )\n\n{ONE}\n")
        with self.assertRaises(PsdError):
            d.save("( )\n\n( )")

    # --- no trees

    def test_files_without_trees_are_kept(self):
        for text in ("", " \n\n", "/* only a comment */\n", "/* a */\n\n/~* b *~/"):
            with self.subTest(text):
                self.assertUnchanged(text)

    def test_deleting_every_tree_and_undoing_it(self):
        d = self.doc(f"/* a */\n\n{ONE}\n")
        payload = canon(d.trees[0])
        d.save("")
        self.assertIn("/* a */", self.path.read_text())
        d.save(payload)
        self.assertEqual(self.path.read_text(), f"/* a */\n\n{ONE}\n")

    # --- a byte order mark

    def test_byte_order_mark_is_kept(self):
        for text in (f"\ufeff{ONE}\n", f"\ufeff/* a */\n{ONE}\n", "\ufeff", f"{ONE}\n\n\ufeff{ONE}\n"):
            self.assertUnchanged(text)
        self.assertEqual(self.save(self.doc(f"\ufeff{ONE}\n"), "VBD", "VBP"), f"\ufeff{ONE}\n".replace("VBD", "VBP"))

    # --- line endings

    def test_windows_line_endings(self):
        text = f"/* a\nb */\n{ONE}\n\n{ONE}\n".replace("\n", "\r\n")
        self.assertUnchanged(text)
        self.assertEqual(self.save(self.doc(text), "VBD", "VBP"), text.replace("VBD", "VBP", 1))

    def test_windows_split_tree(self):
        text = f"{ONE}\n".replace("\n", "\r\n")
        out = self.save(self.doc(text), "( (IP-MAT (NP-SBJ (PRO he)) (VBD left)))", "( (NP-SBJ (PRO he)))\n\n( (VBD left))")
        self.assertEqual(out, "( (NP-SBJ (PRO he)))\r\n\r\n( (VBD left))\r\n")

    def test_mixed_line_endings(self):
        # only the edited tree changes, to the most common ending
        crlf = ONE.replace("he", "she").replace("\n", "\r\n")
        text = f"{ONE}\n\n{crlf}\n\n{ONE}\n"
        self.assertUnchanged(text)
        out = self.save(self.doc(text), "VBD", "VBP")
        self.assertEqual(out, f"{ONE.replace('VBD', 'VBP')}\n\n{crlf}\n\n{ONE}\n")
        out = self.save(self.doc(text), "(PRO she)) (VBD", "(PRO she)) (VBP")
        self.assertEqual(out, text.replace(crlf, ONE.replace("he", "she").replace("VBD", "VBP")))

    def test_windows_layout_is_recognized(self):
        ids = ONE[:-1] + " (ID C,.1))\n"
        a, b = self.doc(ids), self.doc(ids.replace("\n", "\r\n"))
        self.assertTrue(a.layout.id_inline)
        self.assertEqual(a.layout, b.layout)


if __name__ == "__main__":
    unittest.main()
