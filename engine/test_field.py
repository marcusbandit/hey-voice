#!/usr/bin/env python3
"""Reading the focused text box, checked against fakes. ./check runs this.

No real window is read: the D-Bus peer, the accessibility tree, screenmap and
the clipboard are all stand-ins with invented text.
"""
import atexit
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import field

failed = total = 0


def expect(name, got, want):
    global failed, total
    total += 1
    if got != want:
        failed += 1
        print(f"FAIL {name}\n  expected: {want!r}\n  got:      {got!r}")


field.listen = lambda: None  # no background thread on a real bus


# ---- the wire format -------------------------------------------------------

rule = ([1 << 12, 0], 1, {"tag": "p"}, 1, [79, 61], 2, ["org.a11y.atspi.Text"], 1, False)
w = field._Writer()
w.put("y", 7)
w.put("(aiia{ss}iaiiasib)", rule)
w.put("u", 3)
w.put("v", ("as", ["Alex", "Example"]))
r = field._Reader(bytes(w.b))
expect("marshal round trip", (r.get("y"), r.get("(aiia{ss}iaiiasib)"), r.get("u"), r.get("v")),
       (7, rule, 3, ["Alex", "Example"]))
expect("signature split", field.split_signature("a{sv}(so)ias"), ["a{sv}", "(so)", "i", "as"])


# ---- a fake D-Bus peer, to test the client's wire and its deadlines ---------

def serve_dbus(path, delays):
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(4)

    def handle(conn):
        buf = bytearray()
        while b"BEGIN\r\n" not in buf:
            chunk = conn.recv(4096)
            if not chunk:
                return
            buf += chunk
            if b"AUTH" in buf and b"OK" not in buf and buf.endswith(b"\r\n"):
                conn.sendall(b"OK 0123456789abcdef\r\n")
                buf += b"OK"
        buf = bytearray(buf.split(b"BEGIN\r\n", 1)[1])
        serial = 100
        while True:
            while len(buf) < 16:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf += chunk
            body_len, msg_serial, fields_len = struct.unpack_from("<III", buf, 4)
            head_end = field._align(16 + fields_len, 8)
            while len(buf) < head_end + body_len:
                buf += conn.recv(4096)
            msg = bytes(buf[:head_end + body_len])
            del buf[:head_end + body_len]
            fields = dict(field._Reader(msg, 12).get("a(yv)"))
            member, sig = fields.get(3), fields.get(8, "")
            rd = field._Reader(msg[head_end:])
            args = [rd.get(t) for t in field.split_signature(sig)]
            time.sleep(delays.get(member, 0))
            if member == "Hello":
                out_sig, out = "s", [":1.42"]
            elif member == "Echo":
                out_sig, out = sig, args
            else:
                out_sig, out = "", []
            body = field._Writer()
            for t, v in zip(field.split_signature(out_sig), out):
                body.put(t, v)
            serial += 1
            hf = [(5, ("u", msg_serial))] + ([(8, ("g", out_sig))] if out_sig else [])
            head = field._Writer()
            for t, v in (("y", ord("l")), ("y", 2), ("y", 0), ("y", 1), ("u", len(body.b)),
                         ("u", serial), ("a(yv)", hf)):
                head.put(t, v)
            head.pad(8)
            conn.sendall(bytes(head.b) + bytes(body.b))

    def loop():
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()


tmp = tempfile.mkdtemp(prefix="test-field-")
atexit.register(shutil.rmtree, tmp, True)
sock_path = os.path.join(tmp, "bus")
serve_dbus(sock_path, {"Slow": 0.15})
bus = field.Bus(f"unix:path={sock_path}", time.monotonic() + 2)
expect("a call comes back", bus.call("x", "/x", "x.Y", "Echo", "si", ("Kubernetes", 3)), ["Kubernetes", 3])
expect("a batch comes back in order",
       bus.batch([("x", "/x", "x.Y", "Echo", "i", (n,)) for n in range(5)], time.monotonic() + 1),
       [[0], [1], [2], [3], [4]])
