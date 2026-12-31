#!/usr/bin/env python3
"""Tests for speechstats with invented data in a temporary GVOICE_HOME."""

import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
import wave
from datetime import datetime, timedelta
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="speechstats-test-")
os.environ["GVOICE_HOME"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parent))
import speechstats as ss  # noqa: E402

SR = ss.SAMPLE_RATE


def reset():
    for name in ("speech.db", "speech.db-wal", "speech.db-shm"):
        try:
            os.unlink(Path(TMP) / name)
        except FileNotFoundError:
            pass
    ss._ready.clear()


def write_clip(name, seconds):
    clips = Path(TMP) / "clips"
    clips.mkdir(exist_ok=True)
    path = clips / name
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"\0\0" * int(seconds * SR))
    return path


def journal_line(when: datetime, msg: str, pid=4242):
    stamp = when.astimezone().isoformat(timespec="seconds")
    return f"{stamp} examplehost voice-daemon[{pid}]: [gvoice {when:%H:%M:%S}] {msg}"


class PausesTest(unittest.TestCase):
    def test_apps_are_called_what_the_launcher_calls_them(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, "applications")
            folder.mkdir()
            (folder / "com.example.Notes.desktop").write_text("[Desktop Entry]\nName=Notes\n\n[Desktop Action new]\nName=New note\n")
            (folder / "other.desktop").write_text("[Desktop Entry]\nStartupWMClass=Example-Chat\nName=Chat\n")
            (folder / "broken.desktop").write_text("nothing here")
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": tmp, "XDG_DATA_DIRS": "/nowhere"}):
                self.assertEqual(ss.app_names(), {"com.example.notes": "Notes", "other": "Chat", "example-chat": "Chat"})

    def test_gaps_between_spans_only(self):
        spans = [{"start": SR * 1, "end": SR * 2}, {"start": SR * 4, "end": SR * 5}]
        pauses, speech = ss.pauses_from_spans(spans, "Hello Alex. Meet me at Example Street 12.")
        self.assertEqual(speech, 2.0)
        self.assertEqual(len(pauses), 1)
        self.assertEqual(pauses[0]["seconds"], 2.0)
        self.assertEqual(pauses[0]["start_s"], 2.0)
        # Halfway through the speech is after word 1; "Alex." ends a clause there.
        self.assertEqual(pauses[0]["after_word_index"], 1)

    def test_snaps_to_punctuation_within_two_words(self):
        raw = "one two three, four five six seven eight"
        spans = [{"start": 0, "end": SR * 2}, {"start": SR * 3, "end": SR * 8}]
        pauses, _ = ss.pauses_from_spans(spans, raw)
        # Uniform guess is word index 0 (2 of 7 seconds of 8 words, minus one), snapped to "three,".
        self.assertEqual(pauses[0]["after_word_index"], 2)

    def test_no_text_no_index(self):
        spans = [{"start": 0, "end": SR}, {"start": SR * 2, "end": SR * 3}]
        pauses, _ = ss.pauses_from_spans(spans, None)
        self.assertIsNone(pauses[0]["after_word_index"])

    def test_empty(self):
        self.assertEqual(ss.pauses_from_spans([], "hi"), ([], 0.0))


class RecordTest(unittest.TestCase):
    def setUp(self):
        reset()

    def test_record_and_mode(self):
        rid = ss.record(time.time(), 3.0, "Send it to Alex Example.", "Send it to Alex Example.",
                        "firefox", "en", None,
                        [{"start": 0, "end": SR}, {"start": SR * 2, "end": SR * 3}])
        self.assertIsNotNone(rid)
        mode = stat.S_IMODE(os.stat(Path(TMP) / "speech.db").st_mode)
        self.assertEqual(mode, 0o600)
        con = ss.connect()
        row = con.execute("SELECT source, pauses, speech_seconds, vad FROM dictations").fetchone()
        self.assertEqual(row[0], "live")
        self.assertEqual(len(json.loads(row[1])), 1)
        self.assertEqual(row[2], 2.0)
        self.assertEqual(row[3], "ok")

    def test_never_raises(self):
        self.assertIsNone(ss.record("not a time", 1.0, "x", None, None, None, None))
        self.assertIsNone(ss.record(time.time(), 1.0, "x", None, None, None, None, spans=[{"bad": 1}]))

    def test_same_clip_once(self):
        a = ss.record(time.time(), 2.0, "first", None, None, "en", "/x/20261201-100000.wav")
        b = ss.record(time.time(), 2.0, "first", None, None, "en", "/x/20261201-100000.wav")
        self.assertIsNotNone(a)
        self.assertIsNone(b)

    def test_threads(self):
        base = time.time()
        errors = []

        def work(k):
            for i in range(25):
                if ss.record(base + k * 100 + i, 1.0, f"word{k} word{i}", None, None, "en", None) is None:
                    errors.append((k, i))

        threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        n = ss.connect().execute("SELECT COUNT(*) FROM dictations").fetchone()[0]
        self.assertEqual(n, 200)


