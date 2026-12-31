#!/usr/bin/env python3
"""Learning the user's spelling fixes, checked with invented text. ./check runs this."""
import atexit
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["GVOICE_HOME"] = tempfile.mkdtemp(prefix="test-learn-")
atexit.register(shutil.rmtree, os.environ["GVOICE_HOME"], True)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import learn

failed = total = 0


def expect(name, got, want):
    global failed, total
    total += 1
    if got != want:
        failed += 1
        print(f"FAIL {name}\n  expected: {want!r}\n  got:      {got!r}")


# A fixed word list, so the tests do not depend on what the box has installed.
WORDS = set("""
alex example the cluster is up and running we deployed it to production today merge branch
please main into my notes say said told big large fast quick walk walked run ran begin began
start house home deploy write right thing think meeting at noon sent report was great hugging
face hogging docs look good web socket server works small change here colour car cart claw cat sofa
""".split())
learn._words.update(set=WORDS | {f"w{i}" for i in range(1200)}, source="test")

# ---- corrections -------------------------------------------------------------

cases = [
    ("a misheard name", "Kubernetties is up and running", "Kubernetes is up and running",
     [("Kubernetties", "Kubernetes")]),
    ("a misheard name mid-sentence", "we deployed Kubernetties today", "we deployed Kubernetes today",
     [("Kubernetties", "Kubernetes")]),
    ("a real word that sounds like the name", "we said clawed is great", "we said Claude is great",
     [("clawed", "Claude")]),
    ("a split word joined", "the web socket server works", "the WebSocket server works",
     [("web socket", "WebSocket")]),
    ("an inner capital added", "my notes say github is up", "my notes say GitHub is up",
     [("github", "GitHub")]),
    ("a name capitalised mid-sentence", "please run filmbox today", "please run Filmbox today",
     [("filmbox", "Filmbox")]),
    ("a possessive keeps its ending out", "Kubernetties's docs look good", "Kubernetes's docs look good",
     [("Kubernetties", "Kubernetes")]),
    ("the same text gives nothing", "the cluster is up", "the cluster is up", []),
    ("added text is not a correction", "the cluster is up", "the cluster is up and running today", []),
    ("deleted text is not a correction", "the cluster is up and running today", "the cluster is up", []),
    ("punctuation is not a correction", "the cluster is up and running", "The cluster is up, and running!", []),
    ("a capital at the start is not a correction", "alex deployed it", "Alex deployed it", []),
    ("a tense change is not a correction", "we walk to the meeting", "we walked to the meeting", []),
    ("an irregular tense is not a correction", "we run it today", "we ran it today", []),
    ("a synonym is not a correction", "the change is big", "the change is large", []),
    ("another synonym", "we said it was great", "we told it was great", []),
    ("a reworded sentence gives nothing", "we deployed Kubernetties to production today",
     "production got the new cluster at noon", []),
    ("a rewrite next to a fix gives nothing", "Kubernetties is up and running we deployed it",
     "Kubernetes runs at noon after a small report was sent", []),
    ("grammar words are left alone", "merge it into the main branch", "merge it in to a main branch", []),
    ("a number spelled out is formatting", "the meeting at two", "the meeting at 2", []),
    ("a two-letter fix is too short to judge", "we deployed it to production", "we deployed it on production", []),
]
for name, before, after, want in cases:
    expect(f"corrections: {name}", [tuple(c) for c in learn.corrections(before, after)], want)

c = learn.corrections("we deployed Kubernetties today", "we deployed Kubernetes today")[0]
expect("a correction carries its context", (c.left, c.right), ("deployed", "today"))
c = learn.corrections("Kubernetties is up", "Kubernetes is up")[0]
expect("context at the edge of the text", (c.left, c.right), ("^", "is"))
h, m = c
expect("a correction unpacks as (heard, meant)", (h, m), ("Kubernetties", "Kubernetes"))

# ---- the store ----------------------------------------------------------------

path = learn.store_path()
learn.record(learn.Correction("Kubernetties", "Kubernetes", "^", "is"), "discord")
entries = learn.list_entries()
expect("a misheard form that is no word is active at once",
       [(e["heard"], e["meant"], e["state"], e["left"], e["right"], e["count"], e["app"]) for e in entries],
       [("Kubernetties", "Kubernetes", "active", None, None, 1, "discord")])