t = time.monotonic()
try:
    bus.call("x", "/x", "x.Y", "Slow", deadline=time.monotonic() + 0.03)
    expect("a slow call times out", "answered", "timed out")
except field.Unknown:
    expect("a slow call times out in its budget", time.monotonic() - t < 0.06, True)
expect("the late answer is not taken for the next one",
       bus.call("x", "/x", "x.Y", "Echo", "s", ("after",), deadline=time.monotonic() + 1), ["after"])
bus.close()


# ---- a fake accessibility tree ----------------------------------------------

E, F, RO, SH = field.S_EDITABLE, field.S_FOCUSED, field.S_READ_ONLY, field.S_SHOWING
APP = ":1.9"


def bits(*names):
    v = 0
    for n in names:
        v |= 1 << n
    return [v & 0xFFFFFFFF, v >> 32]


class FakeBus:
    """Answers AT-SPI calls from a dict of path -> node."""

    def __init__(self, nodes, collection=True, delay=0.0):
        self.nodes, self.collection, self.delay = nodes, collection, delay
        self.calls = []

    def call(self, dest, path, iface, member, sig="", args=(), deadline=None):
        out = self.batch([(dest, path, iface, member, sig, args)], deadline)[0]
        if isinstance(out, Exception):
            raise out
        return out

    def batch(self, calls, deadline=None):
        time.sleep(self.delay)
        if deadline and time.monotonic() > deadline:
            raise field.Unknown("timed out")
        return [self.answer(*c) for c in calls]

    def answer(self, dest, path, iface, member, sig, args):
        self.calls.append((path, member))
        n = self.nodes.get(path)
        if n is None:
            return field.DBusError("org.freedesktop.DBus.Error.UnknownObject")
        if member == "GetMatches":
            if not self.collection:
                return field.DBusError("org.freedesktop.DBus.Error.UnknownMethod")
            want = args[0][0][0]
            return [[(APP, p) for p, m in self.nodes.items() if m.get("states", [0])[0] & want == want]]
        if member == "GetRole":
            return [n.get("role", 0)]
        if member == "GetState":
            return [n.get("states", [0, 0])]
        if member == "GetChildren":
            return [[(APP, c) for c in n.get("children", [])]]
        if "text" not in n:
            return field.DBusError("org.freedesktop.DBus.Error.UnknownMethod")
        if member == "GetText":
            return [n["text"]]
        if member == "Get" and args[1] == "CaretOffset":
            return [n.get("caret", -1)]
        if member == "GetSelection":
            return list(n.get("sel", (-1, -1)))
        return field.DBusError("org.freedesktop.DBus.Error.UnknownMethod")


def fresh():
    field._seen.clear()
    field._last_focus.clear()


O = field.OBJ
# A Chromium rich text box: two paragraphs, caret and selection in the second.
CHROMIUM = {
    field.ROOT: {"role": 75, "children": ["/w"]},
    "/w": {"role": 69, "states": bits(SH), "children": ["/entry"]},
    "/entry": {"role": 79, "states": bits(E, F, SH), "text": O + O, "caret": 1, "sel": (1, 2),
               "children": ["/p1", "/p2"]},
    "/p1": {"role": 73, "states": bits(E, SH), "text": "Alex Example said hi."},
    "/p2": {"role": 73, "states": bits(E, SH), "text": "Kubernetes is up", "caret": 10, "sel": (0, 10)},
}
fresh()
fb = FakeBus(CHROMIUM)
f = field._read_atspi(fb, (APP, "/entry"), time.monotonic() + 1, "chromium", 1, time.monotonic())
expect("paragraphs are joined by a line break", f.text, "Alex Example said hi.\nKubernetes is up")
expect("the caret is followed into the paragraph", f.before, "Alex Example said hi.\nKubernetes")
expect("the selection is followed into the paragraph", f.selected, "Kubernetes")
expect("a rich text box is editable", (f.role, f.editable, f.source), ("entry", True, "atspi"))
fb.calls.clear()
field._read_atspi(fb, (APP, "/entry"), time.monotonic() + 1, "chromium", 1, time.monotonic())
expect("the second read asks for everything in one go",
       sorted({m for _p, m in fb.calls}), ["Get", "GetChildren", "GetSelection", "GetState", "GetText"])

