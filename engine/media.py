"""What happens to the sound that is playing while you dictate.

The moment a dictation starts, hold() pauses, dims or mutes whatever is playing,
by the rules in ~/.config/gvoice/settings.json. release() puts back exactly what
hold() changed and nothing else, once the key comes up.

Two kinds of thing make sound here:

  players   anything with media controls (MPRIS): Spotify, a browser tab,
            a video player. These can be paused.
  others    sound without media controls: a game, a call, a notification.
            These can only be dimmed or muted.

Each app rule names an app and says what happens to it, and beats the global
setting for its kind. The settings file is read on every hold, so a change in
the Voice app or the launcher applies to the next dictation.

Standard library only: voice-daemon imports this, and so does the banditshell
launcher plugin, which runs on the system python.
"""

import json
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "gvoice"
SETTINGS_FILE = Path(os.environ.get("GVOICE_SETTINGS", CONFIG_DIR / "settings.json"))
SHARE = Path(os.environ.get("GVOICE_HOME", Path.home() / ".local/share/gvoice"))
# What the last hold changed, so a daemon that dies mid-dictation still gives
# the sound back on its next start instead of leaving Spotify at 20% forever.
HELD_FILE = SHARE / "media-held.json"
# A crash this long ago is not worth resuming music for: the user has moved on.
RECOVER_WITHIN = 600

PLAYER_ACTIONS = ("pause", "dim", "nothing")
OTHER_ACTIONS = ("dim", "mute", "nothing")
APP_ACTIONS = ("pause", "dim", "mute", "nothing")

DEFAULTS = {
    "media": {
        "players": "pause",
        "others": "nothing",
        "dim_to": 20,
        "apps": [],
    },
    "onboarded": False,
    "output": "auto",
    "microphone": "default",
    # Tried in order; the first one plugged in is used, and "microphone" after them.
    "microphones": [],
    # How much polish.py changes, and the longest it may hold the text up.
    "cleanup": {"level": "medium", "wait": 1.2},
    "learn": True,
    # What the user speaks, as Whisper's codes. A dictation starts in the first.
    "languages": ["en"],
}

OUTPUTS = ("auto", "type", "paste", "copy")
CLEANUP_LEVELS = ("none", "light", "medium", "high")

DIM_STEPS, DIM_SECONDS = 4, 0.12
RESTORE_STEPS, RESTORE_SECONDS = 6, 0.25

log = print


# ---------- settings ----------

def _percent(value, fallback):
    try:
        return max(0, min(100, int(round(float(value)))))
    except (TypeError, ValueError):
        return fallback


def languages(raw) -> list:
    """Whisper codes, each once. Never empty."""
    codes = [str(c).strip().lower().split("-")[0] for c in raw] if isinstance(raw, list) else []
    return list(dict.fromkeys(c for c in codes if re.fullmatch(r"[a-z]{2,3}", c))) or list(DEFAULTS["languages"])


def normalise(raw) -> dict:
    """Any settings object, however wrong, as one the rest of this file can trust."""
    raw = raw if isinstance(raw, dict) else {}
    media = raw.get("media") if isinstance(raw.get("media"), dict) else {}
    base = DEFAULTS["media"]
    out = {
        "players": media.get("players") if media.get("players") in PLAYER_ACTIONS else base["players"],
        "others": media.get("others") if media.get("others") in OTHER_ACTIONS else base["others"],
        "dim_to": _percent(media.get("dim_to"), base["dim_to"]),
        "apps": [],
    }
    seen = set()
    for rule in media.get("apps") or []:
        if not isinstance(rule, dict):
            continue
        match = str(rule.get("match", "")).strip().lower()
        if not match or match in seen:
            continue
        seen.add(match)
        clean = {"match": match,
                 "action": rule.get("action") if rule.get("action") in APP_ACTIONS else "dim"}
        if rule.get("name"):
            clean["name"] = str(rule["name"])[:80]
        if rule.get("dim_to") is not None:
            clean["dim_to"] = _percent(rule["dim_to"], out["dim_to"])
        out["apps"].append(clean)
    microphone = raw.get("microphone")
    cleanup = raw.get("cleanup") if isinstance(raw.get("cleanup"), dict) else {}
    try:
        wait = max(0.0, min(10.0, float(cleanup.get("wait"))))
    except (TypeError, ValueError):
        wait = DEFAULTS["cleanup"]["wait"]
    ranked = raw.get("microphones") if isinstance(raw.get("microphones"), list) else []
    return {"cleanup": {"level": cleanup.get("level") if cleanup.get("level") in CLEANUP_LEVELS
                        else DEFAULTS["cleanup"]["level"], "wait": wait},
            "microphones": list(dict.fromkeys(m.strip() for m in ranked if isinstance(m, str) and m.strip())),
            "learn": bool(raw.get("learn", True)),
            "languages": languages(raw.get("languages")),
            "media": out, "onboarded": bool(raw.get("onboarded", False)),
            "output": raw.get("output") if raw.get("output") in OUTPUTS else DEFAULTS["output"],
            "microphone": microphone.strip() if isinstance(microphone, str) and microphone.strip()
            else DEFAULTS["microphone"]}


