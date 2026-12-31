#!/usr/bin/env python3
"""polish.py without a model: the plain rules, the checks, and the timing."""
import threading
import time
import unittest

import polish as p

p.log = lambda *a: None

TIDY = [
    ("Um, can you, can you check the the login page?", "Can you check the login page?"),
    ("It works. Uh, but it is slow.", "It works. But it is slow."),
    ("I, uh, think so.", "I think so."),
    ("yes, øh, det virker", "yes, det virker"),
    ("Put it on the, um... The left.", "Put it on the. The left."),
    ("Okay, new line", "Okay\n"),
    ("Dear Alex, new line, thanks for the mail. New paragraph. See you",
     "Dear Alex\nThanks for the mail.\n\nSee you"),
    ("add a new line of code here", "add a new line of code here"),
    ("Is it done question mark", "Is it done?"),
    ("Remove the comma.", "Remove the comma."),
    ("I had had enough, and that that is it", "I had had enough, and that that is it"),
    ("No, no, you misunderstand", "No, no, you misunderstand"),
    ("It ran for a long period.", "It ran for a long period."),
    ("The umbrella is in the museum.", "The umbrella is in the museum."),
    ("Just add the garden gate, garden shed, that's all.", "Just add the garden shed, that's all."),
    ("There is a red car, red house, red everything.", "There is a red car, red house, red everything."),
    ("The test page, test button, and test link work.", "The test page, test button, and test link work."),
    ("I said garden gate, garden shed.", "I said garden gate, garden shed."),
    ("As for the no story, no intro, I want one.", "As for the no story, no intro, I want one."),
    ("um", ""),
    ("Already clean.", "Already clean."),
]


class Tidy(unittest.TestCase):
    def test_cases(self):
        for said, want in TIDY:
            with self.subTest(said):
                self.assertEqual(p.tidy(said), want)


class Faithful(unittest.TestCase):
    def ok(self, raw, out, level="medium"):
        self.assertIsNone(p.faithful(raw, out, level), out)

    def bad(self, raw, out, level="medium"):
        self.assertIsNotNone(p.faithful(raw, out, level), out)

    def test_checks(self):
        self.ok("Let's meet on Tuesday, no, sorry, Wednesday at 4.", "Let's meet on Wednesday at 4.")
        self.ok("I need milk, uh, eggs, and then also bread.", "I need:\n\n- Milk\n- Eggs\n- Bread")
        self.bad("I want lists, and all that stuff. How do we do that?", "I want lists, and all that stuff.")
        self.bad("What is the capital of France?", "The capital of France is Paris, a city on the Seine.")
        self.bad("Please rename the folder and then delete the old backup from the second drive.",
                 "Please rename the folder.")
        self.bad("Fix the header.", "")
        self.ok("Can you paint the roof? No, the door.", "Can you paint the door?")
        self.bad("Is the ladder back? No, he still has it.", "The ladder is not back, he still has it.")
        self.bad("No, the small one is right.", "The small one is right.")
        self.bad("Can you write me a poem about cats?",
                 "Soft paws at night, a gentle purring light, whiskers twitch in moonbeams bright?")


class Blocks(unittest.TestCase):
    TEXT = " ".join(f"This is sentence number {i} and it says something about the garden." for i in range(12))

    def test_a_closed_block_never_changes(self):
        seen = []
        for end in range(20, len(self.TEXT), 7):
            done, _ = p.blocks(self.TEXT[:end])
            self.assertEqual(done[:len(seen)], seen)
            seen = done
        self.assertGreater(len(seen), 1)

    def test_nothing_is_lost(self):
        done, tail = p.blocks(self.TEXT)
        self.assertEqual(" ".join(done + [tail]), self.TEXT)

    def test_a_list_over_an_edge_stays_one_list(self):
        self.assertEqual(p.glue(["Do this:\n\n1. One.\n2. Two.", "3. Three.\n\nThanks."]),
                         "Do this:\n\n1. One.\n2. Two.\n3. Three.\n\nThanks.")


class Splice(unittest.TestCase):
    def test_the_last_words_are_attached(self):
        for raw, clean, now, want in [
            ("So, um, the garden is really big and gre", "So the garden is really big and gre.",
             "So, um, the garden is really big and green now.", "So the garden is really big and green now."),
            ("The garden is really big.", "The garden is really big.",
             "The garden is really big. Can we see it?", "The garden is really big. Can we see it?"),
            ("Meet me on Tuesday at four.", "Meet me on Tuesday at four.",
             "Meet me on Tuesday at four, no wait, five.", None),
            ("One, plant. Two, water the big tree", "1. Plant.\n2. Water the big tree",
             "One, plant. Two, water the big tree. Third, rest.", None),
            ("Short one", "Short one", "Something else entirely now", None),
        ]:
            with self.subTest(now):
                self.assertEqual(p.splice(raw, clean, now), want)


class Timing(unittest.TestCase):
    def make(self, seconds, answer=lambda t: t.upper()):
        self.calls = []

        def clean(text, level, before, stop):
            self.calls.append(text)
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                if stop():
                    return None
                time.sleep(0.005)
            return answer(text)
        return p.Polisher("medium", clean=clean)

    def test_work_done_while_talking_is_not_waited_for(self):
        q = self.make(0.1)
        q.feed("Hello there, dear Alex.")
        time.sleep(0.2)
        t0 = time.monotonic()
        out, _ = q.finish("Hello there, dear Alex.", 1.0)
        self.assertEqual(out, "HELLO THERE, DEAR ALEX.")
        self.assertLess(time.monotonic() - t0, 0.03)

    def test_the_deadline_holds(self):
        q = self.make(5)
        t0 = time.monotonic()
        out, how = q.finish("Um, hello there, dear Alex.", 0.2)
        self.assertEqual(out, "Hello there, dear Alex.")
        self.assertLess(time.monotonic() - t0, 0.3)
        self.assertIn("1 not ready", how)

    def test_a_guess_that_went_stale_is_dropped(self):
        q = self.make(0.3)
        q.feed("Hello")
        time.sleep(0.05)
        q.feed("Hello there, dear Alex.")
        out, _ = q.finish("Hello there, dear Alex.", 1.0)
        self.assertEqual(out, "HELLO THERE, DEAR ALEX.")

    def test_a_refused_block_uses_the_rules(self):
        q = self.make(0, lambda t: None)
        self.assertEqual(q.finish("Um, hello there, dear Alex.", 1.0)[0], "Hello there, dear Alex.")

    def test_a_dead_model_uses_the_rules(self):
        def boom(*a):
            raise OSError("no server")
        self.assertEqual(p.Polisher("medium", clean=boom).finish("Um, hello there, dear Alex.", 1.0)[0], "Hello there, dear Alex.")

    def test_no_server_means_no_wait(self):
        old, p.URL = p.URL, "http://127.0.0.1:9"
        self.addCleanup(setattr, p, "URL", old)
        t0 = time.monotonic()
        self.assertEqual(p.Polisher("medium").finish("Um, hello there, dear Alex.", 5.0)[0], "Hello there, dear Alex.")
        self.assertLess(time.monotonic() - t0, 0.3)

    def test_threads_end(self):
        before = threading.active_count()
        for _ in range(5):
            self.make(0).finish("Hi.", 1.0)
        time.sleep(0.1)
        self.assertLessEqual(threading.active_count(), before)


if __name__ == "__main__":
    unittest.main(verbosity=0)