# Chromium counts the words beside a list, and the "1. " of an item, as children too.
LISTED = {
    field.ROOT: {"role": 75, "children": ["/entry"]},
    "/entry": {"role": 79, "states": bits(E, F, SH), "text": "Two things:" + O, "caret": 11, "children": ["/w", "/l"]},
    "/w": {"role": 116, "states": bits(SH), "text": "Two things:"},
    "/l": {"role": 31, "states": bits(SH), "text": O, "caret": 0, "children": ["/i"]},
    "/i": {"role": 32, "states": bits(SH), "text": "1. " + O, "caret": 3, "children": ["/m", "/p"]},
    "/m": {"role": 116, "states": bits(SH), "text": "1. "},
    "/p": {"role": 73, "states": bits(SH), "text": "Milk.", "caret": 5},
}
fresh()
f = field._read_atspi(FakeBus(LISTED), (APP, "/entry"), time.monotonic() + 1, "chromium", 1, time.monotonic())
expect("a list is read down to its items, the caret too", (f.text, f.before), ("Two things:\n1. \nMilk.",) * 2)

# Passwords, by role number: Chromium and GTK 4 alike.
SECRETS = {
    field.ROOT: {"role": 75, "children": ["/form"]},
    "/pw": {"role": 40, "states": bits(E, F, SH), "text": "invented-secret", "caret": 3},
    "/dots": {"role": 61, "states": bits(E, SH), "text": "●●●●●●", "caret": 6},
    "/form": {"role": 87, "states": bits(E, SH), "text": "Name " + O, "caret": 0, "children": ["/pw"]},
    "/page": {"role": 95, "states": bits(F, SH), "text": "A page about Alex Example."},
}
fresh()
fb = FakeBus(SECRETS)
f = field._read_atspi(fb, (APP, "/pw"), time.monotonic() + 1)
expect("a password field is flagged and not read", (f.secret, f.text, f.caret), (True, None, None))
expect("a password field's text is never asked for", ("/pw", "GetText") in fb.calls, False)
f = field._read_atspi(fb, (APP, "/dots"), time.monotonic() + 1)
expect("a field of bullets counts as a password", (f.secret, f.text), (True, None))
fb.calls.clear()
f = field._read_atspi(fb, (APP, "/form"), time.monotonic() + 1)
expect("a password inside a form is left out", (f.text, ("/pw", "GetText") in fb.calls), ("Name ", False))
f = field._read_atspi(fb, (APP, "/page"), time.monotonic() + 1)
expect("a focused page is not a text box and its text is not read", (f.editable, f.text), (False, None))

# focused(): Collection, then the walk, then screenmap.
field._apps.update(at=time.monotonic(), list=[(APP, 4242)])
field._conn["a11y"] = None


def use(fake):
    field.a11y_bus = lambda deadline: fake


fresh()
use(FakeBus(CHROMIUM))
f = field.focused({"class": "Chromium", "pid": 4242})
expect("focused() finds the box through Collection", (f.known, f.app, f.item, f.caret),
       (True, "chromium", f"atspi:{APP}/entry", len("Alex Example said hi.\nKubernetes")))
expect("the item remembered for next time", field._last_focus.get(APP), (APP, "/entry"))

QT = {
    field.ROOT: {"role": 75, "children": ["/w"]},
    "/w": {"role": 69, "states": bits(SH), "children": ["/hidden", "/box"]},
    "/hidden": {"role": 39, "states": bits(), "children": ["/ghost"]},
    "/ghost": {"role": 61, "states": bits(E, F), "text": "not shown"},
    "/box": {"role": 61, "states": bits(E, F, SH), "text": "Alex Example", "caret": 4},
}
fresh()
use(FakeBus(QT, collection=False))
f = field.focused({"class": "qml", "pid": 4242})
expect("without Collection the walk finds the box, and skips what is hidden",
       (f.item, f.before), (f"atspi:{APP}/box", "Alex"))