def load_settings() -> dict:
    try:
        return normalise(json.loads(SETTINGS_FILE.read_text()))
    except (OSError, ValueError):
        return normalise({})


def save_settings(settings) -> dict:
    clean = normalise(settings)
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=2) + "\n")
    tmp.replace(SETTINGS_FILE)
    return clean


# ---------- what is making sound ----------

def run(cmd, timeout=2.0) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def list_players() -> list[dict]:
    out = run(["playerctl", "-a", "status", "-f", "{{playerInstance}}\t{{playerName}}\t{{status}}"])
    players = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0]:
            players.append({"instance": parts[0], "name": parts[1], "status": parts[2]})
    return players


def player_pid(instance: str) -> int | None:
    out = run(["busctl", "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
               "org.freedesktop.DBus", "GetConnectionUnixProcessID", "s",
               f"org.mpris.MediaPlayer2.{instance}"])
    m = re.match(r"u (\d+)", out.strip())
    return int(m.group(1)) if m else None


def player_identity(instance: str) -> str:
    out = run(["busctl", "--user", "get-property", f"org.mpris.MediaPlayer2.{instance}",
               "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2", "Identity"])
    m = re.match(r's "(.*)"', out.strip())
    return m.group(1) if m else ""


def list_streams() -> list[dict]:
    try:
        raw = json.loads(run(["pactl", "-f", "json", "list", "sink-inputs"]) or "[]")
    except ValueError:
        return []
    streams = []
    for s in raw:
        props = s.get("properties", {})
        vol = s.get("volume", {})
        try:
            pid = int(props.get("application.process.id", 0))
        except ValueError:
            pid = 0
        streams.append({
            "index": s.get("index"),
            "app": props.get("application.name", ""),
            "binary": props.get("application.process.binary", ""),
            "pid": pid,
            "title": props.get("media.name", ""),
            "corked": bool(s.get("corked")),
            "muted": bool(s.get("mute")),
            "volume": [ch.get("value", 0) for ch in vol.values()],
        })
    return streams


def ancestors(pid: int) -> set[int]:
    """pid and every parent above it. Chrome plays from a child of the process
    that owns its MPRIS name, so a stream belongs to a player when the player's
    pid is anywhere up its chain."""
    chain = set()
    while pid > 1 and pid not in chain:
        chain.add(pid)
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return chain


def gather(players: list[dict], streams: list[dict], pids: dict, chains: dict) -> list[dict]:
    """Players and loose streams as one list of sources, each with the names a
    rule can match and the streams that carry its sound. Pure, for the tests."""
    sources, claimed = [], set()
    for p in players:
        pid = pids.get(p["instance"])
        own = [s for s in streams if pid and pid in chains.get(s["pid"], {s["pid"]})]
        if not own:
            word = p["name"].lower()
            own = [s for s in streams
                   if word and (word in s["app"].lower() or word in s["binary"].lower())]
        claimed.update(s["index"] for s in own)
        names = {p["name"], p["instance"], p.get("identity", "")}
        names.update(s["app"] for s in own)
        names.update(s["binary"] for s in own)
        app = own[0]["app"] if own else ""
        sources.append({
            "kind": "player",
            "id": p["instance"],
            "name": (app if app != app.lower() else "") or p.get("identity") or app or p["name"],
            "suggest": (app or p["name"]).lower(),
            "names": sorted(n.lower() for n in names if n),
            "player": p["instance"],
            "playing": p["status"] == "Playing",
            "streams": own,
        })
    loose = {}
    for s in streams:
        if s["index"] in claimed:
            continue
        key = (s["app"] or s["binary"] or "unknown").lower()
        loose.setdefault(key, []).append(s)
    for key, group in loose.items():
        names = {s["app"] for s in group} | {s["binary"] for s in group}
        sources.append({
            "kind": "other",
            "id": f"app:{key}",
            "name": group[0]["app"] or group[0]["binary"] or "Unknown app",
            "suggest": key,
            "names": sorted(n.lower() for n in names if n),
            "player": None,
            "playing": any(not s["corked"] for s in group),
            "streams": group,
        })
    return sources


