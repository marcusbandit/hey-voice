#!/usr/bin/env python3
"""A stand-in for the `voice` client with invented data, for working on the app.

  fake-voice.py meeting ... | pad ...    as the real one
  fake-voice.py seed [empty|full|long]   fill $GVOICE_HOME
  fake-voice.py edit                     add a line to the newest note, from outside

Notes, and everything about a meeting that only reads or writes files, go through
the real meetings.py and scratchpad.py. Recording, writing down and asking are
acted out here: no microphone, no service, no model.
"""

import contextlib
import io
import json
import math
import os
import struct
import sys
import time
from pathlib import Path

HOME = Path(os.environ["GVOICE_HOME"]).resolve()
if HOME == (Path.home() / ".local/share/gvoice").resolve():
    sys.exit("this is only for a temporary GVOICE_HOME")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine"))
import meetings  # noqa: E402
import scratchpad  # noqa: E402

LIVE = HOME / "live.json"
WAITS, WRITES, SUMS = 1.5, 6, 3        # seconds each stage takes in here

TALK = [
    ("You", "Shall we start with the lighthouse trip? The ferry is the thing that worries me."),
    ("Others", "The ferry goes at nine and again at eleven. Nine is better if we want the whole day out there."),
    ("You", "Then we take the ferry at nine. I will book the tickets tonight."),
    ("Others", "Good. How many are we now, is it still six?"),
    ("You", "Seven, Robin Sample is coming too."),
    ("Others", "Then we need the big picnic blanket. I can bring it, it is in the shed behind the ladder somewhere."),
    ("You", "And the binoculars? Last time we had one pair for everybody and nobody saw a single seal."),
    ("Others", "I have two pairs. I will ask Alex Example for a third one."),
    ("You", "What do we do if it rains?"),
    ("Others", "If it rains we move it to Sunday. The forecast is not worth looking at before Thursday anyway."),
    ("You", "Fine, Sunday is the backup. Let's not cancel the table at the harbour before we know."),
    ("Others", "I will call them on Thursday and tell them which day it is."),
]
NOTES = {
    "summary": "The trip to the lighthouse takes the ferry at nine, with seven people. If it rains it moves to Sunday, "
               "and the table at the harbour stays booked until the forecast is clear on Thursday.",
    "decisions": [(2, "They take the ferry at nine.", "we take the ferry at nine", None),
                  (9, "The trip moves to Sunday if it rains.", "If it rains we move it to Sunday", None)],
    "next_steps": [(2, "Book the ferry tickets tonight.", "I will book the tickets tonight", "You"),
                   (7, "Ask Alex Example for a third pair of binoculars.", "I will ask Alex Example for a third one", "Others"),
                   (11, "Call the harbour restaurant on Thursday and say which day it is.", "I will call them on Thursday", "Others")],
}


def at(i):
    return 4 + i * 31.0


def write(mid, title, started, seconds, state="done", notes=True, segments=True, **more):
    where = meetings._home() / mid
    where.mkdir(exist_ok=True)
    meetings._save(where / "meeting.json", {"id": mid, "title": title, "title_by": "model", "started": started,
                                            "seconds": seconds, "state": state, "mic": None, "others": None, **more})
    if segments:
        repeat = max(1, math.ceil(seconds / (len(TALK) * 31))) if segments == "long" else 1
        said = [{"start": at(i), "end": at(i) + 9, "speaker": who, "text": text} for i, (who, text) in enumerate(TALK * repeat)]
        meetings._save(where / "transcript.json", {"id": mid, "seconds": seconds, "complete": True, "upto": seconds,
                                                   "languages": ["en"], "segments": said})
    if notes:
        item = lambda i, text, quote, who: {"text": text, "time": meetings.stamp(at(i)), "seconds": at(i),  # noqa: E731
                                            "speaker": TALK[i][0], "quote": quote, "who": who}
        meetings._save(where / "notes.json", {"id": mid, "dropped": 0, "model": "example", "made": time.time(),
                                              "summary": NOTES["summary"],
                                              **{k: [item(*x) for x in NOTES[k]] for k in ("decisions", "next_steps")}})
    for name, hz in (("mic", 220), ("others", 330)):
        with open(where / f"{name}.s16", "wb") as f:
            one = b"".join(struct.pack("<h", int(1500 * math.sin(i * hz * math.tau / 16000))) for i in range(16000))
            for _ in range(int(min(seconds, 60))):
                f.write(one)


def seed(kind):
    if kind == "empty":
        return
    now = time.time()
    name = lambda t: time.strftime("%Y%m%d-%H%M%S", time.localtime(t))  # noqa: E731
    noon = now - 86400
    for t, title, seconds, more in (
            (now - 700, "Lighthouse trip", 392, {}),
            (noon, "Bread course and the oven that will not get hot", 2710, {}),
            (noon - 9000, "Garden shed roof", 1265, {"notes": False, "notes_error": "the local language model is not running"}),
            (noon - 4 * 86400, "Kite drawings with Robin Sample", 4150, {"interrupted": True}),
            (noon - 5 * 86400, time.strftime("Meeting %-d %b %H:%M", time.localtime(noon - 5 * 86400)), 640, {"state": "failed", "notes": False, "segments": False,
                                                              "error": "writing it down failed (1), see journalctl --user"})):
        write(name(t), title, t, seconds, **more)
    if kind == "long":
        write(name(noon - 100), "A whole day of planning", noon - 100, 4 * 3600, segments="long")
    for text, age in (
            ("Things to pack\n\n- binoculars\n- the big blanket\n- charger for the camera\n- raincoats, all seven", 90000 * 3),
            ("Letter to the harbour restaurant\n\nHello, we booked a table for seven on Saturday. If the weather turns we would "
             "like to come on Sunday instead. I will call on Thursday to tell you which day it is.", 90000),
            ("Buy film", 4000),
            ("Ideas for the kite\n\nA long tail in three colours, and a frame that comes apart so it fits in the bag. Robin Sample "
             "has the thin rods.\n\nAsk about the glue. The last one let go when it got wet, and we ended up with two kites, "
             "neither of which could fly.", 600)):
        note = scratchpad.create(text)
        os.utime(note["path"], (now - age, now - age))
    scratchpad.reindex()