fresh()
field._last_focus[APP] = (APP, "/box")
fb = FakeBus(QT)
use(fb)
f = field.focused({"class": "qml", "pid": 4242})
expect("a focus event's item is used without a search", (f.item, ("/", "GetMatches") in fb.calls),
       (f"atspi:{APP}/box", False))

fresh()
use(FakeBus(CHROMIUM, delay=0.03))
t = time.monotonic()
f = field.focused({"class": "Chromium", "pid": 4242}, budget=0.05)
expect("a slow app gives unknown inside the budget", (f.known, time.monotonic() - t < 0.08), (False, True))


# ---- screenmap, faked on a socket -------------------------------------------

sm_path = os.path.join(tmp, "screenmap.sock")
os.environ["SCREENMAP_SOCKET"] = sm_path
SM = {"window": {"id": 3, "class": "Discord", "focused": True},
      "nodes": [{"id": 3, "role": "frame", "states": ["focused"]},
                {"id": 7, "parent": 3, "role": "entry", "states": ["editable", "focused"],
                 "text": O, "children": [8]},
                {"id": 8, "parent": 7, "role": "paragraph", "states": ["editable"],
                 "text": "Kubernetes is up"},
                {"id": 9, "parent": 3, "role": "password", "states": ["editable"], "secret": True}],
      "shown": "Alex Example\nKubernetes is up\nSend"}