expect("the file is private", stat.S_IMODE(path.stat().st_mode), 0o600)
expect("the file keeps only the words", set(json.loads(path.read_text())["entries"][0]),
       {"id", "heard", "meant", "left", "right", "count", "first", "last", "app", "state"})
expect("no temporary files are left", sorted(p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")), [])

expect("apply: any capitalisation", learn.apply("KUBERNETTIES and kubernetties"), "Kubernetes and Kubernetes")
expect("apply: keeps a possessive", learn.apply("Kubernetties's docs"), "Kubernetes's docs")
expect("apply: whole words only", learn.apply("Kubernettiesque and xKubernetties"), "Kubernettiesque and xKubernetties")
expect("terms: the new spelling", learn.terms(), ["Kubernetes"])

learn.record(learn.Correction("Kubernetties", "Kubernetes", "we", "today"), "zen")
expect("the same fix counts up", [e["count"] for e in learn.list_entries()], [2])

# A real word is never applied on its own.
fix = learn.Correction("clawed", "Claude", "said", "is")
learn.record(fix, "discord")
e = [e for e in learn.list_entries() if e["heard"] == "clawed"][0]
expect("a real word is kept with its context and only suggested", (e["state"], e["left"], e["right"]),
       ("suggested", "said", "is"))
expect("a suggestion is not applied", learn.apply("we said clawed is great"), "we said clawed is great")
learn.record(fix, "discord")
e = [e for e in learn.list_entries() if e["heard"] == "clawed"][0]
expect("the second time it goes active", e["state"], "active")
expect("applied in its context", learn.apply("we said clawed is great"), "we said Claude is great")
expect("applied in its context, any case", learn.apply("We SAID Clawed is great"), "We SAID Claude is great")
expect("not applied outside its context", learn.apply("the cat clawed the sofa"), "the cat clawed the sofa")
expect("terms leave out nothing but plain words", learn.terms(), ["Kubernetes", "Claude"])

learn.record(learn.Correction("hogging face", "Hugging Face", "^", "$"), None)
e = [e for e in learn.list_entries() if e["heard"] == "hogging face"][0]
learn.activate(e["id"])
expect("an edge context matches the start and end", learn.apply("Hogging face"), "Hugging Face")
expect("an edge context does not match mid-text", learn.apply("we saw hogging face here"), "we saw hogging face here")

# Correcting it back.
rejected = learn.revert("Claude", "clawed")
expect("putting the word back rejects the entry", [r["heard"] for r in rejected], ["clawed"])
expect("a rejected entry is not applied", learn.apply("we said clawed is great"), "we said clawed is great")
learn.record(fix, "discord")
learn.record(fix, "discord")
e = [e for e in learn.list_entries() if e["heard"] == "clawed"][0]
expect("a rejected entry stays rejected for good", e["state"], "rejected")

# Picked up when the file changes behind our back, like the vocabulary.
data = json.loads(path.read_text())
data["entries"].append({"id": "abcd1234", "heard": "Sonnent", "meant": "Sonnet", "left": None, "right": None,
                        "count": 1, "first": "x", "last": "x", "app": None, "state": "active"})
time.sleep(0.01)
path.write_text(json.dumps(data))
expect("an edit to the file is picked up", learn.apply("Sonnent works"), "Sonnet works")

# Longest first.
learn.add("Kuber", "Cuber")
learn.add("Kuber Nettis", "Kubernetes")
expect("the longest entry wins", learn.apply("Kuber Nettis and Kuber"), "Kubernetes and Cuber")

# The settings app's calls.
e = learn.add("Alex Exampel", "Alex Example")
expect("add makes an active entry", e["state"], "active")
expect("reject", (learn.reject(e["id"]), learn.apply("Alex Exampel")), (True, "Alex Exampel"))
expect("activate", (learn.activate(e["id"]), learn.apply("Alex Exampel")), (True, "Alex Example"))
expect("remove", (learn.remove(e["id"]), learn.remove(e["id"]), learn.apply("Alex Exampel")),
       (True, False, "Alex Exampel"))
try:
    learn.add("same", "same")
    expect("add refuses a no-op", "accepted", "refused")
except ValueError:
    pass

# Two writers at once lose nothing.
threads = [threading.Thread(target=learn.record, args=(learn.Correction(f"Wordx{i}q", f"Wordy{i}q"),))
           for i in range(8)]
for t in threads:
    t.start()
for t in threads:
    t.join()
expect("parallel writes all land", sum(e["heard"].startswith("Wordx") for e in learn.list_entries()), 8)

# Without any word list every word counts as real, so nothing goes active alone.
saved = dict(learn._words)
learn._words.update(set=set(), source=None)
expect("no word list: everything is treated as a real word", learn.is_word("Kubernetties"), True)
learn._words.update(saved)

# ---- watch ------------------------------------------------------------------------

os.environ["GVOICE_HOME"] = tempfile.mkdtemp(prefix="test-learn-watch-")
atexit.register(shutil.rmtree, os.environ["GVOICE_HOME"], True)


class Box:
    known, secret, caret = True, False, None

    def __init__(self, text):
        self.text = text


def run_watch(pasted, versions, stop_after=None, **kw):
    """Feed the reader one version per read, on a fake clock."""
    clock = {"t": 0.0}
    reads = iter(versions)
    stop = threading.Event()
    count = {"n": 0}

    def reader():
        count["n"] += 1
        if stop_after and count["n"] >= stop_after:
            stop.set()
        try:
            v = next(reads)
        except StopIteration:
            v = versions[-1]
        if v is None:
            b = Box(None)
            b.known = False
            return b
        return Box(v)

    def sleep(s):
        clock["t"] += s

    return learn.watch(pasted, "atspi::1.9/x", stop, reader=reader, clock=lambda: clock["t"],
                       sleep=sleep, **kw)


got = run_watch("Kubernetties is up and running",
                ["Hi Alex, ", "Hi Alex, Kubernetties is up and running",
                 "Hi Alex, Kubernetes is up and running", "Hi Alex, Kubernetes is up and running. Thanks", ""])
expect("watch: the fix is learned when the box is sent", [tuple(c) for c in got],
       [("Kubernetties", "Kubernetes")])
expect("watch: it is saved", [e["heard"] for e in learn.list_entries()], ["Kubernetties"])
expect("watch: nothing else of the box is stored", "Alex" in learn.store_path().read_text(), False)

got = run_watch("we deployed Kubernetties today",
                ["we deployed Kubernetties today", "we deployed Kubernetes today",
                 "something else entirely now"])
expect("watch: when the text is lost, the version before counts", [tuple(c) for c in got],
       [("Kubernetties", "Kubernetes")])

got = run_watch("the cluster is up", ["", "", ""], appear=1.0)
expect("watch: a paste that never shows up learns nothing", got, [])

got = run_watch("Kubernetties is up", [None, "Kubernetties is up", None, None, "Kubernetes is up", None, "Kubernetes is up"], save=False)
expect("watch: a few slow answers lose nothing", [(f.heard, f.meant) for f in got], [("Kubernetties", "Kubernetes")])
got = run_watch("the cluster is up", [None])
expect("watch: a box that is gone learns nothing", got, [])

got = run_watch("Kubernetties is up", ["Kubernetties is up", "Kubernetties is up", "Kubernetes is up"],
                stop_after=2)
expect("watch: a new dictation stops it before the later fix", got, [])

got = run_watch("Kubernetties is up", ["Kubernetties is up"] + ["Kubernetties is up"] * 10 + ["Kubernetes is up"],
                seconds=2.0, interval=0.4)
expect("watch: it gives up after its time", got, [])

learn.add("Sonnent", "Sonnet")
got = run_watch("Sonnet works today", ["Sonnet works today", "Sonnent works today", ""])
e = [e for e in learn.list_entries() if e["heard"] == "Sonnent"][0]
expect("watch: correcting a learned word back rejects it", (got, e["state"]), ([], "rejected"))

b = Box("secret")
b.secret = True
expect("watch: never on a password field", learn.watch("x", b), [])

print(f"learn: {total - failed}/{total} passed" if not failed else f"learn: {failed} failed, {total - failed} passed")
sys.exit(1 if failed else 0)
