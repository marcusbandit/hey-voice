#!/usr/bin/env python3
"""richtext.py: what counts as a list, how it is written, and finding it again."""
import os
import unittest

import richtext as r

HEAD = '<meta charset="utf-8">'


class Html(unittest.TestCase):
    def test_lists(self):
        for text, want in [
            ("Three things:\n\n1. Milk.\n2. Bread.\n3. Tea & cake.\n\nThanks,\nAlex",
             "<p>Three things:</p><ol><li>Milk.</li><li>Bread.</li><li>Tea &amp; cake.</li></ol><p>Thanks,<br>Alex</p>"),
            ("- Red\n- Blue", "<ul><li>Red</li><li>Blue</li></ul>"),
            ("4. Four\n5. Five", '<ol start="4"><li>Four</li><li>Five</li></ol>'),
            (" and also:\n- <b>\n- c", "<p>&nbsp;and also:</p><ul><li>&lt;b&gt;</li><li>c</li></ul>"),
            ("1. One\n2. Two\n- Red\n- Blue",
             "<ol><li>One</li><li>Two</li></ol><ul><li>Red</li><li>Blue</li></ul>"),
        ]:
            with self.subTest(text):
                self.assertEqual(r.html(text), HEAD + want)

    def test_what_is_no_list(self):
        for text in ("Hello Alex.", "1. One thing only", "In 2026. We met.\nThen we left.", "2026. A year\n1999. Another",
                     "- one dash", "Line\nAnother line", "-5 degrees\n-6 degrees", ""):
            with self.subTest(text):
                self.assertIsNone(r.html(text))


class Find(unittest.TestCase):
    TEXT = "Two things:\n\n1. Buy milk.\n2. Call Alex."

    def test_a_real_list_is_found_without_its_numbers(self):
        self.assertEqual(r.find(self.TEXT, "Hi. " + self.TEXT + " Bye"), self.TEXT)
        self.assertEqual(r.find(self.TEXT, "Hi. Two things:\nBuy milk.\nCall Alex.\nBye"), "Two things:\nBuy milk.\nCall Alex.")
        self.assertEqual(r.find(self.TEXT, "Two things:\n1. Buy milk.\n2. Call Alex."), "Two things:\n1. Buy milk.\n2. Call Alex.")

    def test_something_else_is_not(self):
        self.assertIsNone(r.find(self.TEXT, "Two things:\nBuy milk.\nCall Robin."))
        self.assertIsNone(r.find("Two things. Buy milk.", "Two things.\nBuy milk."))


class Offer(unittest.TestCase):
    def test_no_compositor_is_an_oserror(self):
        old = os.environ.get("WAYLAND_DISPLAY")
        os.environ["WAYLAND_DISPLAY"] = "wayland-none"
        self.addCleanup(lambda: os.environ.__setitem__("WAYLAND_DISPLAY", old) if old else os.environ.pop("WAYLAND_DISPLAY"))
        with self.assertRaises(OSError):
            r.offer("a", "b")


if __name__ == "__main__":
    unittest.main(verbosity=0)
