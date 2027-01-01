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
        self.assertEqual(suggest(*have, "?", "T,73", "T,74"), (None, False))
        self.assertEqual(suggest(*have, "?", "T,74", "T,75"), ("T,73", False))
        self.assertEqual(suggest("T,70", "T,71", "?", "T,72a", "T,72b"), (None, False))

    def test_no_order(self):
        self.assertIsNone(suggest("T,8", "T,3", "?", "T,11", "T,1"))


class ChooseTest(unittest.TestCase):
    """'?' chooses, in order; '-' has no ID and does not choose; '.' gets none."""

    def choose(self, src, *kinds, by_tree=False):
        src = src.split()
        have = [None if x in "?-." else "T.," + x for x in src]
        at = [i for i, x in enumerate(src) if x == "?"]
        new, done = ids.choose(have, [x != "." for x in src], ids.Scheme(-1, by_tree),
                               {i: ids.Choice(*k) if isinstance(k, tuple) else ids.Choice(k) for i, k in zip(at, kinds)})
        return " ".join((x or "-").removeprefix("T.,") for x in new) if len(done) == len(at) else None

    def test_same_sentence(self):
        self.assertEqual(self.choose("71 72 ? 73", "before"), "71 72a 72b 73")
        self.assertEqual(self.choose("71 72 ? 73", "after"), "71 72 73a 73b")
        self.assertEqual(self.choose("72a 72b ? 73a 73b", "before"), "72a 72b 72c 73a 73b")
        self.assertEqual(self.choose("72a 72b ? 73a 73b", "after"), "72a 72b 73a 73b 73c")
        self.assertEqual(self.choose("72a ? 72b 73", "before"), "72a 72b 72c 73")
        self.assertIsNone(self.choose("72a ? 72b 73", "after"))
        self.assertEqual(self.choose("1 ? ? 2", "before", "before"), "1a 1b 1c 2")

    def test_letters_out_of_order_stay(self):
        self.assertEqual(self.choose("34a 34b 34b ? 35", "before"), "34a 34b 34b 34c 35")
        self.assertEqual(self.choose("31 31b ? 32", "before"), "31 31b 31c 32")
        self.assertEqual(self.choose("71 ? 72b 73", "after"), "71 72a 72b 73")

    def test_not_past_another_tree_without_an_id(self):
        self.assertIsNone(self.choose("1 - ? 2", "before"))
        self.assertEqual(self.choose("1 . ? 2", "before"), "1a - 1b 2")

    def test_whole_file(self):
        self.assertEqual(self.choose("71 72 ? 73 74", "file"), "71 72 73 74 75")
        self.assertEqual(self.choose("72a 72b ? 73a 73b 74", "file"), "72a 72b 73 74a 74b 75")
        self.assertEqual(self.choose("5 9 ? 10 20", "file"), "5 6 7 8 9")
        self.assertEqual(self.choose("? 1 2", "file"), "1 2 3")
        self.assertIsNone(self.choose("72a ? 72b", "file"))

    def test_a_number_is_left_for_the_other_trees(self):
        self.assertEqual(self.choose("1 2 ? - 3", "file"), "1 2 3 - 5")
        self.assertEqual(self.choose("1 2 . ? 3", "file"), "1 2 - 3 4")
        self.assertEqual(self.choose("1 2 . ? 4", "file", by_tree=True), "1 2 - 4 5")

    def test_what_is_around_the_number(self):
        have = ["B,0973_0978.148", None, "B,0990_0993.149"]
        new, _ = ids.choose(have, [True] * 3, ids.Scheme(-1, False), {1: ids.Choice("file", "B,0980_0985.7")})
        self.assertEqual(new, ["B,0973_0978.148", "B,0980_0985.149", "B,0990_0993.150"])

    def test_numbers_that_start_again(self):
        have = ["A,1", "A,2", None, "A,3", "B,1", "B,2"]
        new, _ = ids.choose(have, [True] * 6, ids.Scheme(-1, False), {2: ids.Choice("file")})
        self.assertEqual(new, ["A,1", "A,2", "A,3", "A,4", "B,1", "B,2"])


if __name__ == "__main__":
    unittest.main()
