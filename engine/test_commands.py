#!/usr/bin/env python3
"""commands.py without a model or a window."""
import json
import tempfile
import unittest
from pathlib import Path

import commands as c


class Said(unittest.TestCase):
    def test_meetings_and_notes_are_orders_only_when_said_plainly(self):
        for said, want in (("Start a meeting.", "start"), ("stop the meeting", "stop"), ("Start recording the meeting.", "start"),
                           ("End this meeting now.", "stop"), ("Start the meeting notes with a greeting.", None),
                           ("Write that we stop the meeting early.", None)):
            self.assertEqual(c.meeting_order(said), want, said)
        self.assertEqual(c.note_text("Take a note: buy film for the camera."), "Buy film for the camera.")
        self.assertEqual(c.note_text("take a note that the ferry leaves at ten"), "The ferry leaves at ten")
        self.assertIsNone(c.note_text("Write a note to Alex saying thanks."))
        self.assertIsNone(c.note_text("Take a note."))

    def test_enter(self):
        for text, want in [
            ("Ship it. Press enter.", ("Ship it.", True)),
            ("Ship it, press enter", ("Ship it", True)),
            ("Press enter.", ("", True)),
            ("It breaks when I press enter.", ("It breaks when I press enter.", False)),
            ("Press enter to go on.", ("Press enter to go on.", False)),
        ]:
            with self.subTest(text):
                self.assertEqual(c.split_enter(text), want)

    def test_hey(self):
        self.assertEqual(c.spoken_command("Hey Voice, make this shorter."), "make this shorter.")
        self.assertEqual(c.spoken_command("Hey, Voice. Reply saying Thursday works."), "Reply saying Thursday works.")
        self.assertIsNone(c.spoken_command("Hey, the flow of this page is wrong."))
        self.assertIsNone(c.spoken_command("Hey Voice."))
        self.assertEqual(c.spoken_command("hey voice can you make this shorter"), "can you make this shorter")
        for talk in ("Hey, voice notes are great.", "Hey, voice is hard to get right.", "Hey Voice-over people.",
                     "Hey voices, stop.", "Okay, voice your opinion.", "Hey Flow, make this shorter."):
            self.assertIsNone(c.spoken_command(talk), talk)

    def test_lookup(self):
        self.assertTrue(c.lookup_url("Ask Perplexity how tall Example Tower is.").endswith("how%20tall%20Example%20Tower%20is"))
        self.assertIsNone(c.lookup_url("Make this look up to date."))

    def test_named_rewrite(self):
        self.assertEqual(c.find_rewrite("Polish this.")["name"], "Polish")
        self.assertEqual(c.find_rewrite("Turn this into bullet points")["name"], "Bullet points")
        self.assertIsNone(c.find_rewrite("Polish the shoes of the king"))


class Files(unittest.TestCase):
    def setUp(self):
        home = Path(tempfile.mkdtemp())
        self.old = c.SNIPPETS_FILE, c.REWRITES_FILE
        c.SNIPPETS_FILE, c.REWRITES_FILE = home / "s.json", home / "r.json"
        self.addCleanup(lambda: (setattr(c, "SNIPPETS_FILE", self.old[0]), setattr(c, "REWRITES_FILE", self.old[1])))

    def test_snippets(self):
        c.save_snippets([{"trigger": "my address", "text": "Example Street 12\n1234 Sometown"},
                         {"trigger": "address", "text": "wrong"}])
        self.assertEqual(c.expand_snippets("My address."), "Example Street 12\n1234 Sometown")
        self.assertEqual(c.expand_snippets("Send it to my address, please."),
                         "Send it to Example Street 12\n1234 Sometown, please.")
        self.assertEqual(c.expand_snippets("The addresses are old."), "The addresses are old.")

    def test_only_one_rewrite_runs_by_itself(self):
        rows = c.save_rewrites([{"name": "A", "prompt": "a", "auto": True}, {"name": "B", "prompt": "b", "auto": True}])
        self.assertEqual([r["auto"] for r in rows], [True, False])

    def test_a_broken_file_is_not_fatal(self):
        c.SNIPPETS_FILE.write_text("{nope")
        self.assertEqual(c.expand_snippets("Hello."), "Hello.")


if __name__ == "__main__":
    unittest.main(verbosity=0)
