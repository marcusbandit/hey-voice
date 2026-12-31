#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["faster-whisper>=1.1", "numpy>=1.26"]
# ///
"""Meetings, without a microphone, a speaker, a graphics card or a model.

    test_meetings.py                     everything below, a few seconds
    test_meetings.py live [folder]       a whole meeting for real, through systemd,
                                         PipeWire, Whisper and the language model

live plays into two sinks it makes and removes, so nothing is heard and no
microphone is opened. The folder holds you.s16, others.s16 (16 kHz mono) and
script.json, [{speaker, start, end, text}]. Without one, espeak-ng reads a short
script.
"""
import contextlib
import http.server
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
REAL_HOME = Path(os.environ.get("GVOICE_HOME", Path.home() / ".local/share/gvoice"))
TMP = Path(tempfile.mkdtemp(prefix="gvoice-meetings-"))
os.environ["GVOICE_HOME"] = str(TMP)

failed = total = 0


def check(name, got, want=True):
    global failed, total
    total += 1
    if got != want:
        failed += 1
        print(f"FAIL {name}\n  expected: {want!r}\n  got:      {got!r}")


# ---- servers that stand in for the daemon and the model ----------------------

class Fake(http.server.BaseHTTPRequestHandler):
    phase = "idle"
    loaded = ["small:1"]
    answers = []            # dicts, or a function that makes one
    asked = []
    slow = threading.Event()

    def log_message(self, *_):
        pass

    def _send(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/status":
            good = self.headers.get("X-Gvoice-Token") == "secret"
            self._send({"phase": Fake.phase, "backend": "whisper", "model_ready": True} if good else {})
        elif self.path == "/api/ps":
            self._send({"models": [{"name": n} for n in Fake.loaded]})
        else:
            self._send({"models": [{"name": "small:1"}, {"name": "big:1"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.asked.append(body)
        answer = Fake.answers.pop(0) if Fake.answers else {}
        text = json.dumps(answer)
        self.send_response(200)
        self.end_headers()
        with contextlib.suppress(OSError):
            for i in range(0, len(text), 20):
                self.wfile.write(json.dumps({"message": {"content": text[i:i + 20]}}).encode() + b"\n")
                self.wfile.flush()
                if Fake.slow.is_set():
                    time.sleep(0.1)
            self.wfile.write(json.dumps({"done": True, "done_reason": "stop"}).encode() + b"\n")


def servers():
    s = http.server.ThreadingHTTPServer(("localhost", 0), Fake)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    os.environ["GVOICE_PORT"] = str(s.server_port)
    os.environ["GVOICE_POLISH_URL"] = f"http://localhost:{s.server_port}"
    (TMP / "token").write_text("secret")
    return s


# ---- fixtures ----------------------------------------------------------------

LINES = [
    ("Others", "When should the garden show be?"),
    ("You", "Let's decide it now. The garden show will be on the nineteenth of May."),
    ("Others", "Agreed. I will call the library about the chairs by Wednesday."),
    ("You", "Should we buy a boat?"),
    ("Others", "No, we will not buy a boat, the budget is 2,500."),
    ("You", "Priya will test the form on an old phone."),
]


def meeting(m, mid, title="Garden show", lines=LINES, **meta):
    where = m._home() / mid
    where.mkdir()
    segments = [{"start": i * 10.0, "end": i * 10 + 6.0, "speaker": who, "text": text}
                for i, (who, text) in enumerate(lines)]
    m._save(where / "meeting.json", {"id": mid, "title": title, "title_by": "clock", "started": 0,
                                     "seconds": len(lines) * 10, "state": "done", **meta})
    m._save(where / "transcript.json", {"id": mid, "complete": True, "segments": segments})
    return where


def item(text, quote, **k):
    return {"text": text, "quote": quote, "time": "0:10", **k}


# ---- the tests ---------------------------------------------------------------

def notes(m):
    said = m.Said(m.turns([{"start": i * 10.0, "end": i * 10 + 6.0, "speaker": w, "text": t}
                           for i, (w, t) in enumerate(LINES)]))

    def kept(it, decision=True):
        out = m.check_item(it, said, decision)
        return out and (out["time"], out["text"])
    check("a decision that was said",
          kept(item("The garden show is on the nineteenth of May.", "The garden show will be on the nineteenth of May")),
          ("0:10", "The garden show is on the nineteenth of May."))
    check("19th is nineteenth",
          kept(item("Garden show on 19 May.", "The garden show will be on the nineteenth of May"))[0], "0:10")
    check("the time comes from the transcript, not the model",
          kept(item("Call the library about chairs.", "call the library about the chairs", time="59:59"))[0], "0:20")
    check("a quote mixed from two wordings", m.check_item(item("Garden show on the nineteenth of May", (
        "the garden party will be on the nineteenth of May")), said, True)["quote"],
        "The garden show will be on the nineteenth of May.")
    check("a paraphrase that strays gives way to what was said",
          kept(item("Contact the library regarding furniture loans by Wednesday.",
                    "I will call the library about the chairs by Wednesday"))[1],
          "I will call the library about the chairs by Wednesday.")
    check("words nobody said", kept(item("Buy a new shed.", "we will buy a new shed next week")), None)
    check("a real quote under an invented decision",
          kept(item("Hire a catering company from Aarhus.", "The garden show will be on the nineteenth of May")), None)
    check("a wrong number gives way to what was said",
          kept(item("The garden show is on 21 May.", "The garden show will be on the nineteenth of May"))[1],
          "The garden show will be on the nineteenth of May.")
    check("a lost not gives way to what was said",
          kept(item("We will buy a boat.", "we will not buy a boat"))[1], "No, we will not buy a boat, the budget is 2,500.")
    check("a currency nobody named", kept(item("Buy no boat, the budget is 2,500 dollars.",
                                                "we will not buy a boat, the budget is 2,500"))[1],
          "No, we will not buy a boat, the budget is 2,500.")
    check("a day nobody named", kept(item("The garden show is on Friday.",
                                          "The garden show will be on the nineteenth of May"))[1],
          "The garden show will be on the nineteenth of May.")
    check("a question decides nothing", kept(item("Buy a boat.", "Should we buy a boat?")), None)
    check("a quote of small words points nowhere", kept(item("Garden show.", "it is on the")), None)
    check("an empty quote", kept(item("Garden show.", "")), None)

    def who(name, quote, text="Test the form on an old phone."):
        out = m.check_item(item(text, quote, who=name), said, False)
        return out and out["who"]
    check("who said I will", who("You", "I will call the library about the chairs", "Call the library."), "Others")
    check("a name that was said", who("Priya", "Priya will test the form on an old phone"), "Priya")
    check("a name nobody said", who("Oliver", "Priya will test the form on an old phone"), None)

    whole = " ".join(t for _, t in LINES)
    check("a summary keeps only what was said",
          m._backed("They plan the garden show. It costs 900 in total. They met Gunther at the garden show.", whole),
          "They plan the garden show.")
    check("who is not said twice", m.check_item(item(
        "Others will call the library.", "I will call the library about the chairs", who="Others"), said, False)["text"],
        "Call the library.")
    check("a title may use other words", m.supported("Garden show plans", whole, 0.5))
    check("same thing twice", [x["text"] for x in m._distinct([
        {"text": "Garden show on the twelfth of May", "seconds": 5}, {"text": "Call the library", "seconds": 7},
        {"text": "Garden show on the nineteenth of May", "seconds": 9}])],
        ["Garden show on the nineteenth of May", "Call the library"])

    # Through the model, which here says what it is told to.
    mid = "20260102-030405"
    where = meeting(m, mid)
    Fake.answers = [{"title": "Garden show plans", "summary": "The garden show is planned. A rocket is built.",
                     "decisions": [item("The garden show is on the nineteenth of May.",
                                        "The garden show will be on the nineteenth of May"),
                                   item("Buy a rocket.", "let us buy a rocket")],
                     "next_steps": [item("Call the library.", "I will call the library about the chairs",
                                         who="Others")]}]
    out = m.summarise(mid)
    check("notes", (out["summary"], [d["time"] for d in out["decisions"]],
                    [(s["who"], s["time"]) for s in out["next_steps"]], out["dropped"]),
          ("The garden show is planned.", ["0:10"], [("Others", "0:20")], 1))
    check("the model gives a title", m._public(mid)["title"], "Garden show plans")
    check("the loaded model is used, at dictation's size",
          (Fake.asked[-1]["model"], Fake.asked[-1]["options"]["num_ctx"]), ("small:1", 4096))
    m.rename(mid, "My show")
    Fake.answers = [{"title": "Garden show plans", "summary": "", "decisions": [], "next_steps": []}]
    m.summarise(mid)
    check("the user's title stays", m._public(mid)["title"], "My show")
    check("private notes", oct((where / "notes.json").stat().st_mode & 0o777), "0o600")

    # Long meetings go in parts, and every part fits.
    long = [(w, f"{t} That was point {i} of the long list we have here today.") for i in range(40) for w, t in LINES]
    meeting(m, "20260102-030406", lines=long)
    Fake.asked.clear()
    Fake.answers = [{"title": "Garden show", "summary": "The garden show is planned.", "decisions": [
        item("The garden show is on the nineteenth of May.", "The garden show will be on the nineteenth of May")],
        "next_steps": []}] * 30
    out = m.summarise("20260102-030406")
    check("long meetings go in parts", len(Fake.asked) > 3)
    check("every part fits", max(m._weight(b["messages"][1]["content"]) + m._weight(b["messages"][0]["content"])
                                 + b["options"]["num_predict"] for b in Fake.asked) < 4096)
    check("one decision, once", len(out["decisions"]), 1)

    # A dictation in the middle of an answer.
    Fake.asked.clear()
    Fake.answers = [{"title": "x" * 600}, {"title": "after"}]
    Fake.slow.set()
    got = []
    with m.Mind() as mind:
        t = threading.Thread(target=lambda: got.append(mind.ask("r", "t", {})))
        t.start()
        time.sleep(0.5)
        Fake.phase = "listening"
        time.sleep(1)
        Fake.slow.clear()
        check("nothing is asked while somebody dictates", (len(Fake.asked), got), (1, []))
        Fake.phase = "idle"
        t.join(10)
    check("asked again afterwards", (len(Fake.asked), got), (2, [{"title": "after"}]))

    # No model at all.
    real, m.polish.URL = m.polish.URL, "http://localhost:9"
    try:
        m.summarise(mid)
        check("no model is said", False)
    except m.NoModel as e:
        check("no model is said", "not running" in str(e))
    m.polish.URL = real


def asking(m):
    meeting(m, "20260103-030405", "Website", [
        ("Others", "The photos on the website are too large."), ("You", "I will shrink the photos on Sunday."),
        ("Others", "We keep the green front page.")])
    check("search", [(x["id"], x["time"]) for x in m.search("photo sunday")], [("20260103-030405", "0:10")])
    check("search needs every word", m.search("photo boat"), [])
    first = [{"id": "20260103-030405", "title": "Website", **t} for t in m.turns(
        m._load(m.HOME / "20260103-030405/transcript.json")["segments"])]
    check("the turns that fit the question", 1 in m._relevant("Who shrinks the photos?", "", first, 500))

    def reply(*claims):
        Fake.answers = [{"words": ["pictures"]}, {"claims": list(claims)}]
        # The corpus is too large to go in whole, so the model is asked twice.
        n = 0
        for b in m._meetings():
            n += len(b[2])
        return m.ask("Who will shrink the photos?")
    seen = Fake.asked
    seen.clear()
    reply()
    listing = seen[-1]["messages"][1]["content"]
    line = int(re.search(r"^(\d+) .*shrink the photos on Sunday", listing, re.M)[1])
    out = reply({"line": line, "quote": "I will shrink the photos on Sunday", "text": "You will, on Sunday, the photos."})
    check("a claim with its place", [(c["title"], c["time"], c["speaker"]) for c in out["claims"]],
          [("Website", "0:10", "You")])
    check("a claim nobody made", reply({"line": line, "quote": "Gunther will shrink them", "text": "Gunther."})["found"],
          False)
    check("a claim from somewhere that is not there",
          reply({"line": 999, "quote": "I will shrink the photos", "text": "You."})["found"], False)
    check("a wrong answer gives way to what was said", reply(
        {"line": line, "quote": "I will shrink the photos on Sunday", "text": "It was 14 monkeys."})["claims"][0]["text"],
        "I will shrink the photos on Sunday.")


def words(text, at, step=0.3):
    return [(at + i * step, at + i * step + 0.2, " " + w) for i, w in enumerate(text.split())]


def echo_text(m):
    far = [words("the garden show moves to the nineteenth of May", 10)]

    def left(line):
        return [" ".join(w.strip() for *_, w in x) for x in m.drop_echo([line], far)]
    check("the same words at the same time", left(words("the garden show moves to the nineteenth of May", 10.2)), [])
    check("somebody repeating them", left(words("the nineteenth of May", 14)), ["the nineteenth of May"])
    check("talking over it", left(words("the garden show moves to", 10.2) + words("wait what about chairs", 11.8)),
          ["wait what about chairs"])
    check("the end of their turn at the end of mine",
          left(words("then we are agreed", 9.2) + words("the", 10.1)), ["then we are agreed"])
    check("yes at another time", left(words("yes", 11)), ["yes"])


def files(m):
    for bad in ("../x", "", "20260102-030405/..", "x"):
        with contextlib.suppress(m.MeetingError):
            m.folder(bad)
            check(f"id {bad!r} refused", False)
    where = meeting(m, "20260104-030405")
    check("private folder", oct(m.HOME.stat().st_mode & 0o777), "0o700")

    def run(*args):
        return subprocess.run([sys.executable, str(HERE / "meetings.py"), *args], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
    check("delete asks", (run("delete", "20260104-030405").returncode, where.exists()), (1, True))
    check("delete", (run("delete", "20260104-030405", "--yes", "--json").returncode, where.exists()), (0, False))
    check("status", {k: json.loads(run("status", "--json").stdout)[k] for k in ("recording", "id", "title", "seconds")},
          {"recording": False, "id": None, "title": None, "seconds": 0})
    shown = json.loads(run("show", "20260103-030405", "--json").stdout)
    check("show", (shown["title"], len(shown["segments"]), shown["notes"]), ("Website", 3, None))
    bad = run("show", "20200101-000000", "--json")
    check("an unknown meeting", (bad.returncode, json.loads(bad.stdout)),
          (1, {"error": "no meeting 20200101-000000"}))


FAKE_PW = """#!{python}
import os, sys, time
# 100 Hz of samples that are all 1000, as a pipe from PipeWire would bring them.
t0, sent = time.monotonic(), 0
while True:
    due = int((time.monotonic() - t0) * 16000)
    os.write(1, b"\\xe8\\x03" * (due - sent)); sent = due
    time.sleep(0.01)
"""


def recorder(m):
    """_record as systemd runs it, with a pw-record that needs no PipeWire."""
    bin_ = TMP / "bin"
    bin_.mkdir()
    (bin_ / "pw-record").write_text(FAKE_PW.format(python=sys.executable))
    (bin_ / "pw-record").chmod(0o700)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    mid = "20260105-030405"
    where = m._home() / mid
    where.mkdir()
    m._save(where / "meeting.json", {"id": mid, "title": "x", "title_by": "owner", "started": 0, "seconds": 0,
                                     "state": "recording", "mic": None, "others": None})

    def spawn():
        return subprocess.Popen([sys.executable, str(HERE / "meetings.py"), "_record", mid], env=env,
                                stderr=subprocess.DEVNULL)

    def size(name="mic"):
        try:
            return (where / f"{name}.s16").stat().st_size / 2 / 16000
        except FileNotFoundError:
            return 0

    def heard(seconds):
        """Wait for both files to be this long: a busy computer starts Python slowly."""
        until = time.monotonic() + 15
        while min(size(), size("others")) < seconds and time.monotonic() < until and p.poll() is None:
            time.sleep(0.02)
        check("the recorder records", min(size(), size("others")) >= seconds)
    p = spawn()
    heard(1)
    s = m.status()
    check("status while recording", (s["recording"], s["id"], s["title"]), (True, mid, "x"))
    p.kill()
    p.wait()
    before = size()
    check("a killed recorder leaves what it heard", before > 0.8)
    check("and is not recording any more", m.status()["recording"], False)
    time.sleep(1.2)
    p = spawn()
    heard(before + 1.2)
    time.sleep(1)
    told = time.monotonic()
    p.send_signal(signal.SIGTERM)
    check("stops when told", p.wait(8), 0)
    ended = time.monotonic()
    meta = m._load(where / "meeting.json")
    check("one length for both tracks", abs(size() - size("others")) < 0.1)
    check("the files keep the clock", told - 0.5 < meta["clock"] + size() < ended + 0.5)
    raw = (where / "mic.s16").read_bytes()
    gap = raw[int((before + 0.3) * 16000) * 2:int((before + 1) * 16000) * 2]
    check("the time it was dead is silence", set(gap), {0})
    check("sound goes on after it", b"\xe8\x03" * 1600 in raw[int((before + 1) * 16000) * 2:])
    check("closed", (meta["state"], abs(meta["seconds"] - size()) < 0.1), ("recorded", True))

    # What recover() makes of a meeting whose recorder never came back.
    m._state(mid, "failed", error="it broke")
    m._state(mid, "transcribing")
    check("a new try forgets what went wrong", "error" in m._public(mid), False)
    m._state(mid, "recording")
    os.utime(where / "meeting.json", (1, 1))
    launched, real = [], (m._launch_work, m._active)
    m._launch_work, m._active = launched.append, lambda unit: False
    check("recovered", (m.recover(), launched), ([mid], [mid]))
    check("marked", (m._public(mid)["state"], m._public(mid)["interrupted"]), ("recorded", True))
    m._launch_work, m._active = real
    m._state(mid, "done")


def manners(m):
    Fake.phase = "typing"
    check("busy", m.busy())
    Fake.phase = "idle"
    check("idle", m.busy(), False)
    token = (TMP / "token").read_text()
    (TMP / "token").unlink()
    check("no daemon, no dictation", m.busy(), False)
    (TMP / "token").write_text(token)

    # The other half of Whisper on the processor: frozen while somebody dictates.
    mid = "20260106-030405"
    where = meeting(m, mid)
    uv = TMP / "bin" / "uv"
    uv.write_text(f"""#!{sys.executable}
import json, os, time
json.dump({{"pid": os.getpid(), "device": "cpu"}}, open({str(where / 'work.json')!r}, "w"))
for i in range(30):
    open({str(where / 'ticks')!r}, "a").write("x"); time.sleep(0.1)
""")
    uv.chmod(0o700)
    ticks = lambda: len((where / "ticks").read_text())
    path, os.environ["PATH"] = os.environ["PATH"], f"{TMP / 'bin'}:{os.environ['PATH']}"
    t = threading.Thread(target=m._supervise, args=(mid,))
    t.start()
    time.sleep(1)
    Fake.phase = "listening"
    time.sleep(0.8)
    a = ticks()
    time.sleep(0.8)
    check("frozen while somebody dictates", ticks() - a, 0)
    Fake.phase = "idle"
    t.join(15)
    check("and finished afterwards", ticks(), 30)
    os.environ["PATH"] = path

    # The model leaves the card for a dictation and comes back, or goes to the
    # processor when the card has filled up in the meantime.
    class Whisper:
        def __init__(self):
            self.model, self.did = self, []

        def unload_model(self, to_cpu):
            self.did.append("off")

        def load_model(self):
            self.did.append("on")
    room = [4000]
    real, m.free_vram = m.free_vram, lambda: room[0]
    ears, loads = m.Ears(lambda **k: None), []

    def load(device):
        loads.append(device)
        ears.model, ears.device, ears.parked = Whisper(), device, False
    ears._load = load
    os.environ["GVOICE_DEVICE"] = "cuda"
    ears.settle()
    room[0] = 2500
    ears.settle()
    check("its own share is not held against it", loads, ["cuda"])
    Fake.phase = "listening"
    threading.Timer(0.5, setattr, (Fake, "phase", "idle")).start()
    room[0] = 4000
    t0 = time.monotonic()
    ears.settle()
    check("off the card and back", (ears.model.did, time.monotonic() - t0 > 0.7), (["off", "on"], True))
    room[0] = 1000
    ears.settle()
    check("a full card means the processor", loads, ["cuda", "cpu"])
    m.free_vram = real


def sound(m):
    """The parts that need numpy."""
    import numpy as np
    rng = np.random.default_rng(1)
    n = 40 * 16000

    def voice(seed):
        r = np.random.default_rng(seed)
        x = np.fft.irfft(np.fft.rfft(r.normal(0, 1, n)) / (1 + np.arange(n // 2 + 1) / n * 16000 / 800))
        talk = np.repeat(r.random(n // 16000) > 0.4, 16000) * np.repeat(r.uniform(0.2, 1, n // 1600), 1600)
        return (x / x.std() * talk * 0.1).astype(np.float32), talk > 0
    near, talking = voice(1)
    far, _ = voice(2)

    def db(x):
        return 10 * math.log10(float((x ** 2).mean()) + 1e-12)
    room = np.zeros(4000)
    room[0] = 1
    room[1:] = rng.normal(0, 0.25, 3999) * np.exp(-np.arange(1, 4000) / 900)
    size = 1 << 21
    echo = np.fft.irfft(np.fft.rfft(np.tanh(far * 1.5), size) * np.fft.rfft(room, size), size)[:n] * 0.4
    for delay in (-300, 1900):
        heard = np.roll(echo, delay)
        out = m.cancel_echo((near + heard).astype(np.float32), far)
        check(f"echo {delay} samples late is 20 dB down", db(out[~talking]) < db(heard[~talking]) - 20)
        check(f"the voice over it is still there at {delay}", db((out - near)[talking]) < db(near[talking]) - 8)
    jump = np.where(np.arange(n) < n // 2, np.roll(echo, 1900), np.roll(echo, 5200))
    out = m.cancel_echo((near + jump).astype(np.float32), far)
    check("a delay that jumps is followed", db(out[~talking]) < db(jump[~talking]) - 15)
    check("no echo, no change", db(m.cancel_echo(near, far) - near) < db(near) - 15)
    check("no speakers, untouched", m.cancel_echo(near, far * 0) is near)
    check("there and back", float(np.abs(m._istft(m._stft(near), n) - near).max()) < 1e-3)

    x = np.arange(100 * 16000, dtype=np.float32)
    spans = [(16000, 32000), (160000, 176000), (177600, 193600)]
    piece, place = m.packed(x, spans)
    check("long pauses are cut short", piece.size, 48000 + 8000 + 1600)
    check("words land where they were said", [tuple(round(x, 2) for x in place(*w)) for w in (
        (0.2, 0.5), (0.8, 1.1), (1.0, 1.9), (2.7, 2.9))], [(1.2, 1.5), (1.8, 2.0), (10.0, 10.4), (11.2, 11.4)])
    check("pieces fit in Whisper's window", all(sum(b - a for a, b in p) <= 26 * 16000 for p in m.pieces(
        [(i * 48000, i * 48000 + 40000) for i in range(50)])))
    loud = np.ones(700 * 16000, np.float32)
    loud[310 * 16000:311 * 16000] = 0
    check("blocks end where it is quiet", 310 <= m._cut(lambda a, b: loud[a:b], 0, loud.size) / 16000 <= 311)


# ---- a meeting for real --------------------------------------------------------

SPOKEN = [("Others", "Good morning. When do we open the new library in Example Town?"),
          ("You", "I think the first of June is a good day for it."),
          ("Others", "Agreed. We will open the library on the first of June."),
          ("You", "Good. I will write the invitations before Friday."),
          ("Others", "And I will ask the baker about a large cake."),
          ("You", "Do not order the cake before we know how many people come."),
          ("Others", "That is fair. Then we are done for today.")]


def speak(where):
    """SPOKEN by espeak-ng, a voice for each side."""
    at, script, tracks = 1.0, [], {"You": bytearray(), "Others": bytearray()}
    for who, text in SPOKEN:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", "-", "-f", "s16le", "-ar", "16000", "-ac", "1", "-"],
                             input=subprocess.run(["espeak-ng", "-v", "en-us" if who == "You" else "en-gb+f3", "-s",
                                                   "150", "--stdout", text], capture_output=True, check=True).stdout,
                             capture_output=True, check=True).stdout
        tracks[who] += bytes(int(at * 16000) * 2 - len(tracks[who])) + raw
        script.append({"speaker": who, "start": at, "end": at + len(raw) / 32000, "text": text})
        at += len(raw) / 32000 + 0.6
    for who, name in (("You", "you"), ("Others", "others")):
        (where / f"{name}.s16").write_bytes(bytes(tracks[who]) + bytes(int((at + 1) * 16000) * 2 - len(tracks[who])))
    (where / "script.json").write_text(json.dumps(script))


def word_errors(said, heard):
    row = list(range(len(heard) + 1))
    for i, a in enumerate(said, 1):
        old, row[0] = row[0], i
        for j, b in enumerate(heard, 1):
            old, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, old + (a != b))
    return row[-1]


def same_spelling(m, text):
    """Words with "two thousand five hundred", "sign ups" and "colour" written one way."""
    text = re.sub(r"\bcolour", "color", text.lower())
    text = re.sub(r"\bsign[- ]up", "signup", text).replace("all right", "alright")
    out, number = [], None
    for w in m._plain(text):
        n = next(iter(m._numbers([w])), None)
        if w in ("hundred", "thousand") and number is not None:
            number *= 100 if w == "hundred" else 1000
        elif n is not None:
            number = n if number is None else number + n
        else:
            out += [str(number)] * (number is not None) + [w]
            number = None
    return out + [str(number)] * (number is not None)


def live(where=None):
    os.environ.pop("GVOICE_POLISH_URL", None)
    # The real daemon is still asked whether somebody is dictating.
    (TMP / "token").unlink(missing_ok=True)
    (TMP / "token").symlink_to(REAL_HOME / "token")
    import meetings as m
    if where is None:
        where = TMP / "speech"
        where.mkdir()
        speak(where)
    where = Path(where)
    script = json.loads((where / "script.json").read_text())
    sinks, loop = [], None
    try:
        for name in ("gvoice_test_mic", "gvoice_test_out"):
            sinks.append(subprocess.run(["pactl", "load-module", "module-null-sink", f"sink_name={name}"],
                                        capture_output=True, text=True, check=True).stdout.strip())
        # What the speakers play reaches the microphone, a little later.
        loop = subprocess.Popen(["pw-loopback", "-C", "gvoice_test_out", "-P", "gvoice_test_mic", "--delay", "0.12",
                                 "-i", "{ stream.capture.sink = true }", "-n", "gvoice-test-echo"])
        t0 = time.monotonic()
        mid = m.start("", "gvoice_test_mic.monitor", "gvoice_test_out")["id"]
        print(f"recording {mid} after {time.monotonic() - t0:.2f}s")
        players = [subprocess.Popen(["pw-play", "--raw", "--rate", "16000", "--channels", "1", "--format", "s16",
                                     "--target", sink, str(where / f"{name}.s16")])
                   for name, sink in (("you", "gvoice_test_mic"), ("others", "gvoice_test_out"))]
        time.sleep(2)
        print("status:", {k: v for k, v in m.status().items() if k != "working"})
        for p in players:
            p.wait()
        t0 = time.monotonic()
        m.stop(wait=True)
        print(f"written down and summed up in {time.monotonic() - t0:.1f}s")
        report(m, mid, script)
    finally:
        if loop:
            loop.terminate()
        for s in sinks:
            subprocess.run(["pactl", "unload-module", s])
        for path in (TMP / "meetings").glob("*/meeting.json"):
            for work in (False, True):
                subprocess.run(["systemctl", "--user", "stop", m._unit(path.parent.name, work)], capture_output=True)


def report(m, mid, script):
    out = m.show(mid)
    for who in ("You", "Others"):
        said = " ".join(x["text"] for x in script if x["speaker"] == who)
        heard = " ".join(s["text"] for s in out["segments"] if s["speaker"] == who)
        for how, spell in (("as written", m._plain), ("numbers and spelling aside", lambda t: same_spelling(m, t))):
            a, b = spell(said), spell(heard)
            wrong = word_errors(a, b)
            print(f"{who}, {how}: {wrong} of {len(a)} words wrong, {100 * wrong / len(a):.1f}%")
    m._show_text("show", out)
    print({k: v for k, v in out.items() if k not in ("segments", "notes")})


def main():
    if sys.argv[1:2] == ["live"]:
        return live(*sys.argv[2:3])
    if sys.argv[1:2] == ["sound"]:
        import meetings as m
        sound(m)
        print(f"meetings, sound: {total - failed}/{total} passed")
        return
    helper = subprocess.Popen(["uv", "run", "--quiet", "--script", str(HERE / "test_meetings.py"), "sound"],
                              env={**os.environ, "OPENBLAS_NUM_THREADS": "1"}) if shutil.which("uv") else None
    server = servers()
    import meetings as m
    m.QUIET_SECONDS = 0.5
    for part in (notes, asking, echo_text, files, recorder, manners):
        part(m)
    server.shutdown()
    print(f"meetings: {total - failed}/{total} passed")
    if helper is None:
        print("meetings, sound: FAILED to run, uv is not installed")
    check("sound", helper is not None and helper.wait() == 0)


if __name__ == "__main__":
    try:
        main()
    finally:
        if "keep" not in sys.argv:
            shutil.rmtree(TMP, ignore_errors=True)
        else:
            print(TMP)
    sys.exit(1 if failed else 0)
