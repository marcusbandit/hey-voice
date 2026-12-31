#!/usr/bin/env python3
"""Drives the app in a headless gamescope against the fake daemon.

  shots.py run WIDTHxHEIGHT STEPS.txt     one app, one size, one list of steps
  shots.py all WIDTHxHEIGHT:STEPS.txt[:VAR=VALUE...] ...   several at once

A step per line:
  page words          go to a page
  move X Y | click X Y | press X Y | release | drag X Y X2 Y2 | wheel N
  action NAME         any other action of the app
  key NAME ...        X key names (modifiers do not reach the app in here)
  type TEXT
  wait SECONDS
  shot NAME           into dev/shots/NAME.png
  voice ...           run the stand-in client from outside the app
  client on|off       install the client, or take it away
  close               ask the window to close
  notes | calls       print the notes as saved, or what the app asked the client and pw-play
Options in the environment: FAKE="--old" or "--empty" or "none", TOUR=full|new|seen,
DATA=full|empty|long for meetings and notes, CLIENT=none for no `voice` command,
FAKE_START=fail, FAKE_ASK=fail and FAKE_AGE=seconds for fake-voice.py.
Everything lives in a temporary directory with a stubbed pw-play and systemctl,
so nothing here reaches the real daemon, config, session bus or speakers.
"""

import ctypes
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEV = Path(__file__).resolve().parent
APP = DEV.parent / "target/release/voice-settings"
SHOTS = DEV / "shots"


def outer(size, steps):
    w, h = size.split("x")
    os.execvp("gamescope", ["gamescope", "--backend", "headless", "-W", w, "-H", h, "-w", w, "-h", h,
                            "--force-windows-fullscreen", "--", sys.executable, __file__, "inner", size, steps])


def together(jobs):
    """Several runs side by side, each ended after a minute whatever it does."""
    running = []
    for job in jobs:
        size, steps, *env = job.split(":")
        log = Path(steps).with_suffix(f".{size}.log")
        running.append((job, log, subprocess.Popen(
            [sys.executable, __file__, "run", size, steps], env={**os.environ, **dict(e.split("=", 1) for e in env)},
            stdin=subprocess.DEVNULL, stdout=open(log, "w"), stderr=subprocess.STDOUT, start_new_session=True)))
        time.sleep(2)       # two gamescopes starting together trip over each other
    end = time.time() + 60
    for job, log, p in running:
        try:
            code = p.wait(max(0.1, end - time.time()))
        except subprocess.TimeoutExpired:
            code = "timeout"
        try:
            os.killpg(p.pid, 9)
        except ProcessLookupError:
            pass
        lines = log.read_text(errors="replace").splitlines()
        noisy = ("gamescope", "XKEYBOARD", "Warning:", "Using 0", "xkbcomp", "keycodes", "(EE)", "NVVM", "xwayland", "| INFO |",
                 "CAP_SYS", "Performance will")
        print(f"== {job}: {code}")
        print("\n".join(l for l in lines if l.strip() and not any(n in l for n in noisy)))


class Screen:
    def __init__(self):
        self.x = ctypes.CDLL("libX11.so.6")
        self.t = ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x.XStringToKeysym.restype = ctypes.c_ulong
        self.d = ctypes.c_void_p(self.x.XOpenDisplay(None))

    def window(self, w, h):
        """The app's window: the top one that fills the screen."""
        root = ctypes.c_ulong(self.x.XDefaultRootWindow(self.d))
        r, parent, n = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
        kids = ctypes.POINTER(ctypes.c_ulong)()
        self.x.XQueryTree(self.d, root, ctypes.byref(r), ctypes.byref(parent), ctypes.byref(kids), ctypes.byref(n))
        best = 0
        for i in range(n.value):
            g = [ctypes.c_uint() for _ in range(4)]
            x, y = ctypes.c_int(), ctypes.c_int()
            self.x.XGetGeometry(self.d, ctypes.c_ulong(kids[i]), ctypes.byref(r), ctypes.byref(x), ctypes.byref(y),
                                *map(ctypes.byref, g))
            if os.environ.get("DEBUG"):
                print(kids[i], [v.value for v in g], flush=True)
            if g[0].value >= w * 0.9 and g[1].value >= h * 0.9:
                best = kids[i]
        return best

    def flush(self):
        self.x.XSync(self.d, 0)
        time.sleep(0.05)

    def move(self, x, y):
        self.t.XTestFakeMotionEvent(self.d, -1, int(x), int(y), 0)
        self.flush()

    def button(self, down, n=1):
        self.t.XTestFakeButtonEvent(self.d, n, int(down), 0)
        self.flush()

    def key(self, names):
        codes = [self.x.XKeysymToKeycode(self.d, ctypes.c_ulong(self.x.XStringToKeysym(n.encode()))) for n in names]
        for c in codes:
            self.t.XTestFakeKeyEvent(self.d, c, 1, 0)
            if len(codes) > 1:
                self.flush()        # a modifier must be down before its key
        for c in reversed(codes):
            self.t.XTestFakeKeyEvent(self.d, c, 0, 0)
        self.flush()

    def close(self, window):
        """WM_DELETE_WINDOW, as a title bar sends it."""
        self.x.XInternAtom.restype = ctypes.c_ulong

        class Message(ctypes.Structure):
            _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                        ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("kind", ctypes.c_ulong),
                        ("format", ctypes.c_int), ("data", ctypes.c_long * 5), ("pad", ctypes.c_long * 24)]
        atom = lambda n: self.x.XInternAtom(self.d, n, 0)  # noqa: E731
        m = Message(type=33, window=window, kind=atom(b"WM_PROTOCOLS"), format=32)
        m.data[0] = atom(b"WM_DELETE_WINDOW")
        self.x.XSendEvent(self.d, ctypes.c_ulong(window), 0, 0, ctypes.byref(m))
        self.flush()

    def type(self, text):
        for c in text:
            name = {" ": "space", ".": "period", ",": "comma", "-": "minus"}.get(c, c)
            self.key(["Shift_L", name.lower()] if c.isupper() else [name])