def discover(names: bool = True) -> list[dict]:
    """Every source on the system. names=False skips the display names, which
    a hold has no use for, to get to the pause sooner."""
    players = list_players()
    streams = list_streams()
    pids = {p["instance"]: player_pid(p["instance"]) for p in players}
    for p in players:
        p["identity"] = player_identity(p["instance"]) if names else ""
    chains = {s["pid"]: ancestors(s["pid"]) for s in streams if s["pid"]}
    return gather(players, streams, pids, chains)


# ---------- deciding ----------

def rule_for(source: dict, media: dict) -> dict | None:
    for rule in media["apps"]:
        if any(rule["match"] in n for n in source["names"]):
            return rule
    return None


def action_for(source: dict, media: dict) -> tuple[str, int]:
    rule = rule_for(source, media)
    if rule:
        action, dim_to = rule["action"], rule.get("dim_to", media["dim_to"])
    else:
        action = media["players"] if source["kind"] == "player" else media["others"]
        dim_to = media["dim_to"]
    # Sound without media controls cannot be paused; muting is the nearest thing.
    if action == "pause" and not source["player"]:
        action = "mute"
    return action, dim_to


def plan(sources: list[dict], media: dict) -> list[dict]:
    """The changes a hold makes, as data. Pure, for the tests."""
    ops = []
    for src in sources:
        if not src["playing"]:
            continue
        action, dim_to = action_for(src, media)
        if action == "pause":
            ops.append({"op": "pause", "player": src["player"], "name": src["name"], "id": src["id"]})
            continue
        for s in src["streams"]:
            if s["corked"]:
                continue
            if action == "mute" and not s["muted"]:
                ops.append({"op": "mute", "stream": s["index"], "name": src["name"], "id": src["id"]})
            elif action == "dim" and dim_to < 100 and s["volume"]:
                low = [round(v * dim_to / 100) for v in s["volume"]]
                ops.append({"op": "dim", "stream": s["index"], "name": src["name"], "id": src["id"],
                            "from": s["volume"], "to": low})
    return ops


def describe(action: str, dim_to: int) -> str:
    return {"pause": "Pauses", "mute": "Mutes", "nothing": "Keeps playing",
            "dim": f"Dims to {dim_to}%"}[action]


# ---------- doing ----------

def set_volume(index, values):
    run(["pactl", "set-sink-input-volume", str(index), *[str(int(v)) for v in values]])


def ramp(moves, steps, seconds):
    """Glide several streams at once, [(index, start, end)], instead of one jump."""
    if not moves:
        return
    for step in range(1, steps + 1):
        t = step / steps
        for index, start, end in moves:
            set_volume(index, [a + (b - a) * t for a, b in zip(start, end)])
        if step < steps:
            time.sleep(seconds / steps)


def apply(ops):
    for op in ops:
        if op["op"] == "pause":
            run(["playerctl", "-p", op["player"], "pause"])
        elif op["op"] == "mute":
            run(["pactl", "set-sink-input-mute", str(op["stream"]), "1"])
    ramp([(o["stream"], o["from"], o["to"]) for o in ops if o["op"] == "dim"],
         DIM_STEPS, DIM_SECONDS)


