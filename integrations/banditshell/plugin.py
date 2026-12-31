import json
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

# The engine: in a checkout beside this folder, or where the installer puts it.
REPO = next((p for p in (Path(__file__).resolve().parents[2] / "engine",
                         Path.home() / ".local/share/hey-voice/engine") if (p / "media.py").is_file()), Path("."))
sys.path.insert(0, str(REPO))
import media  # noqa: E402

PORT = 8756
APP = [str(Path.home() / ".local/bin/voice-settings")]

PLAYERS = [("pause", "Pause"), ("dim", "Dim"), ("nothing", "Keep")]
OTHERS = [("nothing", "Leave"), ("dim", "Dim"), ("mute", "Mute")]
APPS = [("pause", "Pause"), ("dim", "Dim"), ("mute", "Mute"), ("nothing", "Keep")]
ICONS = {"pause": "pause_circle", "dim": "volume_down", "mute": "volume_off", "nothing": "play_circle"}
KEYS = {"pause": "ctrl+p", "dim": "ctrl+d", "mute": "ctrl+m", "nothing": "ctrl+l"}

out_lock = threading.Lock()
OLD_SHELL_SECONDS = 60

state = {"seq": 0, "text": "", "prefixed": True, "sent": {}, "open": False, "told": False, "until": 0.0}


def send(message):
    with out_lock:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


def daemon(path):
    try:
        token = (media.SHARE / "token").read_text().strip()
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", headers={"X-Gvoice-Token": token})
        with urllib.request.urlopen(req, timeout=0.6) as r:
            return json.loads(r.read())
    except (OSError, ValueError):
        return None


def options(choices):
    return [{"id": i, "label": label} for i, label in choices]


def choice_row(id_, title, subtitle, target, choices, current, keywords, playing=False, level=None, icon=None):
    props = {"target": target, "options": options(choices), "current": current,
             "playing": playing, "icon": icon or ICONS.get(current, "graphic_eq")}
    if level is not None:
        props["level"] = level
    does = f"Dims to {level}%" if current == "dim" and level is not None else {"pause": "Pauses", "dim": "Dims", "mute": "Mutes", "nothing": "Keeps playing"}.get(current, current)
    facts = [{"label": "While you talk", "value": does}]
    if playing:
        facts.append({"label": "Playing now", "value": "Yes"})
    if target.startswith("rule:"):
        facts.append({"label": "Matches", "value": f"anything named \"{target[5:]}\""})
    return {
        "id": id_, "title": title, "subtitle": subtitle, "qml": "ChoiceRow.qml", "props": props,
        "preview": {"text": subtitle, "facts": facts},
        "keywords": ["voice", "dictation"] + keywords,
        "actions": [{"id": f"set:{target}:{c}", "title": label, "icon": ICONS[c], "shortcut": KEYS[c]}
                    for c, label in choices if c != current and label],
    }


