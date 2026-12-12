import unittest

from chunker import chunk_text


class TestChunkText(unittest.TestCase):
    def test_short_text_single_chunk(self):
        self.assertEqual(chunk_text("hello world", 20), ["hello world"])

    def test_whitespace_normalised(self):
        self.assertEqual(chunk_text("  hello   world\nagain\t ", 30),
                         ["hello world again"])

    def test_long_text_split_each_chunk_within_limit_greedy(self):
        text = "one two three four five six"
        result = chunk_text(text, 13)
        self.assertEqual(result, ["one two three", "four five six"])
        for chunk in result:
            self.assertLessEqual(len(chunk), 13)

    def test_never_splits_mid_word(self):
        result = chunk_text("alpha beta gamma delta", 11)
        self.assertEqual(result, ["alpha beta", "gamma delta"])
        for chunk in result:
            for word in chunk.split():
                self.assertIn(word, ["alpha", "beta", "gamma", "delta"])

    def test_single_word_longer_than_max_is_own_chunk(self):
        result = chunk_text("hi supercalifragilistic bye", 5)
        self.assertEqual(result, ["hi", "supercalifragilistic", "bye"])

    def test_long_word_own_chunk_even_with_overlap(self):
        result = chunk_text("hi supercalifragilistic bye", 5, overlap=1)
        self.assertEqual(result, ["hi", "supercalifragilistic", "bye"])

    def test_overlap_repeats_trailing_words(self):
        result = chunk_text("alpha beta gamma delta epsilon", 16, overlap=1)
        self.assertEqual(
            result,
            ["alpha beta gamma", "gamma delta", "delta epsilon"],
        )

    def test_overlap_two_words_trimmed_to_fit_next_word(self):
        result = chunk_text("alpha beta gamma delta epsilon", 16, overlap=2)
        self.assertEqual(
            result,
            ["alpha beta gamma", "beta gamma delta", "delta epsilon"],
        )
        for chunk in result:
            self.assertLessEqual(len(chunk), 16)

    def test_empty_and_whitespace_only(self):
        self.assertEqual(chunk_text("", 10), [])
        self.assertEqual(chunk_text("   \n\t  ", 10), [])

    def test_joining_without_overlap_preserves_all_words_in_order(self):
        text = "the quick brown fox jumps over the lazy dog again and again"
        result = chunk_text(text, 15)
        self.assertEqual(" ".join(result).split(), text.split())
        for chunk in result:
            self.assertLessEqual(len(chunk), 15)

    def test_exact_fit_and_one_word_chunks(self):
        self.assertEqual(chunk_text("abcd efgh", 9), ["abcd efgh"])
        self.assertEqual(chunk_text("aa bb cc", 2), ["aa", "bb", "cc"])

    def test_invalid_arguments_raise_value_error(self):
        with self.assertRaises(ValueError):
            chunk_text("hello world", 0)
        with self.assertRaises(ValueError):
            chunk_text("hello world", -3)
        with self.assertRaises(ValueError):
            chunk_text("hello world", 10, overlap=-1)


if __name__ == "__main__":
    unittest.main()