def serve_screenmap():
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sm_path)
    srv.listen(8)

    def handle(conn):
        with conn:
            buf = b""
            while b"\n" not in buf:
                buf += conn.recv(4096)
            req = json.loads(buf)
            win = dict(SM["window"], nodes=SM["nodes"])
            if req["op"] == "tree":
                ans = {"ok": True, "windows": [win]}
            elif req["op"] == "item":
                ans = {"ok": True, "item": {"id": req["id"], "window": 3}}
            elif req["op"] == "text":
                ans = {"ok": True, "text": SM["shown"]}
            else:
                ans = {"ok": False, "error": "no"}
            conn.sendall(json.dumps(ans).encode() + b"\n")

    def loop():
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=handle, args=(conn,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()


serve_screenmap()
fresh()
use(FakeBus({field.ROOT: {"role": 75, "children": []}}, collection=False))
f = field.focused({"class": "discord", "pid": 4242})
expect("screenmap gives the text when AT-SPI cannot find the focus",
       (f.source, f.item, f.text, f.caret, f.editable), ("screenmap", "screenmap:7", "Kubernetes is up", None, True))
f = field.read("screenmap:9")
expect("a screenmap password is not read", (f.secret, f.text), (True, None))
f = field.focused({"class": "kitty", "pid": 4242})
expect("screenmap's focused window must be the one asked about", f.known, False)
f = field.read("screenmap:8")
expect("read() finds a screenmap item again", f.text, "Kubernetes is up")

fresh()
use(FakeBus(CHROMIUM))
f = field.read(f"atspi:{APP}/entry")
expect("read() reads an AT-SPI item again", f.text, "Alex Example said hi.\nKubernetes is up")
expect("read() of a gone item is unknown", field.read(f"atspi:{APP}/nothing").known, False)

expect("repr never shows the text", "Kubernetes" in repr(f) or "Alex" in repr(f), False)
expect("repr shows the length", "38 chars" in repr(f), True)


# ---- selection --------------------------------------------------------------

real_run = subprocess.run


def primary(text):
    def run(cmd, **kw):
        if cmd[:2] == ["wl-paste", "--primary"]:
            return subprocess.CompletedProcess(cmd, 0, text.encode(), b"")
        return real_run(cmd, **kw)
    field.subprocess.run = run


fresh()
use(FakeBus(CHROMIUM))
s = field.selection({"class": "Chromium", "pid": 4242})
expect("AT-SPI's selection comes first", (s.text, s.source), ("Kubernetes", "atspi"))

NOSEL = {field.ROOT: {"role": 75, "children": []},
         "/page": {"role": 95, "states": bits(F, SH), "text": "x"}}
fresh()
use(FakeBus(NOSEL))
SM["window"] = {"id": 3, "class": "Zen", "focused": True}
primary("Kubernetes  is\nup")
s = field.selection({"class": "zen", "pid": 4242})
expect("the primary selection counts when it is on screen in the focused window",
       (s.text, s.source), ("Kubernetes  is\nup", "primary"))
primary("Something copied elsewhere")
s = field.selection({"class": "zen", "pid": 4242})
expect("a stale primary selection gives nothing", (s.text, s.source), (None, None))
fresh()
use(FakeBus(SECRETS))
field._last_focus[APP] = (APP, "/pw")
primary("Kubernetes")
s = field.selection({"class": "zen", "pid": 4242})
expect("nothing comes out of a password field", (s.text, s.reason), (None, "password field"))
field.subprocess.run = real_run


# ---- fit ---------------------------------------------------------------------

NAMES = {"Kubernetes", "Hyprland", "Alex"}
cases = [
    ("unknown before is left alone", "Hello there", None, "Hello there"),
    ("empty before is left alone", "Hello there", "", "Hello there"),
    ("after a sentence the capital stays", "Then we left", "We met.", " Then we left"),
    ("after a sentence and a space", "Then we left", "We met. ", "Then we left"),
    ("after a question mark", "Yes", "Ready?", " Yes"),
    ("after a quoted sentence", "Then", 'She said "go."', " Then"),
    ("mid-sentence goes lower case", "The cluster is up", "I think", " the cluster is up"),
    ("mid-sentence after a space", "The cluster", "I think ", "the cluster"),
    ("after a comma", "And then", "We met,", " and then"),
    ("I stays", "I agree", "Honestly", " I agree"),
    ("I'm stays", "I'm in", "Fine,", " I'm in"),
    ("a vocabulary name stays", "Kubernetes runs it", "We think", " Kubernetes runs it"),
    ("a possessive name stays", "Alex's idea", "It was", " Alex's idea"),
    ("an acronym stays", "API calls fail", "The", " API calls fail"),
    ("an inner capital stays", "GitHub is down", "Sadly", " GitHub is down"),
    ("a word with a digit stays", "MP3 files", "Some", " MP3 files"),
    ("after a new line nothing changes", "Next item", "First line\n", "Next item"),
    ("after a dash list marker", "Buy milk", "- ", "Buy milk"),
    ("after a numbered list marker", "Buy milk", "Shopping\n2. ", "Buy milk"),
    ("punctuation never gets a space", ", and more", "Apples", ", and more"),
    ("a full stop sticks to the word", ".", "Done", "."),
    ("after an opening bracket no space", "Like this", "We met (", "like this"),
    ("a bracket alone is a start", "Like this", "(", "Like this"),
    ("after a colon the capital stays", "Kubernetes and more", "Note:", " Kubernetes and more"),
    ("after a colon a plain word keeps its capital", "Then", "Note:", " Then"),
    ("leading space in the text is not doubled", " Hello", "Well ", "hello"),
]
for name, text, before, want in cases:
    expect(f"fit: {name}", field.fit(text, before, NAMES), want)

import voicerules
real = voicerules.vocabulary
voicerules.vocabulary = lambda: (["The Example in Shadow", "Alex"], [])
expect("the first word of a title is not a name", field.fit("The box.", "I think that"), " the box.")
expect("the rest of a title still is", field.fit("Shadow is on.", "I think that"), " Shadow is on.")
voicerules.vocabulary = real

print(f"field: {total - failed}/{total} passed" if not failed else f"field: {failed} failed, {total - failed} passed")
sys.exit(1 if failed else 0)
