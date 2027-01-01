import unittest

from annotald2 import ids


def suggest(*have, wants=None):
    """For the tree marked '?'; None: a tree that gets no ID."""
    at = have.index("?")
    wants = [x is not None for x in have]
    given = [None if x == "?" else x for x in have]
    how = ids.scheme(given)
    return ids.suggest(given, wants, at, how) if how else None


class SuggestTest(unittest.TestCase):
    def test_numbers_of_the_trees_with_ids(self):
        a = [f"1605_Hesse.,{i}" for i in range(270, 280)]
        self.assertEqual(suggest(a[0], None, a[1], "?", a[3], a[4]), ("1605_Hesse.,272", False))
        self.assertEqual(suggest(a[0], None, a[1], None, a[2], "?", a[3], a[4]), (None, False))

    def test_numbers_of_all_the_trees(self):
        self.assertEqual(suggest("A,1.1", None, "A,1.3", None, "?", "A,1.6"), ("A,1.5", False))

    def test_two_without_an_id(self):
        have = ["T,1", "T,2", None, None, "T,5"]
        how = ids.scheme(have)
        self.assertEqual(ids.suggest(have, [True] * 5, 3, how), ("T,4", False))

    def test_what_is_around_the_number(self):
        self.assertEqual(suggest("B,1_0_0973_0978.148", "B,1_0_0979_0981.149", "?", "B,1_0_0990_0993.151"),
                         ("B,1_0_0979_0981.150", True))
        self.assertEqual(suggest("OSHel.1.1-5", "OSHel.2.5-9", "?", "OSHel.4.12-14", "OSHel.5.14"),
                         ("OSHel.3.5-9", True))

    def test_first_and_last_tree(self):
        self.assertEqual(suggest("?", "T,8", "T,9"), ("T,7", False))
        self.assertEqual(suggest("?", "T,1", "T,2"), (None, False))
        self.assertEqual(suggest("T,8", "T,9", "?"), ("T,10", False))

    def test_zeros_before_the_number(self):
        self.assertEqual(suggest("T.008", "T.009", "?", "T.011"), ("T.010", False))

    def test_letters(self):
        have = ["T,70", "T,71", "T,72a", "T,72b"]
        self.assertEqual(suggest(*have, "?", "T,73", "T,74"), ("T,72c", True))
        self.assertEqual(suggest(*have, "?", "T,74", "T,75"), ("T,73", True))
        self.assertEqual(suggest("T,70", "T,71", "?", "T,72a", "T,72b"), (None, False))

    def test_no_order(self):
        self.assertIsNone(suggest("T,8", "T,3", "?", "T,11", "T,1"))


if __name__ == "__main__":
    unittest.main()
