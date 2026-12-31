#!/usr/bin/env python3
"""What Whisper is told before it listens: it reads 223 tokens and drops the start of the rest."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ["GVOICE_HOME"] = tempfile.mkdtemp(prefix="hints-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import learn  # noqa: E402
import speechstats  # noqa: E402
import voicerules as vr  # noqa: E402

VOCABULARY = """
Oldword
help = halp
you@example.com =~ you at example
# The machines (always hinted), as they are spelled,
# on two lines.
plumbox = Plum box
# People
Zanzo = Sanso
or Zanzo =~ ore Zanso
on Plumday =~ on plum day
""" + "\n".join(f"Filler{n}xq" for n in range(300)) + "\nNewword\n"


class Hints(unittest.TestCase):
    def setUp(self):
        path = Path(os.environ["GVOICE_HOME"]) / "vocabulary"
        path.write_text(VOCABULARY)
        for name, value in (("VOCAB_FILE", path), ("term_uses", lambda: {"Zanzo": 4}),
                            ("extra_terms", lambda: ["Learnedword"])):
            self.addCleanup(setattr, vr, name, getattr(vr, name))
            setattr(vr, name, value)
        words = learn.word_list
        self.addCleanup(setattr, learn, "word_list", words)
        learn.word_list = lambda: ({"help", "on", "or"}, None)
        vr._vocab["stamp"] = None

    def test_the_most_useful_come_first(self):
        self.assertEqual(vr.hint_terms()[:5], ["Learnedword", "plumbox", "Zanzo", "Newword", "Filler299xq"])

    def test_words_whisper_knows_and_addresses_stay_out(self):
        terms = vr.hint_terms()
        for left_out in ("help", "you@example.com", "or Zanzo"):
            self.assertNotIn(left_out, terms)
        self.assertIn("on Plumday", terms)

    def test_it_fits_and_keeps_its_first_sentence(self):
        text = vr.whisper_prompt("This is punctuated.")
        self.assertTrue(text.startswith("This is punctuated. Terms that come up: Learnedword, plumbox, Zanzo, "))
        self.assertLessEqual(vr.count_tokens(text), 223)
        self.assertNotIn("Oldword", text)

    def test_a_change_shows_at_once(self):
        vr.whisper_prompt("One.")
        vr.extra_terms = lambda: ["Freshword"]
        self.assertIn("Freshword", vr.whisper_prompt("One."))

    def test_use_is_counted_in_whole_words_and_recent_dictations(self):
        now = time.time()
        for at, text in ((now, "Zanzo and Zanzo."), (now, "Zanzoes."), (now - 90 * 86400, "Zanzo.")):
            speechstats.record(at, 2.0, text, text, None, "en", None)
        self.assertEqual(speechstats.term_uses(["Zanzo", "Oldword"]), {"Zanzo": 1})


if __name__ == "__main__":
    unittest.main()