def advance():
    """Move the acted out meeting on to where the clock says it is."""
    live = meetings._load(LIVE)
    if not live or not live.get("stopped"):
        return live
    mid, gone = live["id"], time.time() - live["stopped"]
    where = meetings.HOME / mid
    if not where.exists():
        LIVE.unlink()
        return None
    if gone < WAITS:
        return live
    if gone < WAITS + WRITES:
        meetings._save(where / "work.json", {"pid": 0, "device": "cuda", "total": 392, "done": round(392 * (gone - WAITS) / WRITES)})
        meetings._state(mid, "transcribing")
        return live
    (where / "work.json").unlink(missing_ok=True)
    meta = meetings._load(where / "meeting.json")
    title = meta["title"] if meta["title_by"] == "owner" else "Lighthouse trip, second try"
    done = gone >= WAITS + WRITES + SUMS
    write(mid, title if done else meta["title"], meta["started"], 392, state="done" if done else "summarising", notes=done)
    if done:
        LIVE.unlink()
    return live


def status():
    live = advance()
    recording = bool(live) and not live.get("stopped")
    with contextlib.redirect_stdout(io.StringIO()):
        out = meetings.status()
    if recording:
        out.update(recording=True, id=live["id"], title=meetings._load(meetings.HOME / live["id"] / "meeting.json")["title"],
                   seconds=round(time.time() - live["began"]))
    return out


def meeting(cmd, words):
    if cmd == "status":
        return status()
    if cmd == "start":
        if (meetings._load(LIVE) or {"stopped": 1}).get("stopped") is None:
            raise meetings.MeetingError("already recording")
        if os.environ.get("FAKE_START") == "fail":
            raise meetings.MeetingError("no sound came from the microphone")
        time.sleep(0.6)
        now = time.time()
        mid = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        write(mid, time.strftime("Meeting %-d %b %H:%M", time.localtime(now)), now, 0, "recording", False, False, )
        meta = meetings.HOME / mid / "meeting.json"
        meetings._save(meta, {**meetings._load(meta), "title_by": "clock"})
        meetings._save(LIVE, {"id": mid, "began": now - float(os.environ.get("FAKE_AGE", 0))})
        return status()
    if cmd == "stop":
        live = meetings._load(LIVE)
        if not live or live.get("stopped"):
            raise meetings.MeetingError("nothing is being recorded")
        time.sleep(0.4)
        meetings._save(LIVE, {**live, "stopped": time.time()})
        meetings._state(live["id"], "recorded", seconds=392)
        return meetings._public(live["id"])
    if cmd == "ask":
        time.sleep(1.5)
        if os.environ.get("FAKE_ASK") == "fail":
            raise meetings.NoModel("the local language model is not running")
        hits = [h for h in meetings.search("ferry") if "book" in h["text"] or "nine is" in h["text"].lower()][:2]
        if "ferry" not in " ".join(words).lower():
            hits = []
        return {"question": " ".join(words), "found": bool(hits), "claims": [
            {k: h[k] for k in ("id", "title", "time", "seconds", "speaker")}
            | {"text": t, "quote": q} for h, (t, q) in zip(hits, (
                ("It goes at nine and at eleven.", "The ferry goes at nine and again at eleven"),
                ("You take the one at nine.", "we take the ferry at nine")))]}
    if cmd == "summarise":
        time.sleep(1)
        state = meetings._public(words[0])["state"]
        if state == "failed":
            meetings._save(LIVE, {"id": words[0], "began": 0, "stopped": time.time()})
            meetings._state(words[0], "recorded")
            raise meetings.MeetingError("it is being written down now, the notes follow by themselves")
        meta = meetings._load(meetings.HOME / words[0] / "meeting.json")
        write(words[0], meta["title"], meta["started"], meta["seconds"])
        return meetings._load(meetings.HOME / words[0] / "notes.json")
    return None


def main(argv):
    if log := os.environ.get("FAKE_LOG"):
        if argv[1:2] not in (["status"], ["list"]):
            with open(log, "a") as f:
                print("voice", *argv, file=f)
    if argv[0] == "seed":
        return seed(argv[1] if argv[1:] else "full")
    if argv[0] == "edit":
        note = scratchpad.listing()[0]
        return scratchpad.update(note["id"], "Added from somewhere else.", append=True) and None
    if argv[0] == "pad":
        return scratchpad.main(argv[1:])
    words = [w for w in argv[2:] if not w.startswith("--")]
    try:
        out = meeting(argv[1], words)
    except meetings.MeetingError as e:
        print(json.dumps({"error": str(e)}))
        return 1
    if out is not None:
        print(json.dumps(out))
        return 0
    if argv[1] in ("list", "show"):
        advance()
    return meetings.main(argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
