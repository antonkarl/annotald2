import unittest

from annotald2.formatcheck import facts
from annotald2.formatfix import index_choices, lemma_choices, split_choices
from annotald2.psd import parse

PAIR = "( (IP (N f$-f) (N $g-g)))" * 3  # enough to show that the mark is $


def says(choices):
    return [c["say"] for c in choices]


class IndexChoices(unittest.TestCase):
    def one(self, kind, src, on_text=False):
        return says(index_choices(kind, parse(src)[0], [0], on_text))

    def test_labels(self):
        self.assertEqual(self.one("lone-index", "(NP-SBJ-1 (N a))"), ["Remove the index: NP-SBJ", "Link to another node …"])
        self.assertEqual(self.one("malformed-index", "(NP-SBJ-01 (N a))")[0], "Remove the index: NP-SBJ")

    def test_a_trace_is_not_left_without_an_index(self):
        self.assertEqual(self.one("lone-index", "(NP *T*-1)", True), ["Link to another node …"])
        self.assertEqual(self.one("no-index", "(NP *T*)", True), ["Link to another node …"])

    def test_two_indexes(self):
        self.assertEqual(self.one("malformed-index", "(NP *T*-2-3)", True), ["Keep 2: *T*-2", "Keep 3: *T*-3"])


class SplitChoices(unittest.TestCase):
    def choices(self, src, text):
        trees = list(enumerate(parse(src + PAIR)))
        known = facts(trees, set())
        t = trees[0][1]
        paths, found = {}, []

        def visit(n, path):
            paths[id(n)] = path
            if n.is_leaf and n.text == text:
                found.append(n)
            for i, c in enumerate(n.children or []):
                visit(c, [*path, i])
        visit(t, [])
        return split_choices(t, found[0], known, paths)

    def test_the_other_word_lacks_its_mark(self):
        got = self.choices("( (IP (N haf-haf) (D $ið-hinn)))", "$ið-hinn")
        self.assertEqual(says(got), ["Mark the word before: haf$ $ið", "Remove the mark: ið"])
        self.assertEqual([got[0]["edits"][0][k] for k in ("was", "new")], ["haf-haf", "haf$-haf"])
        got = self.choices("( (IP (RP fyrir$-fyrir) (VBN búið-búa)))", "fyrir$-fyrir")
        self.assertEqual(says(got), ["Mark the word after: fyrir$ $búið", "Remove the mark: fyrir"])

    def test_mark_at_the_wrong_end(self):
        got = self.choices("( (IP (RP $út-út) (VBN $skúfuð-skúfa)))", "$skúfuð-skúfa")
        self.assertEqual(says(got)[0], "Move the mark of the word before: út$ $skúfuð")

    def test_punctuation_and_the_edge_of_the_tree(self):
        self.assertEqual(says(self.choices("( (IP (RP til$-til) (, ,-,)))", "til$-til")), ["Remove the mark: til"])
        self.assertEqual(says(self.choices("( (IP (D $ið-hinn) (N a-a)))", "$ið-hinn")), ["Remove the mark: ið"])


class LemmaChoices(unittest.TestCase):
    def test_guesses(self):
        guess = lambda text, sep="-": [(c["word"], c["lemma"]) for c in lemma_choices(parse(f"(N {text})")[0], sep)][0]
        self.assertEqual(guess("mynda--mynd"), ("mynda", "mynd"))
        self.assertEqual(guess('"-"-"'), ('"', '"'))
        self.assertEqual(guess("al=mosin=almuosen", "="), ("al=mosin", "almuosen"))
        self.assertEqual(guess("is"), ("is", ""))


if __name__ == "__main__":
    unittest.main()