def rows(global_search=False):
    m = media.load_settings()["media"]
    status = daemon("/status")
    snap = daemon("/api/media") or {"sources": [], "holding": []}
    sources = snap["sources"]
    holding = set(snap.get("holding", []))
    ruled = {r["match"]: r for r in m["apps"]}

    phase = status["phase"] if status else "offline"
    playing = [{"name": s["name"], "effect": s["effect"], "action": s["action"]}
               for s in sources if s["playing"] or s["id"] in holding]
    title = {"idle": "Voice is ready", "listening": "Listening", "processing": "Transcribing",
             "typing": "Typing", "offline": "Voice is not running"}.get(phase, phase)
    items = [{
        "id": "status",
        "title": title,
        "subtitle": "Nothing is playing, so a dictation changes nothing" if status else "Start it with: voice up",
        "qml": "StatusCard.qml",
        "height": 2,
        "props": {"phase": phase, "playing": playing},
        "keywords": ["voice", "gvoice", "dictation", "whisper", "media", "music", "pause"],
        "preview": recent_preview(status),
        "actions": [
            {"id": "open", "title": "Open Voice", "icon": "tune", "run": APP},
            {"id": "history", "title": "Recent dictations", "icon": "history"},
        ] + ([{"id": "last", "title": "Copy the last dictation", "icon": "content_copy",
               "copy": status["last_text"]}] if status and status.get("last_text") else []),
    }]
    if global_search:
        return items

    items.append(choice_row("players", "Music and videos", "For apps without a rule", "players",
                            PLAYERS, m["players"], ["music", "video", "pause", "dim", "spotify"]))
    items.append(choice_row("others", "Other sound", "Games, calls, anything without a pause button",
                            "others", OTHERS, m["others"], ["games", "calls", "mute"], icon="speaker"))
    items.append(choice_row("dimto", "Dim to", "How loud dimmed sound stays", "dimto",
                            [("dim", "")], "dim", ["dim", "volume", "level"],
                            level=m["dim_to"], icon="volume_down"))

    by_match = {}
    for s in sources:
        by_match.setdefault(s["match"], s)
    for rule in m["apps"]:
        s = by_match.get(rule["match"])
        name = rule.get("name") or (s or {}).get("name") or rule["match"].capitalize()
        live = bool(s and (s["playing"] or s["id"] in holding))
        row = choice_row(
            f"rule:{rule['match']}", name,
            (s.get("title") or "Playing") if live else f"Its own rule, for anything named \"{rule['match']}\"",
            f"rule:{rule['match']}", APPS, rule["action"], [rule["match"], "rule"],
            playing=live, level=rule.get("dim_to", m["dim_to"]))
        row["actions"].append({"id": f"remove:{rule['match']}", "title": "Remove the rule", "icon": "delete",
                               "shortcut": "ctrl+shift+backspace"})
        items.append(row)

    for s in sources:
        if s["rule"] or s["match"] in ruled or not (s["playing"] or s["id"] in holding):
            continue
        items.append(choice_row(
            f"source:{s['match']}", s["name"], f"{s.get('title') or 'Playing'}. Pick one to give it its own rule",
            f"add:{s['match']}", APPS, s["action"], [s["match"], "playing"], playing=True))

    items.append({"id": "app", "title": "Open Voice", "subtitle": "The full settings, with Hold to try",
                  "icon": "tune", "run": APP, "keywords": ["voice", "settings", "dictation"]})
    return items


def when_of(h):
    try:
        return datetime.fromtimestamp(float(h.get("at", 0)))
    except (TypeError, ValueError):
        return datetime.fromtimestamp(0)


def recent_preview(status):
    history = load_history()[:6]
    if not history:
        return {"text": "No dictations yet."}
    lines = []
    for h in history:
        when = when_of(h).strftime("%H:%M")
        lines.append(f"{when}  {h['text']}")
    return {"text": "\n\n".join(lines)}


def load_history():
    try:
        return json.loads((media.SHARE / "history.json").read_text())
    except (OSError, ValueError):
        return []


DAYS = [("all", "Any day"), ("today", "Today"), ("yesterday", "Yesterday"), ("week", "This week")]


def on_day(h, day):
    if day == "all":
        return True
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    when = when_of(h)
    if day == "today":
        return when >= start
    if day == "yesterday":
        return start - timedelta(days=1) <= when < start
    return when >= start - timedelta(days=start.weekday())


def history_view(day="all"):
    items = []
    for h in [h for h in load_history() if on_day(h, day)][:50]:
        when = when_of(h).strftime("%a %d %b, %H:%M")
        items.append({
            "id": f"h:{h['id']}", "title": h["text"], "subtitle": when, "icon": "notes",
            "copy": h["text"],
            "actions": [{"id": "copy", "title": "Copy", "icon": "content_copy", "copy": h["text"]},
                        {"id": "use", "title": "Ready it for the retype key", "icon": "keyboard"}],
        })
    return {"type": "view", "view": {"kind": "list", "id": "history", "title": "Recent dictations",
                                     "placeholder": "Filter what you said", "items": items,
                                     "dropdown": {"title": "Said", "value": day,
                                                  "choices": [{"value": v, "title": t} for v, t in DAYS]}}}


def matches(item, words):
    hay = " ".join([item["title"], item.get("subtitle", "")] + item.get("keywords", [])).lower()
    return all(w in hay for w in words)


def answer(seq):
    items = rows(global_search=not state["prefixed"])
    words = state["text"].lower().split() if state["prefixed"] else []
    if words:
        items = [i for i in items if matches(i, words)]
    state["sent"] = {i["id"]: json.dumps(i, sort_keys=True) for i in items}
    send({"type": "results", "seq": seq, "items": items})


