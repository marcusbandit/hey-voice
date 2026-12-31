#!/usr/bin/env python3
"""A stand-in for voice-daemon with invented data, for working on the app.

  fake-daemon.py [--port 8799] [--home DIR] [--old] [--empty]

--home gets the token, a word list and recordings to play. --old answers like a daemon
from before the new pages, --empty like one that has heard nothing yet.
"""

import argparse
import json
import math
import random
import struct
import time
import wave
from collections import Counter
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8799)
ap.add_argument("--home", type=Path, default=Path("/tmp/voice-dev/share"))
ap.add_argument("--old", action="store_true")
ap.add_argument("--empty", action="store_true")
args = ap.parse_args()

rnd = random.Random(7)
now = time.time()
args.home.mkdir(parents=True, exist_ok=True)
(args.home / "token").write_text("dev-token\n")
(args.home / "vocabulary").write_text("""# invented
lighthouse = light house, lite house
sourdough = sour dough, sower dough
Robin Sample = Robin Simple, Robbing Sample
binoculars = bin oculars
Sampletown
harbour = harbor, harper
teapot = tea pot
kite = kyte, kight
greenhouse = green house
you@example.com =~ you (at|et) example (dot|punctum) com
Alex Example
bicycle
""")


def speech(name, seconds):
    """Something that looks like talking: syllables, words, and pauses to think."""
    path, r = args.home / name, random.Random(name)
    loud = []           # one value for every 10 ms
    while len(loud) < seconds * 100:
        for _ in range(r.randint(3, 11)):
            peak, n = r.uniform(0.35, 1), r.randint(9, 24)
            loud += [peak * math.sin(math.pi * k / n) for k in range(n)] + [0.0] * r.randint(0, 5)
        loud += [0.0] * r.choice([15, 30, 60, 90, 220])
    data = bytearray()
    for level in loud[:int(seconds * 100)]:
        data += struct.pack("<160h", *(int(r.gauss(0, 1) * 2600 * level + r.gauss(0, 12)) for _ in range(160)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(bytes(data))
    return str(path)


SAID = [
    ("Can you move the picnic to Saturday and tell Alex Example to bring the blankets?",
     "Um, can you, can you move the picnic to Friday, no wait, Saturday and tell Alex Example to bring the the blankets?"),
    ("The garden shed needs a new roof before winter.", None),
    ("Three things for the lighthouse trip:\n\n1. Book the ferry.\n2. Pack the binoculars.\n3. Charge the camera.",
     "Okay, three things for the lighthouse trip. First, book the ferry. Second, uh, pack the binoculars. And third, charge the camera."),
    ("Thanks, that works for me.", None),
    ("I think the kite drawing should be bigger, with the tail going off the edge of the page. The sky can stay plain. "
     "If the blue looks too dark in print we can lighten it, but I would rather see a proof first, because the last one "
     "came back lighter than it looked on the screen and we ended up printing it twice.",
     "I think the kite drawing should be, um, bigger, with the tail going off the edge of the page. The sky can stay plain. "
     "If the blue looks too dark in print we can, we can lighten it, but I would rather see a proof first, because, uh, the last one "
     "came back lighter than it looked on the screen and we ended up printing it twice."),
    ("Where did we put the spare key?", None),
    ("Write to Robin Sample that the bread course starts at ten.", "Write to Robin Sample that the bread course starts at, um, ten."),
    ("The soup was better with less salt.", None),
]
clips = [speech(f"{i}.wav", max(2.5, len(raw or text) / 11)) for i, (text, raw) in enumerate(SAID)]
history = []
at = now - 240
for i in range(26):
    text, raw = SAID[i % len(SAID)]
    entry = {"id": f"{at:.6f}", "text": text, "at": at}
    if raw:
        entry["raw"] = raw
    if i % 4 != 3:
        entry["clip"] = clips[i % len(SAID)]
    history.append(entry)
    at -= rnd.choice([600, 2400, 9000, 30000])

learned = [
    {"id": "l1", "heard": "Alex Eggsample", "meant": "Alex Example", "count": 6, "state": "suggested"},
    {"id": "l2", "heard": "light house", "meant": "lighthouse", "count": 3, "state": "suggested"},
    {"id": "l3", "heard": "Robin Simple", "meant": "Robin Sample", "count": 14, "state": "active"},
    {"id": "l4", "heard": "sour dough", "meant": "sourdough", "count": 9, "state": "active"},
    {"id": "l5", "heard": "bin oculars", "meant": "binoculars", "count": 2, "state": "active"},
    {"id": "l6", "heard": "very", "meant": "ferry", "count": 2, "state": "rejected"},
]
for e in learned:
    e.update(first=now - 9e5, last=now - 9e4, app="editor")
snippets = [
    {"trigger": "my address", "text": "Alex Example\nExample Street 12\n1234 Sampletown"},
    {"trigger": "short bio", "text": "Alex Example bakes bread and draws kites."},
]
rewrites = [
    {"name": "Polish", "prompt": "Make this read well: clear, correct and natural, in the same voice, with every point kept.", "auto": False},
    {"name": "Shorter", "prompt": "Say the same in as few words as possible. Keep every request, name and number.", "auto": False},
    {"name": "Bullet points", "prompt": "Turn this into a bullet list, one point per line.", "auto": False},
]
mics = [{"name": "alsa_input.usb-desk", "title": "Desk microphone"},
        {"name": "alsa_input.usb-headset", "title": "Headset"},
        {"name": "alsa_input.pci-front", "title": "Built-in audio analog stereo"}]
if args.empty:
    history, learned, snippets = [], [], []


# ---- statistics ------------------------------------------------------------

DAYS = 118
today = date.today()
days = []
for i in range(DAYS):
    d = today - timedelta(days=DAYS - 1 - i)
    n = 0 if rnd.random() < 0.08 and i < DAYS - 14 else max(1, int(rnd.gauss(26 if d.weekday() < 5 else 12, 8)))
    words = None if i < 12 and n else int(n * rnd.uniform(22, 48) * (0.7 + i / DAYS * 0.6))
    days.append({"date": d.isoformat(), "dictations": n, "words": words,
                 "dictations_without_text": n if words is None else 0, "audio_minutes": round(n * 0.32, 1)})
WORDS = ["garden", "lighthouse", "bread", "kite", "ferry", "picnic", "camera", "blanket", "window", "paint", "harbour",
         "soup", "ladder", "recipe", "lantern", "map", "bicycle", "greenhouse", "notebook", "teapot", "orchard", "rope"]
PHRASES = ["the lighthouse trip", "bread course", "spare key", "garden shed", "kite drawing", "proof first",
           "ferry ticket", "paint the window frames", "picnic blanket", "lighter than the last one"]


def buckets(edges, counts):
    return [{"from": a, "to": b, "count": c} for a, b, c in zip(edges, edges[1:] + [None], counts)]


def stats(span):
    part = days[-span:] if span else days
    scale = sum(d["words"] or 0 for d in part) / 40000
    c = lambda n: max(1, int(n * scale))  # noqa: E731
    heat = [[0] * 24 for _ in range(7)]
    for d in part:
        w = date.fromisoformat(d["date"]).weekday()
        for _ in range(d["dictations"]):
            h = int(rnd.gauss(*rnd.choice([(10, 1.6), (15, 2.2), (21, 1.4)])))
            heat[w][max(0, min(23, h))] += 1
    weeks = Counter()
    for d in part:
        y, w, _ = date.fromisoformat(d["date"]).isocalendar()
        weeks[f"{y}-W{w:02d}"] += d["words"] or 0
    weeks = sorted((k, v) for k, v in weeks.items() if v)
    words = sum(d["words"] or 0 for d in part)
    n = sum(d["dictations"] for d in part)
    hours = sum(d["audio_minutes"] for d in part) / 60
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"), "days": span,
        "range": {"first": part[0]["date"], "last": part[-1]["date"]}, "notes": {},
        "totals": {"dictations": n, "dictations_with_text": n, "dictations_unspaced_language": 0, "words": words,
                   "hours_spoken": round(hours, 2), "time_saved_hours_vs_typing_40wpm": round(words / 2400 - hours, 2),
                   "time_saved_assumption": ""},
        "streak_days": {"current": 14, "longest": 41, "today_counted": True},
        "per_day": part,
        "heatmap": {"rows": "", "cols": "", "counts": heat},
        "pace_wpm": {"median": 212.0, "n": n, "basis": "",
                     "weekly": [{"week": k, "wpm": round(212 + 14 * math.sin(i / 2.1) + rnd.uniform(-6, 6), 1), "n": 80}
                                for i, (k, _) in enumerate(weeks)]},
        "top_words": [{"word": w, "count": c(640 / (i + 1.6) ** 0.8)} for i, w in enumerate(WORDS)],
        "top_phrases": [{"phrase": p, "count": c(90 / (i + 1.4) ** 0.7)} for i, p in enumerate(PHRASES)],
        "fillers": {"counts": {"actually": c(140), "you know": c(96), "uh": c(61), "kind of": c(40), "um": c(33), "basically": c(18)},
                    "per_100_words": 0.92, "words": words,
                    "weekly": [{"week": k, "per_100_words": round(1.5 - i * 0.045 + rnd.uniform(-0.16, 0.16), 2), "words": v}
                               for i, (k, v) in enumerate(weeks)]},
        "distinctive_last_30_days": [{"word": w, "recent": 60 - i * 3, "before": i % 4, "z": round(9.4 - i * 0.42, 2)}
                                     for i, w in enumerate(["ferry", "binoculars", "lantern", "sourdough", "harbour", "proof",
                                                            "orchard", "teapot", "greenhouse", "rope", "gulls", "timetable",
                                                            "varnish", "compass", "raincoat", "pier"])],
        "vocabulary_size": c(3120),
        "sentences": {"median_words": 9, "n": c(4100),
                      "distribution": buckets([1, 3, 6, 10, 15, 20, 30, 50], [c(x) for x in (310, 720, 1090, 940, 520, 380, 110, 24)]),
                      "longest": {"words": 74, "id": 1, "date": part[-1]["date"]}},
        "pauses": {"min_seconds": 0.3, "n": c(5200), "dictations": n, "median_seconds": 0.62, "p90_seconds": 1.9,
                   "per_minute_of_speech": 14.2, "longest": {"seconds": 41.0, "id": 2, "date": part[-1]["date"]},
                   "distribution": buckets([0.3, 0.5, 1, 1.5, 2, 3, 5, 10], [c(x) for x in (1900, 1720, 720, 380, 260, 140, 60, 20)]),
                   "long_pause_seconds": 1.5, "long_n": c(860),
                   "words_before_long_pauses": None if span == 7 else [{"word": w, "count": c(74 / (i + 1.3) ** 0.7)} for i, w in enumerate(
                       ["and", "so", "the", "because", "but", "then", "picnic", "with", "maybe", "that"])],
                   "words_before_long_pauses_n": c(420), "words_before_long_pauses_dictations": n},
        "dictation_length": {"median_seconds": 11, "n": n, "median_words": 24, "words_n": n,
                             "seconds": buckets([0, 5, 15, 30, 60, 120, 300], [c(x) for x in (420, 900, 610, 290, 110, 38, 6)]),
                             "words": buckets([0, 5, 10, 25, 50, 100, 250, 500], [1] * 8)},
        "apps": {"n": c(1500), "share": [{"app": a, "count": c(s * 1500), "share": s} for a, s in
                                         (("Browser", .46), ("Editor", .27), ("Chat", .16), ("Notes", .08), ("Mail", .03))]},
        "openings": [{"word": w, "count": c(260 / (i + 1.5) ** 0.8)} for i, w in enumerate(
            ["okay", "can", "so", "and", "the", "I", "please", "what", "now", "write"])],
        "corrections": {"patterns": [], "total": c(118), "dictations_with_one": c(90), "per_100_dictations": 4.1, "n": n},
    }


NOTHING = {
    "days": None, "range": {"first": None, "last": None},
    "totals": {"dictations": 0, "dictations_with_text": 0, "words": 0, "hours_spoken": 0, "time_saved_hours_vs_typing_40wpm": None},
    "streak_days": {"current": 0, "longest": 0, "today_counted": False}, "per_day": [],
    "heatmap": {"counts": [[0] * 24 for _ in range(7)]}, "pace_wpm": {"median": None, "n": 0, "weekly": []},
    "top_words": [], "top_phrases": [], "fillers": {"counts": {}, "per_100_words": None, "weekly": []},
    "distinctive_last_30_days": None, "vocabulary_size": 0, "sentences": {"median_words": None, "n": 0, "distribution": []},
    "pauses": {"n": 0, "median_seconds": None, "distribution": [], "words_before_long_pauses": None},
    "dictation_length": {"median_seconds": None, "n": 0, "seconds": []}, "apps": None, "openings": [],
    "corrections": {"total": 0, "n": 0},
}

SOURCES = [
    {"id": "p1", "kind": "player", "name": "Music player", "title": "Harbour song", "match": "music player", "playing": True,
     "action": "pause", "effect": "Pauses", "rule": None},
    {"id": "s1", "kind": "stream", "name": "Game", "title": "", "match": "game", "playing": False,
     "action": "nothing", "effect": "Keeps playing", "rule": None},
]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        print(unquote(fmt % a)[:600], flush=True)

    def reply(self, data, status=200):
        body = data.encode() if isinstance(data, str) else (json.dumps(data) + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        global history, learned, snippets, rewrites
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path
        if self.headers.get("X-Gvoice-Token") != "dev-token":
            return self.reply("bad token\n", 403)
        if len(self.path) > 8150:       # the real server refuses a longer line
            return self.reply("too long\n", 400)
        if path == "/status":
            return self.reply({"phase": "idle", "listening": False, "vocabulary": str(args.home / "vocabulary")})
        if path == "/api/media":
            return self.reply({"sources": SOURCES, "holding": [], "phase": "idle"})
        if path in ("/api/media/try", "/api/media/release"):
            return self.reply({})
        if path == "/history":
            return self.reply(history)
        if path.startswith("/history/drop/"):
            history = [e for e in history if e["id"] != path.rsplit("/", 1)[1]]
            return self.reply("dropped\n")
        if args.old:
            return self.reply("no\n", 404)
        if path == "/api/history":
            return self.reply(history)
        if path == "/api/stats":
            return self.reply(NOTHING if args.empty else stats(int(q["days"]) if "days" in q else None))
        if path == "/api/microphones":
            return self.reply(mics)
        if path.startswith("/api/learned"):
            action = path[len("/api/learned"):].strip("/")
            if action == "add":
                learned.append({"id": f"l{time.time()}", "heard": q["heard"], "meant": q["meant"], "count": 1,
                                "first": now, "last": now, "app": None, "state": "active"})
            elif action == "remove":
                learned = [e for e in learned if e["id"] != q["id"]]
            elif action:
                for e in learned:
                    if e["id"] == q["id"]:
                        e["state"] = {"reject": "rejected", "activate": "active"}[action]
            return self.reply(learned)
        if path == "/api/snippets/save":
            snippets = json.loads(q["d"])
        if path.startswith("/api/snippets"):
            return self.reply(snippets)
        if path == "/api/rewrites/save":
            rewrites = json.loads(q["d"])
        if path.startswith("/api/rewrites"):
            return self.reply(rewrites)
        if path.startswith("/rewrite/"):
            return self.reply(f"rewriting {unquote(path[9:])}\n")
        return self.reply("no\n", 404)


print(f"fake daemon on {args.port}, home {args.home}", flush=True)
ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
