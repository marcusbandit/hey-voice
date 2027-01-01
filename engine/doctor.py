#!/usr/bin/env python3
"""voice check: what is here, what is missing, and what that costs."""

import glob
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desktop  # noqa: E402
import media  # noqa: E402

TTY = sys.stdout.isatty()
failed = False


def say(good, what, fix="", needed=True):
    global failed
    failed |= not good and needed
    mark, colour = ("ok", 32) if good else ("missing", 31) if needed else ("optional", 33)
    mark = f"{mark:<9}"
    print((f"\033[{colour}m{mark}\033[0m" if TTY else mark) + what + ("" if good or not fix else f"\n         {fix}"))


def status():
    share = Path(os.environ.get("GVOICE_HOME", Path.home() / ".local/share/gvoice"))
    port = os.environ.get("GVOICE_PORT", "8756")
    try:
        request = urllib.request.Request(f"http://127.0.0.1:{port}/status",
                                         headers={"X-Gvoice-Token": (share / "token").read_text().strip()})
        with urllib.request.urlopen(request, timeout=3) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def main():
    for tool, package in (("uv", "uv"), ("jq", "jq"), ("curl", "curl"), ("pw-record", "pipewire-audio (Arch), pipewire-utils (Fedora) or pipewire-bin (Debian)"),
                          ("pactl", "libpulse or pulseaudio-utils"), ("wl-copy", "wl-clipboard")):
        say(bool(shutil.which(tool)), tool, f"install {package}")
    typing = [t for t in ("wtype", "ydotool") if shutil.which(t)]
    say(bool(typing), "a way to press keys", "install wtype (Hyprland, sway, niri) or ydotool (KDE)")
    say(any(os.access(p, os.R_OK) for p in glob.glob("/dev/input/event*")), "seeing when keys are let go",
        "without the input group, text waits a fixed quarter second", needed=False)

    try:
        import time
        window = desktop.ask(time.monotonic() + 1)
        say(True, f"the focused window ({window.get('class') or 'none'})")
    except desktop.Unreachable:
        say(False, "the focused window", "unknown on this desktop, so terminals do not get their own paste key", needed=False)

    now = status()
    say(now is not None, "the daemon", "voice up, then voice logs")
    if now:
        say(now["model_ready"], f"the speech model ({now['model']} on {now['device']})",
            now.get("last_error") or "still loading, or see voice logs")
    level = media.load_settings()["cleanup"]["level"]
    if level != "none":
        import meetings
        import polish
        # The daemon gets its model from the env file, which this shell has not read.
        model = os.environ.get("GVOICE_POLISH_MODEL") or meetings._daemon_env().get("GVOICE_POLISH_MODEL") or polish.MODEL
        try:
            with urllib.request.urlopen(polish.URL + "/api/tags", timeout=3) as r:
                here = any(model in (m.get("name"), m.get("model")) for m in json.load(r).get("models") or [])
        except (OSError, ValueError):
            here = False
        say(here, f"the cleanup model ({model})",
            "only fillers and stutters are removed without it: ./install.sh --cleanup", needed=False)
    unit = subprocess.run(["systemctl", "--user", "is-enabled", "gvoice.service"], capture_output=True, text=True).stdout.strip()
    say(unit == "enabled", "starts when you log in", "systemctl --user enable gvoice", needed=False)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
