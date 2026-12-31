#!/usr/bin/env python3
"""Tests for japanese.py: which words are Japanese, and how they go back into the sentence."""

import unittest

import japanese

HAS = {
    "Show it on the logo. Domo arigato.": ["Domo arigato."],
    "I said doomo arigato. And it wasn't Japanese.": ["doomo arigato."],
    "Nande? Nande desu ka? Nihongo animasen.": ["Nande? Nande desu ka? Nihongo animasen."],
    "Watashi wa Alex desu.": ["Watashi wa Alex desu."],
    "Looks good, arigatou, now ship it.": ["arigatou,"],
    "Konnichiwa, can you open the player?": ["Konnichiwa,"],
    "He said nihon no namae desu and left.": ["nihon no namae desu"],
    "Sumimasen, wakarimasen.": ["Sumimasen, wakarimasen."],
    "Fix the build, onegaishimasu.": ["onegaishimasu."],
}
HAS_NOT = [
    "Open Itadaki on my phone.",
    "Build it on hikarenai, not on tobaseru.",
    "Put Oshi no Ko and Kimi no Na wa on the list.",
    "I am watching Kore wa Zombie Desu ka? again.",
    "Kumo desu ga, nani ka is on the list.",
    "I want sushi and karaoke in Kanazawa.",
    "Show the furigana over the hiragana.",
    "The kaomoji is kawaii, senpai.",
    "No, go to the one I made.",
    "Is Uchi its own project yet?",
    "Hi, so are you.",
]


class Find(unittest.TestCase):
    def test_japanese_is_found(self):
        for text, want in HAS.items():
            with self.subTest(text):
                words = text.split()
                self.assertEqual([" ".join(words[a:b]) for a, b in japanese.find(words)], want)

    def test_english_names_and_titles_are_not(self):
        for text in HAS_NOT:
            with self.subTest(text):
                self.assertEqual(japanese.find(text.split()), [])


class Splice(unittest.TestCase):
    def splice(self, text, *answers):
        self.asked, answers = [], list(answers)

        def hear(start, end):
            self.asked.append((round(start, 2), round(end, 2)))
            return answers.pop(0)
        words = [(" " + w, float(i), i + 0.8) for i, w in enumerate(text.split())]
        return japanese.splice(words, hear)

    def test_a_sentence_of_its_own(self):
        self.assertEqual(self.splice("Show it. Domo arigato.", "どうもありがとう"), "Show it. どうもありがとう。")
        self.assertEqual(self.splice("Nande? Nande desu ka?", "なんで?なんでですか?"), "なんで？なんでですか？")

    def test_inside_an_english_sentence(self):
        self.assertEqual(self.splice("I said domo arigato. And left.", "どうもありがとう。"),
                         "I said どうもありがとう. And left.")

    def test_the_slice_never_takes_in_a_neighbour(self):
        self.splice("I said domo arigato. And left.", "どうもありがとう")
        self.assertEqual(self.asked, [(1.8, 4.0)])

    def test_nonsense_keeps_the_latin_letters(self):
        for bad in ("", "Thank you.", "ご視聴ありがとうございました", "どうも" * 20):
            with self.subTest(bad):
                self.assertEqual(self.splice("Show it. Domo arigato.", bad), "Show it. Domo arigato.")

    def test_a_hyphen_stays_inside_its_word(self):
        words = [(" Check", 0, .4), ("-in", .4, .6), (" done.", .6, 1), (" Arigato.", 2, 3)]
        self.assertEqual(japanese.splice(words, lambda a, b: "ありがとう"), "Check-in done. ありがとう。")

    def test_english_never_asks(self):
        self.assertEqual(self.splice("Open Itadaki now."), "Open Itadaki now.")
        self.assertEqual(self.asked, [])


class Marks(unittest.TestCase):
    def test_japanese_sentences_get_japanese_marks(self):
        self.assertEqual(japanese.marks("Show it. どうもありがとう."), "Show it. どうもありがとう。")
        self.assertEqual(japanese.marks("Why? なんで? なんでですか? 日本語ありません. Right."),
                         "Why? なんで？なんでですか？日本語ありません。 Right.")

    def test_everything_else_stays(self):
        for text in ("I said どうもありがとう. And left.", "Is it 3.5? Yes!", "Wait... no.", "Se på filmbox.app."):
            self.assertEqual(japanese.marks(text), text)


if __name__ == "__main__":
    unittest.main()