def watch():
    while True:
        time.sleep(1)
        live = state["open"] if state["told"] else time.time() < state["until"]
        if not live or not state["sent"]:
            continue
        try:
            items = rows(global_search=not state["prefixed"])
            words = state["text"].lower().split() if state["prefixed"] else []
            if words:
                items = [i for i in items if matches(i, words)]
            now = {i["id"]: json.dumps(i, sort_keys=True) for i in items}
            if set(now) != set(state["sent"]):
                answer(state["seq"])
                continue
            for i in items:
                if now[i["id"]] != state["sent"].get(i["id"]):
                    send({"type": "update", "item": i})
            state["sent"] = now
        except Exception as e:
            print(f"voice plugin watch: {e}", file=sys.stderr, flush=True)


PHASES = {"idle": "Voice is ready", "listening": "Listening", "processing": "Transcribing",
          "typing": "Typing", "offline": "Voice is not running"}
DONE = {"pause": "paused", "mute": "muted", "nothing": "kept"}
WILL = {"pause": "pauses", "mute": "mutes", "nothing": "keeps playing"}
mic = {"sent": "", "phase": "idle"}


def held_word(s):
    return f"dimmed to {s.get('dim_to', 0)}%" if s["action"] == "dim" else DONE.get(s["action"], s["action"])


def will_word(s):
    return f"dims to {s.get('dim_to', 0)}%" if s["action"] == "dim" else WILL.get(s["action"], s["action"])


def mic_item():
    status = daemon("/status")
    snap = daemon("/api/media") if status else None
    phase = status["phase"] if status else "offline"
    sources = (snap or {}).get("sources", [])
    holding = set((snap or {}).get("holding", []))
    held = [s for s in sources if s["id"] in holding]
    playing = [s for s in sources if s["playing"] and s["id"] not in holding]
    item = {"id": "mic", "click": "menu", "title": PHASES.get(phase, phase)}
    if phase == "offline":
        item.update(tone="warning", text="Start it with: voice up")
    elif held:
        item.update(tone="alarm" if phase != "idle" else "alert",
                    title=item["title"] if phase != "idle" else "Trying what a dictation does",
                    text=", ".join(f"{s['name']} {DONE.get(s['action'], 'dimmed')}" for s in held),
                    lines=[f"{s['name']} {held_word(s)}" for s in held])
    elif phase != "idle":
        item.update(tone="alarm", text="Nothing was playing")
    elif playing:
        item.update(tone="plain", text="While you talk: " + ", ".join(f"{s['name']} {will_word(s)}" for s in playing))
    else:
        item.update(tone="plain", text="Nothing is playing, so a dictation changes nothing")
    actions = []
    if phase == "idle" and held:
        actions.append({"id": "release", "title": "Give the sound back", "icon": "volume_up"})
    elif phase == "idle" and playing:
        actions.append({"id": "try", "title": "Try it for 5 seconds", "icon": "hearing"})
    actions.append({"id": "open", "title": "Open Voice", "icon": "tune", "run": APP})
    if status and status.get("last_text"):
        actions.append({"id": "last", "title": "Copy the last dictation", "icon": "content_copy",
                        "copy": status["last_text"]})
    item["actions"] = actions
    return item


def publish():
    item = mic_item()
    mic["phase"] = item["title"]
    text = json.dumps(item, sort_keys=True)
    if text != mic["sent"]:
        mic["sent"] = text
        send({"type": "status", "item": item})


def follow():
    """Publish the mic at once on every phase change gvoice announces, and
    every few seconds besides, so what is playing stays current."""
    last = None
    while True:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.connect(str(media.SHARE / "events.sock"))
                sock.settimeout(3)
                publish()
                buf = b""
                while True:
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        publish()
                        continue
                    if not chunk:
                        break
                    buf += chunk
                    *lines, buf = buf.split(b"\n")
                    for line in lines:
                        try:
                            phase = json.loads(line).get("phase")
                        except ValueError:
                            continue
                        if phase and phase != last:
                            last = phase
                            publish()
                            threading.Timer(0.4, publish).start()
        except OSError:
            pass
        except Exception as e:
            print(f"voice plugin follow: {e}", file=sys.stderr, flush=True)
        publish()
        time.sleep(3)


