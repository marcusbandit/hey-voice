#!/usr/bin/env python3
"""What a dictation does to playing sound, checked without touching any. ./check runs this."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import media

SPOTIFY = {"instance": "spotify", "name": "spotify", "status": "Playing", "identity": "Spotify"}
ZEN = {"instance": "firefox.instance_1_3036", "name": "firefox", "status": "Playing",
       "identity": "Mozilla zen"}
STOPPED = {"instance": "filmbox", "name": "filmbox", "status": "Stopped", "identity": "Filmbox"}


def stream(index, app, binary, pid, corked=False, volume=(65536, 65536)):
    return {"index": index, "app": app, "binary": binary, "pid": pid, "title": "",
            "corked": corked, "muted": False, "volume": list(volume)}


STREAMS = [
    stream(1, "spotify", "spotify", 6517),
    stream(2, "Zen", "zen-bin", 9001),       # a child of the Zen process
    stream(3, "Steam", "steam", 4242),       # no media controls
    stream(4, "Filmbox", "filmbox", 777, corked=True),
]
PIDS = {"spotify": 6517, "firefox.instance_1_3036": 3036, "filmbox": 777}
CHAINS = {6517: {6517}, 9001: {9001, 3036}, 4242: {4242}, 777: {777}}


def sources():
    return media.gather([SPOTIFY, ZEN, STOPPED], STREAMS, PIDS, CHAINS)


def plan(settings):
    return media.plan(sources(), media.normalise({"media": settings})["media"])


def summary(ops):
    return sorted((o["op"], o["name"]) for o in ops)


failed = total = 0


def expect(label, got, want):
    global failed, total
    total += 1
    if got != want:
        failed += 1
        print(f"FAIL {label}\n  expected: {want}\n  got:      {got}")


by_id = {s["id"]: s for s in sources()}
expect("a child process's stream belongs to its player",
       [s["index"] for s in by_id["firefox.instance_1_3036"]["streams"]], [2])
expect("Zen is named by its stream, not as Mozilla zen", by_id["firefox.instance_1_3036"]["name"], "Zen")
expect("a stream without media controls is its own source", by_id["app:steam"]["kind"], "other")
expect("a stopped player is not playing", by_id["filmbox"]["playing"], False)

expect("default: pause every playing player, leave other sound alone",
       summary(plan({})), [("pause", "Spotify"), ("pause", "Zen")])

expect("pause all, but Spotify only gets quiet",
       summary(plan({"apps": [{"match": "spotify", "action": "dim", "dim_to": 15}]})),
       [("dim", "Spotify"), ("pause", "Zen")])

dim = plan({"apps": [{"match": "spotify", "action": "dim", "dim_to": 15}]})
expect("dimming scales every channel to the rule's level",
       next(o for o in dim if o["op"] == "dim")["to"], [9830, 9830])
expect("and remembers where it was", next(o for o in dim if o["op"] == "dim")["from"], [65536, 65536])

expect("dim everything, other sounds too",
       summary(plan({"players": "dim", "others": "dim"})),
       [("dim", "Spotify"), ("dim", "Steam"), ("dim", "Zen")])

expect("players left alone, other sound muted",
       summary(plan({"players": "nothing", "others": "mute"})), [("mute", "Steam")])

expect("a rule can leave one player playing",
       summary(plan({"apps": [{"match": "zen", "action": "nothing"}]})), [("pause", "Spotify")])

expect("pause on a game means mute, it has no pause button",
       summary(plan({"apps": [{"match": "steam", "action": "pause"}]})),
       [("mute", "Steam"), ("pause", "Spotify"), ("pause", "Zen")])

expect("dimmed to 100% is no change at all", summary(plan({"players": "dim", "dim_to": 100})), [])

expect("rules match any case", media.normalise({"media": {"apps": [{"match": " Spotify "}]}})
       ["media"]["apps"][0]["match"], "spotify")
expect("nonsense settings fall back to the defaults", media.normalise({"media": {"players": "explode",
       "dim_to": "loud", "apps": "no"}})["media"], media.DEFAULTS["media"])

expect("output and microphone default to the old behaviour",
       (media.normalise({})["output"], media.normalise({})["microphone"]), ("auto", "default"))
chosen = media.normalise({"output": "copy", "microphone": " alsa_input.x "})
expect("a chosen output and microphone survive", (chosen["output"], chosen["microphone"]), ("copy", "alsa_input.x"))
expect("an unknown output falls back to auto", media.normalise({"output": "email"})["output"], "auto")
expect("a blank microphone falls back to the default", media.normalise({"microphone": "  "})["microphone"], "default")

print(f"media: {total - failed}/{total} passed" if not failed else f"media: {failed} failed, {total - failed} passed")
sys.exit(1 if failed else 0)
