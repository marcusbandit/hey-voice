#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["websockets>=13", "numpy>=1.26"]
# ///
"""The daemon's cancel, restore and clip keeping, checked without a microphone,
a model or a window. ./check runs this.

Every test gets its own GVOICE_HOME, so nothing here touches the real clips,
history, state or sound.
"""
import asyncio
import importlib.machinery
import importlib.util
import os
import shutil
import struct
import sys
import tempfile
import time
import types
import unittest
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
_import_home = tempfile.mkdtemp(prefix="gvoice-test-")
os.environ["GVOICE_HOME"] = _import_home
os.environ["GVOICE_RULES_HOME"] = str(HERE)
os.environ["GVOICE_CONFIG"] = _import_home
# Nothing listens there: these tests check what happens without the model.
os.environ["GVOICE_POLISH_URL"] = "http://127.0.0.1:9"

loader = importlib.machinery.SourceFileLoader("voice_daemon", str(HERE / "voice-daemon"))
spec = importlib.util.spec_from_loader("voice_daemon", loader)
vd = importlib.util.module_from_spec(spec)
loader.exec_module(vd)
vd.log = lambda *a: None
# Never the user's real text boxes.
vd.field.focused = lambda window=None, budget=0.05: vd.field.unknown("test")
shutil.rmtree(_import_home, ignore_errors=True)

SR = vd.SAMPLE_RATE


def silence(seconds: float) -> bytes:
    return bytes(int(seconds * SR) * 2)


class Quiet:
    """Stands in for media.Media: a test must never pause real music."""

    def hold(self): pass
    def release(self): pass
    def release_now(self, timeout=3.0): pass
    def holding(self): return []


