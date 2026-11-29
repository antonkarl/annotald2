"""Changed trees keep the file's own ID placement."""
import tempfile
import unittest
from pathlib import Path

from annotald2.psd import Layout, parse
from annotald2.server import Document

SAME_LINE = """( (IP-MAT (NP-SBJ (PRO-N Hann-hann))
\t  (VBDI kom-koma)
\t  (. .-.)) (ID T,.1))

( (IP-MAT (NP-SBJ (PRO-N Hún-hún))
\t  (VBDI fór-fara)
\t  (. .-.)) (ID T,.2))
"""

OWN_LINE = """( (IP-MAT (NP-SBJ (PRO he))
          (VBD came)
          (. .))
  (ID T,.1))

( (IP-MAT (NP-SBJ (PRO she))
          (VBD left)
          (. .))
  (ID T,.2))
"""


class IdLayoutTest(unittest.TestCase):
    def save_edited(self, text, old, new):
        p = Path(tempfile.mkdtemp()) / "t.psd"
        p.write_text(text, encoding="utf-8")
        d = Document(p, None)
        trees = parse(d.render(d.trees)[0])
        target = trees[1].children[0].children[1]
        self.assertEqual(target.label, old)
        target.label = new
        d.write_trees(trees)
        return p.read_text(encoding="utf-8")

    def test_detect(self):
        self.assertTrue(Layout.detect(SAME_LINE).id_inline)
        self.assertFalse(Layout.detect(OWN_LINE).id_inline)

    def test_same_line_file_keeps_ids_on_the_last_line(self):
        out = self.save_edited(SAME_LINE, "VBDI", "VBDS")
        self.assertIn("(VBDS fór-fara)\n\t  (. .-.)) (ID T,.2))", out)
        self.assertNotIn("\n  (ID", out)
        self.assertTrue(out.startswith(SAME_LINE.split("\n\n")[0]))  # the other tree as it was

    def test_own_line_file_keeps_ids_on_their_own_line(self):
        out = self.save_edited(OWN_LINE, "VBD", "VBN")
        self.assertIn("(VBN left)\n          (. .))\n  (ID T,.2))", out)


if __name__ == "__main__":
    unittest.main()
