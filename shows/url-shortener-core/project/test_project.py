import re
import unittest

from shortener import URLShortener


class TestURLShortener(unittest.TestCase):
    def test_basic_round_trip(self):
        s = URLShortener()
        code = s.shorten("https://example.com/page")
        self.assertIsInstance(code, str)
        self.assertTrue(code)
        self.assertEqual(s.resolve(code), "https://example.com/page")

    def test_http_url_and_exact_original_preserved(self):
        s = URLShortener()
        url = "http://example.com/a/b?x=1&y=2#frag"
        code = s.shorten(url)
        self.assertEqual(s.resolve(code), url)

    def test_same_url_twice_same_code_count_stays_one(self):
        s = URLShortener()
        first = s.shorten("https://example.com/page")
        second = s.shorten("https://example.com/page")
        self.assertEqual(first, second)
        self.assertEqual(s.count(), 1)

    def test_resolve_unknown_code_returns_none(self):
        s = URLShortener()
        s.shorten("https://example.com/page")
        self.assertIsNone(s.resolve("does-not-exist"))
        self.assertIsNone(s.resolve(""))
        self.assertIsNone(s.resolve(None))

    def test_invalid_urls_raise_value_error(self):
        s = URLShortener()
        for bad in ["", "   ", "not a url", "example.com", "www.example.com",
                    "https://", "http://", "ftp://example.com/file",
                    "https://exa mple.com", "https://example.com/a b",
                    None, 123]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    s.shorten(bad)
        self.assertEqual(s.count(), 0)

    def test_distinct_urls_distinct_url_safe_codes(self):
        s = URLShortener()
        codes = [s.shorten(f"https://example.com/page/{i}") for i in range(50)]
        self.assertEqual(len(set(codes)), 50)
        for code in codes:
            self.assertRegex(code, r"^[A-Za-z0-9_-]+$")
        for i, code in enumerate(codes):
            self.assertEqual(s.resolve(code), f"https://example.com/page/{i}")

    def test_count_reflects_distinct_urls(self):
        s = URLShortener()
        self.assertEqual(s.count(), 0)
        s.shorten("https://example.com/one")
        self.assertEqual(s.count(), 1)
        s.shorten("https://example.com/two")
        s.shorten("https://example.com/one")
        self.assertEqual(s.count(), 2)

    def test_instances_are_independent(self):
        a = URLShortener()
        b = URLShortener()
        code = a.shorten("https://example.com/only-in-a")
        self.assertEqual(a.count(), 1)
        self.assertEqual(b.count(), 0)
        self.assertIsNone(b.resolve(code))


if __name__ == "__main__":
    unittest.main()