def inner(size, steps):
    tmp = Path(tempfile.mkdtemp(prefix="voice-shots-"))
    binaries = tmp / "bin"
    binaries.mkdir()
    for name, body in (("pw-play", 'echo "pw-play $*" >> "$FAKE_LOG"; exec sleep 6'), ("systemctl", "exit 0")):
        (binaries / name).write_text(f"#!/bin/sh\n{body}\n")
        (binaries / name).chmod(0o755)
    config = tmp / "config"
    (config / "gvoice").mkdir(parents=True)
    (config / "hypr/lua").mkdir(parents=True)
    (config / "hypr/lua/binds.lua").write_text(
        'hl.bind("SUPER + R", hl.dsp.exec_cmd("voice key"))\nhl.bind("SUPER + ALT + R", hl.dsp.exec_cmd("voice key stream"))\n'
        'hl.bind("SUPER + SHIFT + R", hl.dsp.exec_cmd("voice retype"))\nhl.bind("SUPER + C", hl.dsp.exec_cmd("voice command"))\n'
        'hl.bind("SUPER + P", hl.dsp.exec_cmd("voice rewrite Polish"))\n')
    (config / "gtk-4.0").mkdir()
    (config / "gtk-4.0/settings.ini").write_text(f"[Settings]\ngtk-icon-theme-name={os.environ.get('ICONS', 'Papirus-Dark')}\n")
    tour = os.environ.get("TOUR", "seen")
    settings = {"unknown_key": {"kept": True}, "onboarded": tour != "full",
                "microphones": ["alsa_input.usb-desk", "alsa_input.usb-gone"],
                "media": {"players": "pause", "others": "nothing", "dim_to": 20,
                          "apps": [{"match": "music player", "name": "Music player", "action": "dim", "dim_to": 30}]}}
    (config / "gvoice/settings.json").write_text(json.dumps(settings))
    if tour in ("seen", "new"):
        (config / "gvoice/app.json").write_text(json.dumps({"tour": 3 if tour == "seen" else 2}))
    (tmp / "cache").mkdir()
    fonts = Path.home() / ".cache/fontconfig"
    if fonts.is_dir():
        (tmp / "cache/fontconfig").symlink_to(fonts)
    port = str(random.randint(20000, 40000))
    env = {**os.environ, "GVOICE_PORT": port, "GVOICE_HOME": str(tmp / "share"), "XDG_CONFIG_HOME": str(config),
           "XDG_CACHE_HOME": str(tmp / "cache"), "GDK_BACKEND": "x11", "GSK_RENDERER": os.environ.get("GSK_RENDERER", "cairo"),
           "PATH": f"{binaries}:{os.environ['PATH']}", "GTK_A11Y": "none", "GDK_DEBUG": "no-portals", "GSETTINGS_BACKEND": "memory"}
    env.pop("GVOICE_SETTINGS", None)
    client = binaries / "voice"
    env.update(GVOICE_CLIENT=str(client), FAKE_LOG=str(tmp / "calls.log"))
    voice = [sys.executable, "-B", str(DEV / "fake-voice.py")]
    subprocess.run([*voice, "seed", os.environ.get("DATA", "full")], env=env, check=True)
    script = f'#!/bin/sh\nexec {" ".join(voice)} "$@"\n'

    def install(there):
        client.unlink(missing_ok=True)
        if there:
            client.write_text(script)
            client.chmod(0o755)
    install(os.environ.get("CLIENT") != "none")
    procs = []
    fake = os.environ.get("FAKE", "")
    log = open(tmp / "fake.log", "w")
    if fake != "none":
        procs.append(subprocess.Popen([sys.executable, str(DEV / "fake-daemon.py"), "--port", port, "--home", env["GVOICE_HOME"],
                                       *fake.split()], stdout=log, stderr=log))
        time.sleep(1.4)
    # A bus with no services on it, so nothing waits for a portal to start.
    (tmp / "bus.conf").write_text(
        '<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" '
        '"http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd"><busconfig><type>session</type>'
        f'<listen>unix:dir={tmp}</listen><policy context="default"><allow send_destination="*" eavesdrop="true"/>'
        '<allow eavesdrop="true"/><allow own="*"/></policy></busconfig>')
    bus = subprocess.Popen(["dbus-daemon", f"--config-file={tmp}/bus.conf", "--print-address", "--nofork"], stdout=subprocess.PIPE, text=True,
                           stderr=subprocess.DEVNULL)
    env["DBUS_SESSION_BUS_ADDRESS"] = bus.stdout.readline().strip()
    procs.append(bus)
    began = time.time()
    app = subprocess.Popen([*os.environ.get("UNDER", "").split(), str(APP)], env=env)
    procs.append(app)
    SHOTS.mkdir(exist_ok=True)
    w, h = map(int, size.split("x"))
    screen = Screen()
    screen.move(w - 2, h - 2)
    for _ in range(100):
        if screen.window(w, h) or app.poll() is not None:
            break
        time.sleep(0.1)
    print(f"window after {time.time() - began:.1f}s", flush=True)
    time.sleep(1.2)
    try:
        for line in Path(steps).read_text().splitlines():
            what, _, rest = line.strip().partition(" ")
            if not what or what.startswith("#"):
                continue
            if app.poll() is not None and what not in ("log", "settings", "wait", "notes", "calls", "voice"):
                sys.exit(f"the app exited with {app.returncode} before: {line}")
            a = rest.split()
            if what == "page":
                subprocess.run(["gapplication", "action", "dk.marcusbandit.Voice", "page", f"'{rest}'"], env=env, check=True)
                time.sleep(0.9)
            elif what == "action":
                subprocess.run(["gapplication", "action", "dk.marcusbandit.Voice", rest], env=env, check=True)
                time.sleep(0.6)
            elif what == "move":
                screen.move(*a)
                time.sleep(0.2)
            elif what in ("click", "press"):
                screen.move(*a)
                screen.button(True)
                if what == "click":
                    screen.button(False)
                time.sleep(0.5)
            elif what == "release":
                screen.button(False)
                time.sleep(0.4)
            elif what == "drag":
                x, y, x2, y2 = map(float, a)
                screen.move(x, y)
                screen.button(True)
                for i in range(1, 13):
                    screen.move(x + (x2 - x) * i / 12, y + (y2 - y) * i / 12)
                time.sleep(0.2)
                screen.button(False)
                time.sleep(0.6)
            elif what == "wheel":
                for _ in range(abs(int(rest))):
                    screen.button(True, 5 if int(rest) > 0 else 4)
                    screen.button(False, 5 if int(rest) > 0 else 4)
                time.sleep(0.8)
            elif what == "key":
                screen.key(a)
                time.sleep(0.3)
            elif what == "type":
                screen.type(rest)
                time.sleep(0.3)
            elif what == "wait":
                time.sleep(float(rest))
            elif what == "settings":
                print((config / "gvoice/settings.json").read_text())
                print((config / "gvoice/app.json").read_text())
            elif what == "voice":
                subprocess.run([*voice, *a], env=env, stdout=subprocess.DEVNULL, stdin=subprocess.DEVNULL, check=True)
            elif what == "client":
                install(rest == "on")
            elif what == "close":
                screen.close(screen.window(w, h))
                time.sleep(0.5)
            elif what == "notes":
                for note in sorted((tmp / "share/scratchpad").glob("*.md")):
                    print(repr(note.read_text()))
            elif what == "calls":
                calls = tmp / "calls.log"
                print(calls.read_text().replace(str(tmp), "TMP") if calls.exists() else "no calls")
            elif what == "log":
                print("\n".join(l for l in (tmp / "fake.log").read_text().splitlines() if "/status" not in l and "/api/media " not in l))
            elif what == "shot":
                out = SHOTS / f"{rest}.png"
                for _ in range(20):
                    window = screen.window(w, h)
                    if not window:
                        time.sleep(0.5)
                        continue
                    subprocess.run(["import", "-silent", "-window", str(window), str(out)], timeout=15,
                                   stderr=subprocess.DEVNULL)
                    seen = subprocess.run(["magick", str(out), "-format", "%[fx:maxima]", "info:"], capture_output=True, text=True)
                    if seen.stdout and float(seen.stdout) > 0.3:
                        break
                    time.sleep(0.3)
                else:
                    print(f"{rest}: still black")
            else:
                sys.exit(f"unknown step: {line}")
    finally:
        if app.poll() is None:
            used = Path(f"/proc/{app.pid}/stat").read_text().rsplit(")", 1)[1].split()
            print(f"the app used {(int(used[11]) + int(used[12])) / 100:.1f}s of CPU in {time.time() - began:.0f}s")
        for p in reversed(procs):
            p.terminate()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1] == "all":
        together(sys.argv[2:])
    else:
        {"run": outer, "inner": inner}[sys.argv[1]](sys.argv[2], sys.argv[3])