class BackfillTest(unittest.TestCase):
    def setUp(self):
        reset()
        for p in (Path(TMP) / "clips").glob("*.wav") if (Path(TMP) / "clips").exists() else []:
            p.unlink()

    def make(self):
        old = datetime.now().replace(microsecond=0) - timedelta(days=40)
        write_clip(f"{old:%Y%m%d-%H%M%S}.wav", 2.0)  # before the journal: clip only
        t1 = datetime.now().replace(microsecond=0) - timedelta(days=2)
        write_clip(f"{t1:%Y%m%d-%H%M%S}.wav", 4.2)
        t2 = t1 + timedelta(minutes=5)
        write_clip(f"{t2:%Y%m%d-%H%M%S}.wav", 6.0)
        write_clip(f"{t2 + timedelta(minutes=1):%Y%m%d-%H%M%S}.wav", 0.2)  # too short
        lines = [
            journal_line(t1 - timedelta(minutes=1), "listening on http://example.invalid"),
            journal_line(t1, "confidence [en] logprob min -0.1 median -0.1 no_speech max 0.0"),
            journal_line(t1 + timedelta(seconds=1),
                         "4.2s audio -> 0.4s transcribe (10.5x realtime): 'Call Alex, uh, tomorrow.'"),
            journal_line(t1 + timedelta(seconds=2),
                         "pasted (ctrl+v) after clipboard read 0ms, copy+chord 30ms: 'Call Alex, uh, tomorrow.'"),
            journal_line(t1 + timedelta(seconds=2), "release to text in 700ms (recorder stop 40ms)"),
            journal_line(t2 - timedelta(seconds=3),
                         "pasted (ctrl+v) after clipboard read 0ms, copy+chord 30ms: 'Meet at'"),
            journal_line(t2 + timedelta(seconds=1),
                         "6.0s audio -> 0.5s transcribe (12.0x realtime): \"Meet at Example Street 12, I mean 14.\""),
            journal_line(t2 + timedelta(seconds=1), "typed: 'Example Street 14.'"),
            journal_line(t2 + timedelta(seconds=2), "/file /tmp/x.wav: 3.0s audio -> 0.1s (30x realtime)"),
        ]
        return lines

    def test_backfill_is_idempotent(self):
        lines = self.make()
        r1 = ss.backfill(vad=False, journal_lines=lines)
        self.assertEqual(r1["journal_dictations"], 2)
        self.assertEqual(r1["rows_inserted"], 3)
        self.assertEqual(r1["clips_not_imported"], {"shorter than the daemon accepts": 1})
        r2 = ss.backfill(vad=False, journal_lines=lines)
        self.assertEqual(r2["rows_inserted"], 0)
        con = ss.connect()
        rows = con.execute("SELECT source, raw, final, lang, vad FROM dictations ORDER BY at").fetchall()
        self.assertEqual([r[0] for r in rows], ["clip", "journal", "journal"])
        self.assertIsNone(rows[0][1])
        self.assertEqual(rows[1][2], "Call Alex, uh, tomorrow.")
        self.assertEqual(rows[2][2], "Meet at Example Street 14.")
        self.assertEqual(rows[1][3], "en")
        self.assertTrue(all(r[4] == "pending" for r in rows))

    def test_live_row_not_duplicated(self):
        lines = self.make()
        con = ss.connect()
        clip = sorted((Path(TMP) / "clips").glob("*.wav"))[1]
        ss.record(ss.clip_time(clip.name) - 4.2, 4.2, "Call Alex, uh, tomorrow.", None, "kitty",
                  "en", str(clip))
        ss.backfill(vad=False, journal_lines=lines)
        n = con.execute("SELECT COUNT(*) FROM dictations").fetchone()[0]
        self.assertEqual(n, 3)
        self.assertEqual(con.execute("SELECT app FROM dictations WHERE key = ?",
                                     (clip.name,)).fetchone()[0], "kitty")

    def test_forget_survives_backfill(self):
        lines = self.make()
        ss.backfill(vad=False, journal_lines=lines)
        con = ss.connect()
        rid = con.execute("SELECT id FROM dictations WHERE source = 'journal'").fetchone()[0]
        self.assertEqual(ss.forget(rid), 1)
        ss.backfill(vad=False, journal_lines=lines)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM dictations").fetchone()[0], 2)
        ss.forget(everything=True)
        ss.backfill(vad=False, journal_lines=lines)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM dictations").fetchone()[0], 0)


class SummaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reset()
        today = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)
        texts = [
            "Please send the report to Alex Example. Um, actually no wait, send it to Sam.",
            "The meeting at Example Street 12 is moved. I mean, it is cancelled.",
            "Basically the build works now. The tests pass.",
            "Order more coffee beans for the office kitchen.",
        ]
        spans = [{"start": 0, "end": 3 * SR}, {"start": 5 * SR, "end": 9 * SR}]
        for day in range(0, 60):
            for k, text in enumerate(texts):
                at = (today - timedelta(days=day)).timestamp() + k * 600
                ss.record(at, 10.0, text, text, "firefox" if k % 2 else "kitty", "en", None, spans)
        for k in range(50):
            ss.record((today - timedelta(days=k % 5)).timestamp() + 7000 + k, 5.0,
                      "Recent rocket telescope launch.", None, None, "en", None, spans)
        ss.record(today.timestamp() + 30000, 5.0, "こんにちは、元気ですか。", None, None, "ja", None)
        cls.today = today

    def test_shape_and_values(self):
        s = ss.summary()
        t = s["totals"]
        self.assertEqual(t["dictations"], 291)
        self.assertEqual(t["dictations_with_text"], 290)
        self.assertEqual(t["dictations_unspaced_language"], 1)
        per_round = sum(len(ss.words_of(x)) for x in [
            "Please send the report to Alex Example. Um, actually no wait, send it to Sam.",
            "The meeting at Example Street 12 is moved. I mean, it is cancelled.",
            "Basically the build works now. The tests pass.",
            "Order more coffee beans for the office kitchen."])
        self.assertEqual(t["words"], per_round * 60 + 4 * 50)
        self.assertEqual(s["streak_days"]["current"], 60)
        self.assertEqual(s["streak_days"]["longest"], 60)
        self.assertEqual(sum(map(sum, s["heatmap"]["counts"])), 291)
        self.assertEqual(s["pauses"]["median_seconds"], 2.0)
        self.assertEqual(s["pauses"]["n"], 290)
        self.assertEqual(s["corrections"]["dictations_with_one"], 120)
        self.assertEqual(s["fillers"]["counts"]["um"], 60)
        self.assertEqual(s["fillers"]["counts"]["basically"], 60)
        words = [w["word"] for w in s["top_words"]]
        self.assertIn("send", words)
        self.assertNotIn("the", words)
        phrases = [p["phrase"] for p in s["top_phrases"]]
        self.assertIn("coffee beans", " | ".join(phrases))
        self.assertTrue(all(p.split()[0] not in ss.STOPWORDS for p in phrases))
        dist = [d["word"] for d in s["distinctive_last_30_days"] or []]
        self.assertIn("rocket", dist)
        self.assertEqual(s["pace_wpm"]["n"], 290)
        self.assertIsNotNone(s["sentences"]["median_words"])
        self.assertEqual(s["apps"]["n"], 240)
        json.dumps(s)

    def test_days_window_and_cache(self):
        s = ss.summary(days=7)
        self.assertEqual(len(s["per_day"]), 7)
        self.assertEqual(s["totals"]["dictations"], 7 * 4 + 50 + 1)
        t = time.perf_counter()
        ss.summary(days=7)
        self.assertLess(time.perf_counter() - t, 0.3)

    def test_new_dictation_shows_up(self):
        before = ss.summary()["totals"]["dictations"]
        ss.record(time.time() - 5, 3.0, "Water the plants.", None, None, "en", None)
        t = time.perf_counter()
        after = ss.summary()
        self.assertLess(time.perf_counter() - t, 0.3)
        self.assertEqual(after["totals"]["dictations"], before + 1)
        ss.forget(ss.connect().execute("SELECT MAX(id) FROM dictations").fetchone()[0])
        self.assertEqual(ss.summary()["totals"]["dictations"], before)

    def test_too_little_data_is_null(self):
        reset_home = tempfile.mkdtemp(prefix="speechstats-empty-")
        old = os.environ["GVOICE_HOME"]
        os.environ["GVOICE_HOME"] = reset_home
        try:
            ss.record(time.time(), 2.0, "Hello there.", None, None, "en", None)
            s = ss.summary()
            self.assertIsNone(s["distinctive_last_30_days"])
            self.assertIsNone(s["pauses"]["median_seconds"])
            self.assertIsNone(s["pace_wpm"]["median"])
            self.assertIsNone(s["pauses"]["words_before_long_pauses"])
            self.assertIsNone(s["apps"])
        finally:
            os.environ["GVOICE_HOME"] = old


if __name__ == "__main__":
    unittest.main(verbosity=1)