class Fixture(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = Path(tempfile.mkdtemp(prefix="gvoice-home-"))
        self.addCleanup(shutil.rmtree, home, True)
        for name in ("SHARE", "STATE_FILE", "HISTORY_FILE", "CLIP_DIR", "TOKEN_FILE"):
            old = getattr(vd, name)
            setattr(vd, name, home if name == "SHARE" else home / old.name)
        self.home = home
        self.typed = []
        self.decoded = []

    def daemon(self):
        d = vd.Daemon()
        d.media = Quiet()
        d.notice = lambda text: None    # nothing on the user's real screen
        d.loop = asyncio.get_running_loop()
        d.model = object()
        d.model_ready.set()

        def decode_piece(raw, lane="main"):
            self.decoded.append(len(raw))
            return "and the rest"
        d.decode_piece = decode_piece

        async def type_with_phase(text, force_type=False, separate=False, released_at=None,
                                  exact=False, enter=False):
            self.typed.append(text)
            self.entered = enter
            d.typed_exact, d.typed_into = text, {"address": "0x1", "class": "example"}
        d.type_with_phase = type_with_phase
        return d

    def recording(self, d, seconds=4.0, pieces=(("first part", 2.0),)):
        """Put d in the middle of a dictation: audio in hand, pieces already transcribed."""
        d.listening = True
        d.phase = "listening"
        d.audio = bytearray(silence(seconds))
        d.pre_pieces = [{"start": 0, "end": int(end * SR) * 2, "text": text, "checked": True}
                        for text, end in pieces]

    def wait_for_clips(self, d):
        for t in d.clip_threads:
            t.join(timeout=5)


class CancelKeepsAudio(Fixture):
    async def test_cancel_while_listening_saves_the_clip(self):
        d = self.daemon()
        self.recording(d, seconds=4.0)
        self.assertTrue(d.begin_cancel("test"))
        self.wait_for_clips(d)
        take = d.cancelled_take
        self.assertIsNotNone(take)
        with wave.open(take["clip"], "rb") as w:
            self.assertEqual(w.getnframes(), 4 * SR)
        self.assertEqual(take["pieces"], ["first part"])
        self.assertEqual(take["from"], 2 * SR * 2)
        self.assertFalse(d.listening)
        self.assertEqual(self.typed, [])

    async def test_cancel_types_nothing_and_keeps_history_clean(self):
        d = self.daemon()
        self.recording(d)
        d.begin_cancel("test")
        self.wait_for_clips(d)
        self.assertEqual(d.history, [])
        self.assertEqual(d.last_text, "")

    async def test_take_survives_a_restart(self):
        d = self.daemon()
        self.recording(d)
        d.begin_cancel("test")
        self.wait_for_clips(d)
        again = self.daemon()
        self.assertIsNotNone(again.cancelled_take)
        self.assertIsNone(again.cancelled_take["audio"])
        await again.restore_cancelled()
        self.assertEqual(self.typed, ["first part and the rest"])
        # Only the audio after the pieces was decoded, read back from the clip.
        self.assertEqual(self.decoded, [2 * SR * 2])

    async def test_a_stray_short_cancel_does_not_replace_the_kept_one(self):
        d = self.daemon()
        self.recording(d, seconds=50.0)
        d.begin_cancel("test")
        kept = d.cancelled_take
        self.recording(d, seconds=0.1, pieces=())
        d.begin_cancel("test")
        self.wait_for_clips(d)
        self.assertIs(d.cancelled_take, kept)

    async def test_cancel_while_processing_keeps_the_finished_text(self):
        d = self.daemon()
        d.listening = True
        d.audio = bytearray(silence(3.0))
        d.last_clip = None
        d.stop_recording = lambda: 3.0
        loop = asyncio.get_running_loop()

        def transcribe():
            # The ESC lands while Whisper is still busy.
            asyncio.run_coroutine_threadsafe(self._cancel(d), loop).result()
            return "said while processing"
        d.transcribe = transcribe
        d.clipboard_snapshot = lambda: None
        await d.stop_listening()
        self.assertEqual(self.typed, [])
        self.assertEqual(d.cancelled_take["text"], "said while processing")
        await d.restore_cancelled()
        self.assertEqual(self.typed, ["said while processing"])
        self.assertEqual(self.decoded, [])

    async def test_the_cancel_event_says_whether_this_dictation_was_kept(self):
        d = self.daemon()
        sent = []
        d.emit = lambda **extra: sent.append(extra)
        self.recording(d)
        d.begin_cancel("test")
        self.recording(d, seconds=0.1, pieces=())
        d.begin_cancel("test")
        self.assertEqual([e["kept"] for e in sent], [True, False])

    async def test_a_stray_short_cancel_keeps_nothing_even_alone(self):
        d = self.daemon()
        d.last_text = "the real dictation"
        self.recording(d, seconds=0.1, pieces=())
        d.begin_cancel("test")
        self.assertIsNone(d.cancelled_take)
        await d.retype_last()
        self.assertEqual(self.typed, ["the real dictation"])

    async def test_stream_cancelled_while_processing_is_still_a_stream(self):
        d = self.daemon()
        d.phase = "processing"
        d.streaming = False   # stop_listening cleared it already
        d.audio = bytearray(silence(6.0))
        d.stream_flush = 4 * SR * 2
        d.stream_typed = ["already on the page"]
        d.begin_cancel("test")
        await d.restore_cancelled()
        self.assertEqual(self.typed, ["and the rest"])

    async def _cancel(self, d):
        self.assertTrue(d.begin_cancel("test"))


class Restore(Fixture):
    async def test_restore_types_it_and_puts_it_in_history(self):
        d = self.daemon()
        self.recording(d)
        d.begin_cancel("test")
        await d.restore_cancelled()
        self.assertEqual(self.typed, ["first part and the rest"])
        self.assertEqual(d.last_text, "first part and the rest")
        self.assertEqual(d.history[0]["text"], "first part and the rest")
        self.assertIsNone(d.cancelled_take)

    async def test_retype_restores_when_the_cancel_is_the_newest(self):
        d = self.daemon()
        d.last_text = "an older dictation"
        self.recording(d)
        d.begin_cancel("test")
        await d.retype_last()
        self.assertEqual(self.typed, ["first part and the rest"])

    async def test_retype_replays_a_newer_dictation_and_restore_still_restores(self):
        d = self.daemon()
        self.recording(d)
        d.begin_cancel("test")
        self.wait_for_clips(d)
        # A normal dictation after the cancel.
        d.last_text = "something newer"
        d.cancelled_take["newest"] = False
        await d.retype_last()
        self.assertEqual(self.typed, ["something newer"])
        await d.restore_cancelled()
        self.assertEqual(self.typed, ["something newer", "first part and the rest"])

    async def test_streaming_restore_types_only_what_was_not_typed(self):
        d = self.daemon()
        d.listening = True
        d.phase = "listening"
        d.streaming = True
        d.audio = bytearray(silence(6.0))
        d.stream_flush = 4 * SR * 2
        d.stream_typed = ["already on the page"]
        d.begin_cancel("test")
        await d.restore_cancelled()
        self.assertEqual(self.typed, ["and the rest"])
        self.assertEqual(d.last_text, "already on the page and the rest")


class RestoreFailures(Fixture):
    async def test_a_failed_restore_hands_retype_back(self):
        d = self.daemon()
        d.last_text = "older"
        self.recording(d)
        d.begin_cancel("test")
        self.wait_for_clips(d)
        d.cancelled_take["audio"] = None
        Path(d.cancelled_take["clip"]).write_bytes(b"not a wav")
        await d.retype_last()
        self.assertEqual(self.typed, [])
        self.assertIsNotNone(d.cancelled_take)
        await d.retype_last()
        self.assertEqual(self.typed, ["older"])

    async def test_no_model_keeps_the_take(self):
        d = self.daemon()
        self.recording(d)
        d.begin_cancel("test")
        d.model = None
        d.model_ready.set()
        await d.restore_cancelled()
        self.assertEqual(self.typed, [])
        self.assertIsNotNone(d.cancelled_take)

    async def test_an_unwritten_clip_is_not_loaded_after_a_restart(self):
        d = self.daemon()
        self.recording(d)
        d.begin_cancel("test")
        self.wait_for_clips(d)
        Path(d.cancelled_take["clip"]).write_bytes(b"")
        self.assertIsNone(self.daemon().cancelled_take)

    async def test_a_new_dictation_during_a_restore_can_be_cancelled(self):
        d = self.daemon()
        d.restoring = True
        self.assertTrue(d.can_cancel())
        d.phase = "processing"
        self.assertEqual(d.cancel_request(request("by=island")).status_code, 409)
        self.recording(d)
        self.assertEqual(d.cancel_request(request("by=island")).status_code, 200)


class ClipPruning(Fixture):
    def make(self, name, size):
        vd.CLIP_DIR.mkdir(parents=True, exist_ok=True)
        path = vd.CLIP_DIR / name
        path.write_bytes(bytes(size))
        return path

    def test_cancelled_clip_is_never_pruned(self):
        old_budget = vd.CLIP_BUDGET_BYTES
        vd.CLIP_BUDGET_BYTES = 1500
        try:
            cancelled = self.make("20260101-000000.wav", 1000)
            middle = self.make("20260101-000001.wav", 1000)
            # Same second as the next one: its name sorts first, its time last.
            newest = self.make("20260101-000002-2.wav", 1000)
            later = self.make("20260101-000002.wav", 1000)
            for i, path in enumerate([cancelled, middle, later, newest]):
                os.utime(path, (1000 + i, 1000 + i))
            vd.prune_clips(keep=[str(cancelled)])
            self.assertTrue(cancelled.exists())
            self.assertFalse(middle.exists())
            self.assertFalse(later.exists())
            self.assertTrue(newest.exists())
        finally:
            vd.CLIP_BUDGET_BYTES = old_budget

    def test_two_clips_in_one_second_do_not_overwrite(self):
        vd.CLIP_DIR.mkdir(parents=True, exist_ok=True)
        first = vd.new_clip_path()
        first.touch()
        self.assertNotEqual(first, vd.new_clip_path())


class FakeWitness:
    def __init__(self, answer):
        self.answer = answer

    def pressed_within(self, seconds):
        return self.answer

    def open(self): return True
    def close(self): pass


def request(query):
    return types.SimpleNamespace(path=f"/cancel?{query}", headers={})


class EscapeMustBeReal(Fixture):
    async def test_escape_without_a_key_press_is_refused(self):
        d = self.daemon()
        self.recording(d)
        d.escape = FakeWitness(False)
        reply = d.cancel_request(request("by=escape"))
        self.assertEqual(reply.status_code, 412)
        self.assertTrue(d.listening)
        self.assertIsNone(d.cancelled_take)

    async def test_escape_with_a_key_press_cancels(self):
        d = self.daemon()
        self.recording(d)
        d.escape = FakeWitness(True)
        self.assertEqual(d.cancel_request(request("by=escape")).status_code, 200)
        self.assertFalse(d.listening)

    async def test_the_island_button_cancels_without_a_key(self):
        d = self.daemon()
        self.recording(d)
        d.escape = FakeWitness(False)
        self.assertEqual(d.cancel_request(request("by=island")).status_code, 200)

    async def test_nothing_to_cancel(self):
        d = self.daemon()
        self.assertEqual(d.cancel_request(request("by=escape")).status_code, 409)


class Witness(unittest.TestCase):
    def feed(self, *events):
        r, w = os.pipe()
        os.set_blocking(r, False)
        for at, code, value in events:
            sec = int(at)
            os.write(w, vd.EscapeWitness.EVENT.pack(sec, int((at - sec) * 1e6), 1, code, value))
        os.close(w)
        witness = vd.EscapeWitness()
        witness.fds = [r]
        self.addCleanup(witness.close)
        return witness

    def test_recent_escape_press_counts(self):
        self.assertTrue(self.feed((time.monotonic() - 0.05, 1, 1)).pressed_within(2.0))

    def test_old_escape_press_does_not(self):
        self.assertFalse(self.feed((time.monotonic() - 30, 1, 1)).pressed_within(2.0))

    def test_other_keys_and_releases_do_not(self):
        now = time.monotonic()
        self.assertFalse(self.feed((now, 28, 1), (now, 1, 0)).pressed_within(2.0))

    def test_no_keyboard_means_unknown(self):
        self.assertIsNone(vd.EscapeWitness().pressed_within(2.0))


class FileParts(Fixture):
    """What /file is asked to write a clip of two languages."""

    def setUp(self):
        super().setUp()
        self.d = vd.Daemon()
        self.wav = Path(vd.SHARE) / "two.wav"
        with wave.open(str(self.wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(struct.pack("<h", 900) * SR * 3)
        self.seen = []
        test = self

        class Model:
            def transcribe(self, audio, **options):
                test.seen.append((round(len(audio) / SR, 2), options["language"], options["word_timestamps"]))
                word = types.SimpleNamespace(word=" hello", start=0.1, end=0.5, probability=0.9)
                return [types.SimpleNamespace(text=" hello", avg_logprob=-0.2, no_speech_prob=0.0, start=0.0,
                                              end=1.0, words=[word])], None

            def detect_language(self, audio):
                return "en", 0.7, [("en", 0.7), ("ja", 0.2), ("da", 0.1)]

        self.d.model = Model()
        self.d.lanes = {}
        self.d.model_ready.set()

    def get(self, query):
        path = f"/file/{self.wav}?{query}"
        request = types.SimpleNamespace(path=path, headers={"X-Gvoice-Token": self.d.token})
        answer = self.d.process_request(None, request)
        return answer.status_code, answer.body.decode()

    def test_words_of_a_part(self):
        status, body = self.get("lang=ja&words=1&start=1&end=2.5")
        self.assertEqual(status, 200)
        answer = vd.json.loads(body)
        self.assertEqual(answer["words"], [[" hello", 1.1, 1.5, 0.9]])
        self.assertEqual(self.seen, [(1.5, "ja", True)])

    def test_plain_decode_asks_for_no_words(self):
        status, body = self.get("lang=en")
        self.assertEqual(status, 200)
        self.assertEqual(self.seen, [(3.0, "en", False)])
        self.assertIn("audio_seconds", body)

    def test_languages(self):
        status, body = self.get("detect=en,ja&start=0&end=1")
        self.assertEqual((status, vd.json.loads(body)), (200, {"languages": {"en": 0.7, "ja": 0.2}}))

    def test_a_bad_part_is_refused(self):
        self.assertEqual(self.get("words=1&start=soon")[0], 400)


class CleanupAndCommands(Fixture):
    """What stop_listening does with the text once it is heard."""

    def ready(self, said, command=False):
        d = self.daemon()
        self.recording(d)
        d.commanding = command
        d.stop_recording = lambda: 4.0
        d.last_clip = "/tmp/example.wav"
        d.transcribe = lambda: said
        d.clipboard_snapshot = lambda: None
        d.counted = []
        d.count = lambda *a: d.counted.append(a)
        d.selected_text = lambda: self.selected
        self.selected = ""
        self.asked = []

        def carry_out(instruction, selected="", stop=None):
            self.asked.append((instruction, selected))
            return "WRITTEN"
        old = vd.commands.carry_out
        vd.commands.carry_out = carry_out
        self.addCleanup(setattr, vd.commands, "carry_out", old)
        return d

    async def test_the_clean_text_is_typed_and_the_raw_words_kept(self):
        d = self.ready("Um, hello there, Alex.")
        await d.stop_listening()
        self.assertEqual(self.typed, ["Hello there, Alex."])
        self.assertEqual(d.history[0]["raw"], "Um, hello there, Alex.")
        self.assertEqual(d.history[0]["clip"], "/tmp/example.wav")
        self.assertEqual(d.last_insert["other"], "Um, hello there, Alex.")
        self.assertEqual(len(d.counted), 1)

    async def test_press_enter_is_a_key_and_not_text(self):
        d = self.ready("Ship the example. Press enter.")
        await d.stop_listening()
        self.assertEqual(self.typed, ["Ship the example."])
        self.assertTrue(self.entered)

    async def test_meetings_and_notes_go_to_their_own_program(self):
        for said, want in (("Hey Voice, start a meeting.", ("meetings.py", "start")),
                           ("Hey Voice, take a note: buy film.", ("scratchpad.py", "create", "--", "Buy film."))):
            d = self.ready(said)
            ran = []
            d.run_tool = lambda *a: ran.append(a) or types.SimpleNamespace(returncode=0, stdout="", stderr="")
            await d.stop_listening()
            self.assertEqual((ran, self.typed, self.asked, d.phase), ([want], [], [], "idle"))

    async def test_hey_voice_is_a_command(self):
        d = self.ready("Hey Voice, make this shorter.")
        self.selected = "A long example."
        await d.stop_listening()
        self.assertEqual(self.asked, [("make this shorter.", "A long example.")])
        self.assertEqual(self.typed, ["WRITTEN"])

    async def test_the_command_key_needs_no_opening_words(self):
        d = self.ready("Reply saying Thursday works.", command=True)
        await d.stop_listening()
        self.assertEqual(self.asked, [("Reply saying Thursday works.", "")])

    async def test_a_command_that_fails_types_nothing(self):
        d = self.ready("Hey Voice, make this shorter.")
        vd.commands.carry_out = lambda *a: None
        await d.stop_listening()
        self.assertEqual(self.typed, [])
        self.assertEqual(d.phase, "idle")

    async def test_undo_swaps_and_swaps_back(self):
        d = self.ready("Um, hello there, Alex.")
        await d.stop_listening()
        ran = []
        self.addCleanup(setattr, vd.desktop, "active_window", vd.desktop.active_window)
        self.addCleanup(setattr, vd.subprocess, "run", vd.subprocess.run)
        vd.desktop.active_window = lambda *a: {"address": "0x1", "class": "example"}
        vd.subprocess.run = lambda cmd, **k: ran.append(cmd)
        async def released(): pass
        d.wait_for_release = released
        self.assertTrue(await d.undo())
        self.assertTrue(await d.undo())
        self.assertEqual(self.typed, ["Hello there, Alex.", "Um, hello there, Alex.", "Hello there, Alex."])
        self.assertEqual(len(ran), 2)
        vd.desktop.active_window = lambda *a: {"address": "0x2", "class": "example"}
        self.assertFalse(await d.undo())
        self.assertEqual(len(ran), 2)

    async def test_an_undo_that_does_nothing_says_why(self):
        self.addCleanup(setattr, vd.desktop, "active_window", vd.desktop.active_window)
        self.addCleanup(setattr, vd.field, "focused", vd.field.focused)
        self.addCleanup(setattr, vd.subprocess, "run", vd.subprocess.run)
        ran, told = [], []
        d = self.ready("Um, hello there, Alex.")
        d.notice = told.append
        await d.stop_listening()
        d.last_insert, last = None, d.last_insert
        self.assertFalse(await d.undo())
        d.last_insert = last
        vd.subprocess.run = lambda cmd, **k: ran.append(cmd)
        vd.desktop.active_window = lambda *a: {"address": "0x1", "class": "example"}
        vd.field.focused = lambda *a, **k: vd.field.Field(known=True, text="\n", caret=0)
        self.assertFalse(await d.undo())
        vd.desktop.active_window = lambda *a: {"address": "0x2", "class": "example"}
        self.assertFalse(await d.undo())
        self.assertEqual(told, ["Nothing to undo", "That text is gone",
                                "That is in another window"])
        self.assertEqual((ran, self.typed), ([], ["Hello there, Alex."]))

    async def undo_in(self, *boxes):
        """Dictate, then undo in a box that reads like this before and after its Ctrl+Z."""
        self.addCleanup(setattr, vd.desktop, "active_window", vd.desktop.active_window)
        self.addCleanup(setattr, vd.field, "focused", vd.field.focused)
        self.addCleanup(setattr, vd.subprocess, "run", vd.subprocess.run)
        ran, told = [], []
        d = self.ready("Um, hello there, Alex.")
        d.notice = told.append
        await d.stop_listening()
        async def released(): pass
        d.wait_for_release = released
        vd.subprocess.run = lambda cmd, **k: ran.append(cmd)
        vd.desktop.active_window = lambda *a: {"address": "0x1", "class": "example"}
        left = list(boxes)
        def read(*a, **k):
            text = left.pop(0) if len(left) > 1 else left[0]
            return vd.field.Field(known=True, text=text, caret=len(text))
        vd.field.focused = read
        done = await d.undo()
        return done, told, [c[0] for c in ran], sum(c.count("BackSpace") for c in ran)

    async def test_undo_never_eats_what_was_typed_behind_the_dictation(self):
        self.assertEqual(await self.undo_in("Hello there, Alex.\n\n---"),
                         (False, ["You typed more after it"], [], 0))
        self.assertEqual(self.typed, ["Hello there, Alex."])

    async def test_undo_in_a_box_that_undoes(self):
        self.assertEqual(await self.undo_in("Before. Hello there, Alex. \n", "Before."), (True, [], ["ydotool"], 0))
        self.assertEqual(self.typed[-1], "Um, hello there, Alex.")

    async def test_undo_in_a_box_without_an_undo_never_doubles_the_text(self):
        self.assertEqual(await self.undo_in("Hello there, Alex."), (True, [], ["ydotool", "wtype"], 18))
        self.assertEqual(self.typed[-1], "Um, hello there, Alex.")

    async def test_the_same_notice_is_shown_once(self):
        self.addCleanup(setattr, vd.subprocess, "Popen", vd.subprocess.Popen)
        shown = []
        vd.subprocess.Popen = lambda cmd, **k: shown.append(cmd[-1])
        d = vd.Daemon()
        for text in ("One", "One", "One", "Two"):
            vd.Daemon.notice(d, text)
        self.assertEqual(shown, ["One", "Two"])

    async def test_a_notice_goes_to_the_indicator_when_a_shell_listens(self):
        self.addCleanup(setattr, vd.subprocess, "Popen", vd.subprocess.Popen)
        shown, sent = [], []
        vd.subprocess.Popen = lambda cmd, **k: shown.append(cmd[-1])
        d = vd.Daemon()
        d.loop = asyncio.get_running_loop()
        d.event_clients = [types.SimpleNamespace(write=lambda b: sent.append(vd.json.loads(b)))]
        vd.Daemon.notice(d, "Nothing to undo")
        vd.Daemon.notice(d, "Nothing to undo")
        self.assertEqual([(e["phase"], e["notice"]) for e in sent], [("idle", "Nothing to undo")] * 2)
        self.assertEqual(shown, [])

    async def test_a_list_never_presses_enter_when_typed_key_by_key(self):
        d = vd.Daemon()
        ran = []
        self.addCleanup(setattr, vd.subprocess, "run", vd.subprocess.run)
        vd.subprocess.run = lambda cmd, input=b"", **k: ran.append(input)
        d.keystroke_text("Two things:\n\n1. One.\n2. Two.")
        self.assertEqual(ran, [b"Two things: 1. One. 2. Two."])


class KeysComeUpFirst(Fixture):
    async def test_slow_devices_do_not_hold_up_the_text(self):
        d, left, old = vd.Daemon(), [], vd.os.close
        pipes = [os.open("/dev/null", os.O_RDONLY) for _ in range(20)]
        d.open_inputs = lambda: pipes
        answers = iter([True, True, False])
        d.keys_held = lambda fds: next(answers)

        def slow(fd):
            time.sleep(0.02)
            left.append(fd)
            old(fd)
        vd.os.close = slow
        try:
            began = time.monotonic()
            await d.wait_for_release()
            self.assertLess(time.monotonic() - began, 0.2)
            await asyncio.sleep(0.6)
        finally:
            vd.os.close = old
        self.assertEqual(sorted(left), sorted(pipes))


class SelectionByCopying(Fixture):
    def read(self, primary, copied, window="example", held=("text/plain", b"mine")):
        d = vd.Daemon()
        d.sent, d.restored = [], []
        d.clipboard_snapshot = lambda: held
        d.clipboard_restore = d.restored.append

        def run(cmd, **kw):
            out = b""
            if cmd[0] == "wl-paste":
                out = (primary if "--primary" in cmd else copied).encode()
            elif cmd[0] == "wtype":
                d.sent.append(cmd)
            return types.SimpleNamespace(returncode=0 if out or cmd[0] != "wl-paste" else 1, stdout=out)
        old = vd.subprocess
        vd.subprocess = types.SimpleNamespace(run=run)
        self.addCleanup(setattr, vd, "subprocess", old)
        self.addCleanup(setattr, vd, "fix_wayland_display", vd.fix_wayland_display)
        vd.fix_wayland_display = lambda: None
        try:
            return d.copied_selection({"class": window}), d
        finally:
            vd.subprocess = old

    async def test_a_selection_is_used_only_when_both_ways_agree(self):
        got, d = self.read("the blue door", "the blue door")
        self.assertEqual((got, d.restored), ("the blue door", [("text/plain", b"mine")]))
        got, d = self.read("the blue door", "a whole other line\n")
        self.assertEqual((got, len(d.restored)), ("", 1))
        self.assertEqual(self.read("the blue door", "")[0], "")

    async def test_nothing_is_pressed_without_a_reason(self):
        self.assertEqual(self.read("", "line")[1].sent, [])
        self.assertEqual(self.read("words", "words", window="foot")[1].sent, [])
        self.assertEqual(self.read("words", "words", held=None)[1].sent, [])


class IntoTheBox(Fixture):
    async def asyncSetUp(self):
        self.addCleanup(setattr, vd, "fix_wayland_display", vd.fix_wayland_display)
        self.addCleanup(setattr, vd.desktop, "active_window", vd.desktop.active_window)
        self.addCleanup(setattr, vd.field, "focused", vd.field.focused)
        self.addCleanup(setattr, vd.learn, "watch", vd.learn.watch)
        vd.desktop.active_window = lambda *a: {"class": "example", "address": "0x1"}
        vd.fix_wayland_display = lambda: None

    def box(self, text, secret=False):
        return vd.field.Field(known=True, app="example", item="x", role="entry", editable=True,
                              text=text, caret=len(text), secret=secret)

    async def put(self, before, text, secret=False, just_typed=False, **kw):
        d = vd.Daemon()
        if just_typed:
            d.last_typed_at = time.monotonic()
        d.media = Quiet()
        d.pasted, d.watched = [], []
        d.paste_text = lambda t, w=None: d.pasted.append(t)
        d.press_enter = lambda: d.pasted.append("ENTER")
        vd.field.focused = lambda window=None, budget=0.05: self.box(before, secret)
        vd.learn.watch = lambda *a, **k: d.watched.append(a[0])
        d.type_text(text, **kw)
        await asyncio.sleep(0.05)
        return d

    async def test_text_fits_what_is_already_there(self):
        self.assertEqual((await self.put("I think that", "The example works.")).pasted, [" the example works."])
        self.assertEqual((await self.put("Done.", "The example works.")).pasted, [" The example works."])
        self.assertEqual((await self.put("", "The example works.")).pasted, ["The example works."])

    async def test_a_list_is_offered_as_a_list_too_but_not_to_a_terminal(self):
        d, ran, offered = vd.Daemon(), [], []
        self.addCleanup(setattr, vd.subprocess, "run", vd.subprocess.run)
        self.addCleanup(setattr, vd.richtext, "offer", vd.richtext.offer)
        vd.subprocess.run = lambda cmd, **k: ran.append(cmd)
        vd.richtext.offer = lambda text, rich: offered.append((text, rich))
        d.copy("Just words.")
        d.copy("- Red\n- Blue", rich=False)
        self.assertEqual((ran, offered), ([["wl-copy", "--", "Just words."], ["wl-copy", "--", "- Red\n- Blue"]], []))
        d.copy("- Red\n- Blue")
        self.assertEqual((len(ran), offered[0][0]), (2, "- Red\n- Blue"))

        def refuse(*a):
            raise OSError("no")
        vd.richtext.offer = refuse
        d.copy("- Red\n- Blue")
        self.assertEqual(ran[-1], ["wl-copy", "--", "- Red\n- Blue"])

    async def test_an_emptied_box_starts_without_a_space(self):
        self.assertEqual((await self.put("", "Hello Alex.", just_typed=True)).pasted, ["Hello Alex."])

    async def test_a_command_result_is_not_refitted_or_watched(self):
        d = await self.put("I think that", "The example works.", exact=True)
        self.assertEqual((d.pasted, d.watched), (["The example works."], []))

    async def test_the_box_is_followed_unless_it_is_sent_or_secret(self):
        self.assertEqual(len((await self.put("", "Hello Alex.")).watched), 1)
        self.assertEqual(len((await self.put("", "Hello Alex.", enter=True)).watched), 0)
        self.assertEqual(len((await self.put("", "Hello Alex.", secret=True)).watched), 0)


class SilentMicrophone(Fixture):
    async def test_a_dead_microphone_is_reported_once_and_a_quiet_one_is_not(self):
        import io
        room = struct.pack("<2h", 30, -30) * SR
        for audio, want in ((silence(3), 1), (room, 0)):
            d = self.daemon()
            told = []
            d.notice = told.append
            d.recorder = types.SimpleNamespace(stdout=io.BytesIO(audio))
            await asyncio.to_thread(d._pump_audio, d.recorder)
            self.assertEqual(len(told), want)


if __name__ == "__main__":
    unittest.main(verbosity=1)