def undo(ops):
    """Give back what apply() took, but only where nobody has touched it since:
    a player the user stopped stays stopped, a volume they moved stays moved."""
    if not ops:
        return
    streams = {s["index"]: s for s in list_streams()}
    moves = []
    for op in ops:
        if op["op"] == "pause":
            status = run(["playerctl", "-p", op["player"], "status"]).strip()
            if status == "Paused":
                run(["playerctl", "-p", op["player"], "play"])
        elif op["op"] == "mute":
            s = streams.get(op["stream"])
            if s and s["muted"]:
                run(["pactl", "set-sink-input-mute", str(op["stream"]), "0"])
        elif op["op"] == "dim":
            s = streams.get(op["stream"])
            if s and len(s["volume"]) == len(op["to"]) and all(
                    abs(a - b) <= 700 for a, b in zip(s["volume"], op["to"])):
                moves.append((op["stream"], s["volume"], op["from"]))
    ramp(moves, RESTORE_STEPS, RESTORE_SECONDS)


class Media:
    """Runs every hold and release on one thread, in the order they were asked
    for, so a quick second press can never pause before the last resume."""

    def __init__(self):
        self.jobs = queue.Queue()
        self.held: list[dict] = []
        self.lock = threading.Lock()
        threading.Thread(target=self._work, daemon=True, name="media").start()

    def _work(self):
        while True:
            job = self.jobs.get()
            try:
                job()
            except Exception as e:
                log("media:", e)
            finally:
                self.jobs.task_done()

    def hold(self):
        self.jobs.put(self._hold)

    def release(self):
        self.jobs.put(self._release)

    def release_now(self, timeout=3.0):
        """For shutdown: give the sound back before the process goes away."""
        self.release()
        done = threading.Event()
        self.jobs.put(done.set)
        done.wait(timeout)

    def _hold(self):
        if self.held:
            return
        t0 = time.monotonic()
        media = load_settings()["media"]
        ops = plan(discover(names=False), media)
        if not ops:
            return
        with self.lock:
            self.held = ops
        _write_held(ops)
        apply(ops)
        log(f"media: {', '.join(_summary(o) for o in ops)} "
            f"in {(time.monotonic() - t0) * 1000:.0f}ms")

    def _release(self):
        with self.lock:
            ops, self.held = self.held, []
        if not ops:
            return
        undo(ops)
        HELD_FILE.unlink(missing_ok=True)
        log(f"media: gave back {len(ops)}")

    def holding(self) -> list[dict]:
        with self.lock:
            return list(self.held)

    def recover(self):
        """A daemon that died holding sound gives it back on the next start."""
        try:
            saved = json.loads(HELD_FILE.read_text())
        except (OSError, ValueError):
            return
        HELD_FILE.unlink(missing_ok=True)
        if time.time() - saved.get("at", 0) > RECOVER_WITHIN:
            # Too old to resume music for, but a volume left at 20% is still
            # wrong, so those come back regardless.
            ops = [o for o in saved.get("ops", []) if o.get("op") != "pause"]
        else:
            ops = saved.get("ops", [])
        if ops:
            log(f"media: giving back {len(ops)} left over from the last run")
            self.jobs.put(lambda: undo(ops))


def _summary(op) -> str:
    return {"pause": "paused", "mute": "muted", "dim": "dimmed"}[op["op"]] + f" {op['name']}"


def _write_held(ops):
    try:
        SHARE.mkdir(parents=True, exist_ok=True)
        HELD_FILE.write_text(json.dumps({"at": time.time(), "ops": ops}))
    except OSError:
        pass


def snapshot() -> dict:
    """What the Voice app and the launcher show: every source, playing or
    not, and what the next dictation would do to it."""
    media = load_settings()["media"]
    out = []
    for src in discover():
        action, dim_to = action_for(src, media)
        rule = rule_for(src, media)
        out.append({
            "id": src["id"],
            "kind": src["kind"],
            "name": src["name"],
            "match": src["suggest"],
            "playing": src["playing"],
            "title": next((s["title"] for s in src["streams"] if not s["corked"]), ""),
            "action": action,
            "dim_to": dim_to,
            "effect": describe(action, dim_to),
            "rule": rule["match"] if rule else None,
        })
    out.sort(key=lambda s: (not s["playing"], s["kind"] != "player", s["name"].lower()))
    return {"sources": out}