def app_choices():
    seen = {}
    for r in media.load_settings()["media"]["apps"]:
        seen[r["match"]] = r.get("name") or r["match"].capitalize()
    for s in (daemon("/api/media") or {}).get("sources", []):
        seen.setdefault(s["match"], s["name"])
    return [{"value": k, "title": v} for k, v in seen.items()] or [{"value": "spotify", "title": "Spotify"}]


def send_choices():
    send({"type": "choices", "word": "rule", "key": "app", "choices": app_choices()})


def run_rule(args):
    settings = media.load_settings()
    m = settings["media"]
    app, effect = args.get("app", ""), args.get("effect", "")
    try:
        level = max(0, min(90, int(str(args.get("level") or "").rstrip("%")))) if args.get("level") else None
    except ValueError:
        level = None
    name = dict((c["value"], c["title"]) for c in app_choices()).get(app, app.capitalize())
    rule = next((r for r in m["apps"] if r["match"] == app), None)
    if rule is None:
        rule = {"match": app, "name": name, "dim_to": m["dim_to"]}
        m["apps"].append(rule)
    rule["action"] = effect
    if level is not None:
        rule["dim_to"] = level
    media.save_settings(settings)
    said = f"dims to {rule['dim_to']}%" if effect == "dim" else WILL.get(effect, effect)
    send({"type": "effect", "do": "notify", "title": f"{name} {said} while you talk", "body": "Its own rule now, in Voice"})
    send({"type": "effect", "do": "close"})


def change(action_id):
    """Apply one pick from a row. Returns True when the settings changed."""
    settings = media.load_settings()
    m = settings["media"]
    verb, _, rest = action_id.partition(":")
    if verb == "set":
        target, _, value = rest.rpartition(":")
        if target in ("players", "others"):
            m[target] = value
        elif target.startswith("rule:"):
            for r in m["apps"]:
                if r["match"] == target[5:]:
                    r["action"] = value
        elif target.startswith("add:"):
            match = target[4:]
            name = next((s["name"] for s in (daemon("/api/media") or {}).get("sources", [])
                         if s["match"] == match), "")
            rule = {"match": match, "action": value, "dim_to": m["dim_to"]}
            if name:
                rule["name"] = name
            m["apps"].append(rule)
        else:
            return False
    elif verb == "level":
        target, _, value = rest.rpartition(":")
        if target == "dimto":
            m["dim_to"] = int(value)
        elif target.startswith("rule:"):
            for r in m["apps"]:
                if r["match"] == target[5:]:
                    r["dim_to"] = int(value)
    elif verb == "remove":
        m["apps"] = [r for r in m["apps"] if r["match"] != rest]
    else:
        return False
    media.save_settings(settings)
    return True


threading.Thread(target=watch, daemon=True).start()
threading.Thread(target=follow, daemon=True).start()

for line in sys.stdin:
    try:
        message = json.loads(line)
    except ValueError:
        continue
    kind = message.get("type")
    try:
        if kind == "query":
            state.update(seq=message["seq"], text=message.get("text", ""),
                         prefixed=bool(message.get("prefixed")), open=True,
                         until=time.time() + OLD_SHELL_SECONDS)
            answer(message["seq"])
        elif kind == "activate" and message.get("status"):
            action = message.get("action", "")
            if action == "try":
                daemon("/api/media/try?s=5")
            elif action == "release":
                daemon("/api/media/release")
            publish()
            threading.Timer(0.5, publish).start()
            threading.Timer(5.5, publish).start()
        elif kind == "activate":
            action = message.get("action", "")
            if message.get("view") == "history" and action == "use":
                daemon("/history/use/" + urllib.parse.quote(message["id"][2:]))
                send({"type": "effect", "do": "notify", "title": "Ready to retype",
                      "body": "Press the retype key where you want it"})
            elif action == "history":
                send(history_view())
            elif change(action):
                answer(message.get("seq", state["seq"]))
        elif kind in ("open", "close"):
            state.update(open=kind == "open", told=True)
            if kind == "open":
                send_choices()
        elif kind == "command" and message.get("word") == "rule":
            run_rule(message.get("arguments") or {})
        elif kind == "dropdown" and message.get("view") == "history":
            send(history_view(message.get("value", "all")))
        elif kind == "complete":
            send({"type": "fill", "text": "voice "})
    except Exception as e:
        print(f"voice plugin: {e}", file=sys.stderr, flush=True)
        if kind == "query":
            send({"type": "results", "seq": message.get("seq", 0), "items": []})
