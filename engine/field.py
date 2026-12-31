"""The text box that has the keyboard: which app, which item, its text, caret and selection.

Called by the daemon from worker threads. Standard library only. Every public
function finishes inside its budget and answers "unknown" rather than raising.

Two sources:

  AT-SPI     Asked directly over D-Bus (a small client below, so no gi in the
             daemon). Knows the caret and the selection. Used for every app whose
             accessibility root offers the Collection interface: GTK, Qt,
             Chromium and Electron.
  screenmap  The live map at $XDG_RUNTIME_DIR/screenmap.sock. Knows the focused
             item and its text but not the caret. Used when AT-SPI cannot find
             the focus, such as AccessKit apps.

Field contents are the user's private text: never log them. Field.__repr__
shows only lengths for that reason.
"""

import glob
import json
import os
import re
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass

import desktop

BUDGET = 0.05          # seconds for one focused() or read()
MAX_TEXT = 200_000     # characters; longer fields are not worth the wait
OBJ = "\ufffc"         # stands for an embedded child in AT-SPI text

ROOT = "/org/a11y/atspi/accessible/root"
REGISTRY = "org.a11y.atspi.Registry"
I_ACC = "org.a11y.atspi.Accessible"
I_TEXT = "org.a11y.atspi.Text"
I_COLL = "org.a11y.atspi.Collection"
I_PROPS = "org.freedesktop.DBus.Properties"

# AT-SPI state bits (AtspiStateType)
S_EDITABLE, S_FOCUSED, S_SHOWING, S_READ_ONLY = 7, 12, 25, 43
SECRET_ROLES = {"password text", "password"}
ROLE_PASSWORD_TEXT = 40
# AtspiRole by number. Asked by number because AccessKit has no GetRoleName
# and GTK 4 gives a password field the name "text box".
ROLES = (
    "invalid|accelerator label|alert|animation|arrow|calendar|canvas|check box|check menu item|"
    "color chooser|column header|combo box|date editor|desktop icon|desktop frame|dial|dialog|d"
    "irectory pane|drawing area|file chooser|filler|focus traversable|font chooser|frame|glass "
    "pane|html container|icon|image|internal frame|label|layered pane|list|list item|menu|menu "
    "bar|menu item|option pane|page tab|page tab list|panel|password text|popup menu|progress b"
    "ar|push button|radio button|radio menu item|root pane|row header|scroll bar|scroll pane|se"
    "parator|slider|spin button|split pane|status bar|table|table cell|table column header|tabl"
    "e row header|tearoff menu item|terminal|text|toggle button|tool bar|tool tip|tree|tree tab"
    "le|unknown|viewport|window|extended|header|footer|paragraph|ruler|application|autocomplete"
    "|editbar|embedded|entry|chart|caption|document frame|heading|page|section|redundant object"
    "|form|link|input method window|table row|tree item|document spreadsheet|document presentat"
    "ion|document text|document web|document email|comment|list box|grouping|image map|notifica"
    "tion|info bar|level bar|title bar|block quote|audio|video|definition|article|landmark|log|"
    "marquee|math|rating|timer|static|math fraction|math root|subscript|superscript|description"
    " list|description term|description value|footnote|content deletion|content insertion|mark|"
    "suggestion|push button menu"
).split("|")
BULLETS = re.compile(r"[●•∗*·]+")
BLOCK_ROLES = {"paragraph", "heading", "section", "list item", "list", "block quote",
               "table", "table row", "article", "form", "panel", "code"}


def log(*a):
    """Replaced by the daemon with its own logger. Never pass field text."""


class Unknown(Exception):
    pass


# ---- the field -------------------------------------------------------------

@dataclass
class Field:
    known: bool = False
    app: str = None          # window class, lowercase
    pid: int = None
    item: str = None         # "atspi:<bus><path>" or "screenmap:<id>"; give it to read()
    role: str = None
    editable: bool = None
    text: str = None
    caret: int = None
    selection: tuple = None  # (start, end) into text, start < end
    secret: bool = False
    source: str = "unknown"  # "atspi", "screenmap" or "unknown"
    reason: str = ""
    ms: float = 0.0

    @property
    def before(self):
        """Text before the caret, or None if either is unknown."""
        if self.text is None or self.caret is None:
            return None
        return self.text[:self.caret]

    @property
    def selected(self):
        if self.text is None or not self.selection:
            return None
        a, b = self.selection
        return self.text[a:b] or None

    def __repr__(self):
        text = "none" if self.text is None else f"{len(self.text)} chars"
        return (f"Field(known={self.known}, app={self.app!r}, item={self.item!r}, "
                f"role={self.role!r}, editable={self.editable}, text={text}, "
                f"caret={self.caret}, selection={self.selection}, secret={self.secret}, "
                f"source={self.source!r}, reason={self.reason!r}, ms={self.ms:.1f})")


@dataclass
class Selection:
    text: str = None
    source: str = None       # "atspi", "primary" or None
    item: str = None
    reason: str = ""

    def __repr__(self):
        n = "none" if self.text is None else f"{len(self.text)} chars"
        return f"Selection(text={n}, source={self.source!r}, item={self.item!r}, reason={self.reason!r})"


def unknown(reason, t0=None, **kw):
    ms = (time.monotonic() - t0) * 1000 if t0 else 0.0
    return Field(known=False, reason=reason, ms=ms, **kw)


# ---- a small D-Bus client --------------------------------------------------

def _align(n, a):
    return (n + a - 1) // a * a


_ALIGN = {"y": 1, "b": 4, "n": 2, "q": 2, "i": 4, "u": 4, "x": 8, "t": 8, "d": 8,
          "h": 4, "s": 4, "o": 4, "g": 1, "a": 4, "(": 8, "{": 8, "v": 1}
_FMT = {"y": "B", "b": "I", "n": "h", "q": "H", "i": "i", "u": "I", "x": "q",
        "t": "Q", "d": "d", "h": "I"}


def _type_end(sig, i):
    c = sig[i]
    if c == "a":
        return _type_end(sig, i + 1)
    if c in "({":
        depth = 0
        for j in range(i, len(sig)):
            if sig[j] in "({":
                depth += 1
            elif sig[j] in ")}":
                depth -= 1
                if depth == 0:
                    return j + 1
        raise ValueError(f"bad signature {sig!r}")
    return i + 1


def split_signature(sig):
    out, i = [], 0
    while i < len(sig):
        j = _type_end(sig, i)
        out.append(sig[i:j])
        i = j
    return out


class _Writer:
    def __init__(self):
        self.b = bytearray()

    def pad(self, a):
        self.b.extend(b"\0" * (_align(len(self.b), a) - len(self.b)))

    def put(self, t, v):
        c = t[0]
        self.pad(_ALIGN[c])
        if c in _FMT:
            self.b.extend(struct.pack("<" + _FMT[c], v if c == "d" else int(v)))
        elif c in "so":
            e = v.encode()
            self.b.extend(struct.pack("<I", len(e)) + e + b"\0")
        elif c == "g":
            e = v.encode()
            self.b.extend(bytes([len(e)]) + e + b"\0")
        elif c == "a":
            inner = t[1:]
            at = len(self.b)
            self.b.extend(b"\0\0\0\0")
            self.pad(_ALIGN[inner[0]])
            start = len(self.b)
            for item in (v.items() if inner[0] == "{" else v):
                self.put(inner, item)
            struct.pack_into("<I", self.b, at, len(self.b) - start)
        elif c in "({":
            for sub, x in zip(split_signature(t[1:-1]), v):
                self.put(sub, x)
        elif c == "v":
            sig, x = v
            self.put("g", sig)
            self.put(sig, x)
        else:
            raise ValueError(f"cannot write {t!r}")


class _Reader:
    def __init__(self, b, pos=0):
        self.b, self.p = b, pos

    def get(self, t):
        c = t[0]
        self.p = _align(self.p, _ALIGN[c])
        if c in _FMT:
            f = "<" + _FMT[c]
            v = struct.unpack_from(f, self.b, self.p)[0]
            self.p += struct.calcsize(f)
            return bool(v) if c == "b" else v
        if c in "so":
            n = struct.unpack_from("<I", self.b, self.p)[0]
            v = bytes(self.b[self.p + 4:self.p + 4 + n]).decode("utf-8", "replace")
            self.p += 4 + n + 1
            return v
        if c == "g":
            n = self.b[self.p]
            v = bytes(self.b[self.p + 1:self.p + 1 + n]).decode()
            self.p += n + 2
            return v
        if c == "a":
            n = struct.unpack_from("<I", self.b, self.p)[0]
            self.p += 4
            inner = t[1:]
            self.p = _align(self.p, _ALIGN[inner[0]])
            end, out = self.p + n, []
            while self.p < end:
                out.append(self.get(inner))
            return dict(out) if inner[0] == "{" else out
        if c in "({":
            return tuple(self.get(sub) for sub in split_signature(t[1:-1]))
        if c == "v":
            return self.get(self.get("g"))
        raise ValueError(f"cannot read {t!r}")


def _unix_path(address):
    for part in address.split(";"):
        kind, _, rest = part.partition(":")
        if kind != "unix":
            continue
        keys = dict(kv.split("=", 1) for kv in rest.split(",") if "=" in kv)
        if "path" in keys:
            return keys["path"]
        if "abstract" in keys:
            return "\0" + keys["abstract"]
    raise Unknown(f"no unix address in {address.split(',')[0]!r}")


class DBusError(Exception):
    pass


class Bus:
    """One connection, shared by threads. Calls take a deadline (time.monotonic)."""

    def __init__(self, address, deadline):
        self.lock = threading.Lock()
        self.serial = 0
        self.buf = bytearray()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._timeout(deadline)
        try:
            self.sock.connect(_unix_path(address))
            self.sock.sendall(b"\0AUTH EXTERNAL " + str(os.getuid()).encode().hex().encode() + b"\r\n")
            line = self._line(deadline)
            if not line.startswith(b"OK"):
                raise Unknown("D-Bus refused the login")
            self.sock.sendall(b"BEGIN\r\n")
            self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                      "Hello", deadline=deadline)
        except BaseException:
            self.sock.close()
            raise

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def _timeout(self, deadline):
        left = deadline - time.monotonic()
        if left <= 0:
            raise Unknown("timed out")
        self.sock.settimeout(left)

    def _recv(self, deadline):
        self._timeout(deadline)
        try:
            chunk = self.sock.recv(1 << 16)
        except socket.timeout:
            raise Unknown("timed out") from None
        if not chunk:
            raise ConnectionError("D-Bus closed the connection")
        self.buf.extend(chunk)

    def _line(self, deadline):
        while b"\r\n" not in self.buf:
            self._recv(deadline)
        line, _, rest = bytes(self.buf).partition(b"\r\n")
        self.buf = bytearray(rest)
        return line

    def _message(self, deadline):
        while len(self.buf) < 16:
            self._recv(deadline)
        if self.buf[0] != ord("l"):
            raise ConnectionError("big-endian D-Bus message")
        body_len, _, fields_len = struct.unpack_from("<III", self.buf, 4)
        head_end = _align(16 + fields_len, 8)
        total = head_end + body_len
        while len(self.buf) < total:
            self._recv(deadline)
        msg = bytes(self.buf[:total])
        del self.buf[:total]
        fields = dict(_Reader(msg, 12).get("a(yv)"))
        return msg[1], fields, msg[head_end:]

    def call(self, dest, path, iface, member, sig="", args=(), deadline=None):
        out = self.batch([(dest, path, iface, member, sig, args)], deadline)[0]
        if isinstance(out, Exception):
            raise out
        return out

    def batch(self, calls, deadline=None):
        """Send every call at once, then collect the answers in order.

        A busy app answers a queue of calls in one go, where one call at a time
        pays its main loop's wake-up every time. Each answer is a list of
        values, or a DBusError.
        """
        deadline = deadline or time.monotonic() + BUDGET
        left = deadline - time.monotonic()
        if left <= 0 or not self.lock.acquire(timeout=left):
            raise Unknown("timed out")
        try:
            wire, want = bytearray(), {}
            for i, (dest, path, iface, member, sig, args) in enumerate(calls):
                self.serial += 1
                want[self.serial] = i
                body = _Writer()
                for t, v in zip(split_signature(sig), args):
                    body.put(t, v)
                fields = [(1, ("o", path)), (3, ("s", member)), (6, ("s", dest))]
                if iface:
                    fields.append((2, ("s", iface)))
                if sig:
                    fields.append((8, ("g", sig)))
                head = _Writer()
                for t, v in (("y", ord("l")), ("y", 1), ("y", 0), ("y", 1),
                             ("u", len(body.b)), ("u", self.serial), ("a(yv)", fields)):
                    head.put(t, v)
                head.pad(8)
                wire += head.b + body.b
            self._timeout(deadline)
            self.sock.sendall(bytes(wire))
            results = [None] * len(calls)
            while want:
                kind, f, data = self._message(deadline)
                i = want.pop(f.get(5), None)
                if i is None or kind not in (2, 3):
                    continue  # a signal, or the late answer to a call that timed out
                r = _Reader(data)
                out = [r.get(t) for t in split_signature(f.get(8, ""))]
                results[i] = DBusError(f.get(4, "error")) if kind == 3 else out
            return results
        finally:
            self.lock.release()


# ---- connections, kept between calls ---------------------------------------

_conn = {"a11y": None, "address": None}
_conn_lock = threading.Lock()


def _session_address():
    addr = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    if addr:
        return addr
    return f"unix:path={os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')}/bus"


def a11y_bus(deadline):
    bus = _conn["a11y"]
    if bus:
        return bus
    left = deadline - time.monotonic()
    if left <= 0 or not _conn_lock.acquire(timeout=left):
        raise Unknown("timed out")
    try:
        if _conn["a11y"]:
            return _conn["a11y"]
        address = os.environ.get("AT_SPI_BUS_ADDRESS") or _conn["address"]
        if not address:
            session = Bus(_session_address(), deadline)
            try:
                address = session.call("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus",
                                       "GetAddress", deadline=deadline)[0]
            finally:
                session.close()
            _conn["address"] = address
        _conn["a11y"] = Bus(address, deadline)
        return _conn["a11y"]
    finally:
        _conn_lock.release()


def _drop_bus(bus):
    with _conn_lock:
        if _conn["a11y"] is bus:
            _conn["a11y"] = None
            _conn["address"] = None
    bus.close()


# ---- the desktop and screenmap ------------------------------------------------

def _runtime():
    return os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")


def _unix_request(path, payload, deadline, line=False):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        left = deadline - time.monotonic()
        if left <= 0:
            raise Unknown("timed out")
        s.settimeout(left)
        try:
            s.connect(path)
            s.sendall(payload)
            buf = bytearray()
            while True:
                if line and b"\n" in buf:
                    break
                s.settimeout(max(0.001, deadline - time.monotonic()))
                chunk = s.recv(1 << 16)
                if not chunk:
                    break
                buf.extend(chunk)
        except socket.timeout:
            raise Unknown("timed out") from None
    return bytes(buf)


def active_window(deadline):
    try:
        return desktop.ask(deadline)
    except desktop.Unreachable as e:
        raise Unknown(str(e)) from None


def screenmap(request, deadline):
    path = os.environ.get("SCREENMAP_SOCKET") or os.path.join(_runtime(), "screenmap.sock")
    if not os.path.exists(path):
        raise Unknown("screenmap is not running")
    answer = json.loads(_unix_request(path, json.dumps(request).encode() + b"\n",
                                      deadline, line=True).split(b"\n", 1)[0] or b"{}")
    if not answer.get("ok"):
        raise Unknown("screenmap said no")
    return answer


# ---- finding the app and its focus over AT-SPI -----------------------------

_apps = {"at": 0.0, "list": []}  # [(bus name, pid)], refreshed when a pid is missing


def _ppid(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def _related(app_pid, window_pid):
    """Is the accessibility process the window's process, or one of its children?"""
    p, hops = app_pid, 0
    while p > 1 and hops < 6:
        if p == window_pid:
            return True
        p, hops = _ppid(p), hops + 1
    return False


def _app_list(bus, deadline):
    children = bus.call(REGISTRY, ROOT, I_ACC, "GetChildren", deadline=deadline)[0]
    names = [name for name, _path in children]
    pids = bus.batch([("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                       "GetConnectionUnixProcessID", "s", (name,)) for name in names], deadline)
    out = [(name, pid[0]) for name, pid in zip(names, pids) if not isinstance(pid, Exception)]
    _apps["list"], _apps["at"] = out, time.monotonic()
    return out


def app_for_pid(bus, pid, deadline):
    for fresh in (False, True):
        apps = _apps["list"]
        if fresh or not apps or time.monotonic() - _apps["at"] > 300:
            apps = _app_list(bus, deadline)
        exact = [n for n, p in apps if p == pid]
        if exact:
            return exact[0]
        near = [n for n, p in apps if _related(p, pid)]
        if near:
            return near[0]
        if fresh:
            break
    return None


def _focused_paths(bus, app, deadline):
    states = [1 << S_FOCUSED, 0]
    rule = (states, 1, {}, 1, [], 2, [], 1, False)  # states ALL, attributes ALL, roles ANY, interfaces ALL
    return bus.call(app, ROOT, I_COLL, "GetMatches", "(aiia{ss}iaiiasib)uib",
                    (rule, 1, 0, True), deadline=deadline)[0]


def _states_from(words):
    bits = 0
    for i, w in enumerate(words):
        bits |= w << (32 * i)
    return bits


def _text_calls(ref):
    d, p = ref
    return [(d, p, I_TEXT, "GetText", "ii", (0, -1)),
            (d, p, I_PROPS, "Get", "ss", (I_TEXT, "CaretOffset")),
            (d, p, I_TEXT, "GetSelection", "i", (0,)),
            (d, p, I_ACC, "GetChildren", "", ())]


def _ok(r, default=None):
    return default if isinstance(r, Exception) or r is None else r


# What was learned about an item last time: its role and its children. Roles
# do not change, and the children of a text box rarely do, so the next read
# can ask for everything in one batch.
_seen = {}


def _texts(bus, root, deadline, extra=(), keep_going=lambda extra: True):
    """(text, caret, selection) of one item, with embedded children spelled out,
    and the answers to `extra` calls sent in the first batch.

    Chromium puts each paragraph of a rich text box in a child and writes
    U+FFFC where it sits, and reports the caret and selection of the parent in
    those terms. Each U+FFFC is replaced by the child's own text, and an offset
    that lands on one is followed down into that child. A level of the tree
    goes in one batch, and the children seen last time go in the first. A child
    whose role is not known yet is asked its role first, so a password field
    inside a form is never read.
    """
    n = len(_text_calls(root))
    guess = [k for k in _seen.get(root, {}).get("kids", []) if _seen.get(k, {}).get("secret") is False]
    data, level, depth, extra_out = {}, [root] + guess, 0, None
    while level and depth <= 6:
        calls = [c for ref in level for c in _text_calls(ref)]
        res = bus.batch(calls + (list(extra) if depth == 0 else []), deadline)
        if depth == 0:
            extra_out = res[len(calls):]
            if not keep_going(extra_out):
                return (None, None, None), extra_out
        for k, ref in enumerate(level):
            raw, caret, sel, kids = res[n * k:n * k + n]
            if isinstance(raw, Exception):
                if ref == root:
                    raise raw
                data[ref] = ("", -1, None, [])
                continue
            raw = raw[0]
            if len(raw) >= MAX_TEXT:
                raise Unknown("field too long")
            caret = _ok(caret, [-1])[0]
            sel = _ok(sel)
            sel = tuple(sel) if sel and 0 <= sel[0] < sel[1] else None
            kids = [tuple(c) for c in _ok(kids, [[]])[0]]
            if OBJ in raw and len(kids) > raw.count(OBJ):
                # Words beside a list or a link are children too, already in the text.
                _learn_roles(bus, [c for c in kids if "secret" not in _seen.get(c, {})], deadline)
                kids = [c for c in kids if _seen.get(c, {}).get("role") != "static"]
            if not (OBJ in raw and len(kids) == raw.count(OBJ)):
                kids = []
            data[ref] = (raw, caret, sel, kids)
            if ref == root:
                _remember(root, kids=kids)
        wanted = [c for ref in level if ref in data for c in data[ref][3] if c not in data]
        _learn_roles(bus, [c for c in wanted if "secret" not in _seen.get(c, {})], deadline)
        for c in wanted:
            if _seen.get(c, {}).get("secret", True):
                data[c] = ("", -1, None, [])
        level, depth = [c for c in wanted if c not in data], depth + 1
    return _assemble(data, root), extra_out


def _learn_roles(bus, refs, deadline):
    if not refs:
        return
    res = bus.batch([(d, p, I_ACC, "GetRole", "", ()) for d, p in refs], deadline)
    for ref, number in zip(refs, res):
        if isinstance(number, Exception):
            continue
        number = number[0]
        _remember(ref, role=ROLES[number] if 0 <= number < len(ROLES) else f"role {number}",
                  secret=number == ROLE_PASSWORD_TEXT)


def _remember(ref, **kw):
    if len(_seen) > 256:
        _seen.clear()
    _seen.setdefault(ref, {}).update(kw)


def _assemble(data, ref):
    raw, caret, sel, kids = data.get(ref, ("", -1, None, []))
    if not kids:
        return raw, (caret if 0 <= caret <= len(raw) else None), sel
    parts, mapped, child, k, n = [], {}, {}, 0, 0
    for i, ch in enumerate(raw):
        mapped[i] = n
        if ch != OBJ:
            parts.append(ch)
            n += 1
            continue
        ctext, ccaret, csel = _assemble(data, kids[k])
        if _seen.get(kids[k], {}).get("role") in BLOCK_ROLES and parts and not parts[-1].endswith("\n"):
            # Chromium writes nothing between two paragraphs; the eye sees a line break.
            parts.append("\n")
            n += 1
        child[i] = (n, ctext, ccaret, csel)
        parts.append(ctext)
        n += len(ctext)
        k += 1
    mapped[len(raw)] = n

    out_caret = None
    if 0 <= caret <= len(raw):
        info = child.get(caret)
        out_caret = info[0] + info[2] if info and info[2] is not None else mapped[caret]
    out_sel = None
    if sel and sel[1] <= len(raw):
        a_info, b_info = child.get(sel[0]), child.get(sel[1] - 1)
        a = a_info[0] + a_info[3][0] if a_info and a_info[3] else mapped[sel[0]]
        b = b_info[0] + b_info[3][1] if b_info and b_info[3] else mapped[sel[1]]
        out_sel = (a, b) if a < b else None
    if out_sel is None:
        for start, _t, _c, csel in child.values():
            if csel:
                out_sel = (start + csel[0], start + csel[1])
                break
    return "".join(parts), out_caret, out_sel


def _read_atspi(bus, ref, deadline, app=None, pid=None, t0=None):
    d, p = ref
    known = _seen.get(ref, {})
    if "secret" not in known:
        _learn_roles(bus, [ref], deadline)
        known = _seen.get(ref)
        if not known:
            raise DBusError("item is gone")
    secret = known["secret"]
    f = Field(known=True, app=app, pid=pid, item=f"atspi:{d}{p}", role=known["role"],
              secret=secret, source="atspi")
    state_call = [(d, p, I_ACC, "GetState", "", ())]
    has_text, states = False, None
    if not secret:
        def editable(extra):
            st = extra[0]
            return not isinstance(st, Exception) and _states_from(st[0]) >> S_EDITABLE & 1

        try:
            # Only a text box's text is read; a focused page or button keeps its own.
            (f.text, f.caret, f.selection), (states,) = _texts(bus, ref, deadline, state_call, editable)
            has_text = f.text is not None
        except DBusError:
            pass
        if f.text and BULLETS.fullmatch(f.text):
            f.secret, f.text, f.caret, f.selection = True, None, None, None
    if states is None:
        states = bus.batch(state_call, deadline)[0]
    if isinstance(states, Exception):
        raise states
    bits = _states_from(states[0])
    f.editable = bool(bits >> S_EDITABLE & 1) and not bits >> S_READ_ONLY & 1 and (has_text or f.secret)
    f.ms = (time.monotonic() - t0) * 1000 if t0 else 0.0
    return f


_last_focus = {}  # app bus name -> the item focused last time


class _FocusListener(threading.Thread):
    """Keeps _last_focus current from the apps' own focus events.

    What a screen reader does. Searching for the focus costs Gecko 40 ms; a
    remembered event costs one check. Its own connection, so a blocking read
    never holds up a call.
    """

    def __init__(self):
        super().__init__(name="field-focus", daemon=True)
        self.bus = None

    def run(self):
        while True:
            try:
                deadline = time.monotonic() + 5
                a11y_bus(deadline)
                self.bus = Bus(_conn["address"] or os.environ.get("AT_SPI_BUS_ADDRESS"), deadline)
                self.bus.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                              "AddMatch", "s", ("type='signal',interface='org.a11y.atspi.Event.Object',"
                                                "member='StateChanged',arg0='focused'",), deadline=deadline)
                self.bus.call(REGISTRY, "/org/a11y/atspi/registry", REGISTRY, "RegisterEvent", "sass",
                              ("object:state-changed:focused", [], ""), deadline=deadline)
                while True:
                    kind, f, data = self.bus._message(time.monotonic() + 86400)
                    if kind != 4 or f.get(3) != "StateChanged" or not f.get(8, "").startswith("sii"):
                        continue
                    r = _Reader(data)
                    detail, gained = r.get("s"), r.get("i")
                    if detail == "focused" and gained == 1 and f.get(7) and f.get(1):
                        _last_focus[f[7]] = (f[7], f[1])
            except Exception as e:
                log(f"field: focus listener restarting: {type(e).__name__}")
                if self.bus:
                    self.bus.close()
                    self.bus = None
                time.sleep(5)


_listener = {"thread": None}


def listen():
    """Start following focus events, once."""
    if _listener["thread"] is None:
        _listener["thread"] = _FocusListener()
        _listener["thread"].start()


def _still_focused(bus, app, deadline):
    ref = _last_focus.get(app)
    if not ref:
        return None
    st = bus.batch([(ref[0], ref[1], I_ACC, "GetState", "", ())], deadline)[0]
    if not isinstance(st, Exception) and _states_from(st[0]) >> S_FOCUSED & 1:
        return ref
    _last_focus.pop(app, None)
    return None


def _walk_focus(bus, app, deadline, limit=2000):
    """The focused items of an app without Collection (GTK 4, AccessKit).

    A level of the tree per batch, going only into what is showing.
    """
    level, found, seen, depth = [(app, ROOT)], [], 0, 0
    while level and depth < 40:
        calls = []
        for d, p in level:
            calls += [(d, p, I_ACC, "GetState", "", ()), (d, p, I_ACC, "GetChildren", "", ())]
        res = bus.batch(calls, deadline)
        nxt = []
        for k, ref in enumerate(level):
            st, kids = res[2 * k], res[2 * k + 1]
            if isinstance(st, Exception):
                continue
            bits = _states_from(st[0])
            if bits >> S_FOCUSED & 1 and ref[1] != ROOT:
                found.append(ref)
            if depth > 0 and not bits >> S_SHOWING & 1:
                continue
            nxt += [tuple(c) for c in _ok(kids, [[]])[0]]
        seen += len(level)
        if seen > limit:
            raise Unknown("tree too big to walk")
        level, depth = nxt, depth + 1
    return found


def _pick(bus, paths, deadline):
    """Of the items an app calls focused, the one with the keyboard.

    An app with several windows can call one item per window focused. The
    last editable one in tree order wins, else the last one.
    """
    refs = [tuple(p) for p in paths]
    if len(refs) <= 1:
        return refs[0] if refs else None
    states = bus.batch([(d, p, I_ACC, "GetState", "", ()) for d, p in refs], deadline)
    for ref, st in reversed(list(zip(refs, states))):
        if not isinstance(st, Exception) and _states_from(st[0]) >> S_EDITABLE & 1:
            return ref
    return refs[-1]


# ---- screenmap fallback ----------------------------------------------------

def _sm_text(nodes, node, depth=0):
    text = node.get("text")
    if text is None:
        return None
    if OBJ not in text or depth > 6:
        return text
    kids = [nodes.get(c) for c in node.get("children", [])]
    kids = [k for k in kids if k is not None]
    if len(kids) != text.count(OBJ):
        return text
    out, k = [], 0
    for ch in text:
        if ch == OBJ:
            out.append(_sm_text(nodes, kids[k], depth + 1) or "")
            k += 1
        else:
            out.append(ch)
    return "".join(out)


def _sm_field(node, nodes, app, pid, t0):
    states = node.get("states", [])
    secret = bool(node.get("secret")) or node.get("role") in SECRET_ROLES
    editable = "editable" in states and "read only" not in states
    f = Field(known=True, app=app, pid=pid, item=f"screenmap:{node['id']}", role=node.get("role"),
              editable=editable, secret=secret, source="screenmap")
    if not secret:
        f.text = _sm_text(nodes, node)
    f.ms = (time.monotonic() - t0) * 1000
    return f


def _read_screenmap(window, deadline, t0, app, pid, item_id=None):
    answer = screenmap({"op": "tree", "window": window, "fresh": True}, deadline)
    for w in answer.get("windows", []):
        nodes = {n["id"]: n for n in w.get("nodes", [])}
        if item_id is not None:
            if item_id in nodes:
                return _sm_field(nodes[item_id], nodes, app or (w.get("class") or "").lower(), pid, t0)
            continue
        if app and (w.get("class") or "").lower() != app:
            continue  # screenmap's focused window is not the one asked about
        focused = [n for n in w.get("nodes", []) if "focused" in n.get("states", [])
                   and n.get("id") != w.get("id")]
        if focused:
            editable = [n for n in focused if "editable" in n.get("states", [])]
            return _sm_field((editable or focused)[-1], nodes, app or (w.get("class") or "").lower(), pid, t0)
    return None


# ---- public ----------------------------------------------------------------

def warm(budget: float = 1.0) -> bool:
    """Connect and list the apps ahead of time, so the first focused() is fast."""
    deadline = time.monotonic() + budget
    try:
        _app_list(a11y_bus(deadline), deadline)
        listen()
        return True
    except Exception as e:
        log(f"field: warm() failed: {type(e).__name__}")
        return False


def focused(window: dict = None, budget: float = BUDGET) -> Field:
    """The item with the keyboard focus, read within `budget` seconds.

    `window` is desktop.active_window() if the caller has it already.
    Returns a Field with known=False and a reason instead of raising.
    """
    t0 = time.monotonic()
    deadline = t0 + budget
    app = pid = None
    listen()
    try:
        if window is None:
            window = active_window(deadline)
        app = str(window.get("class") or window.get("initialClass") or "").lower() or None
        pid = window.get("pid")
        if not pid or pid < 0:
            return unknown("no focused window", t0, app=app)
        bus = None
        try:
            bus = a11y_bus(deadline)
            name = app_for_pid(bus, pid, deadline)
            if name:
                ref = _still_focused(bus, name, deadline)
                if not ref:
                    try:
                        paths = _focused_paths(bus, name, deadline)
                    except DBusError:
                        paths = None
                    if not paths:
                        # No Collection (GTK 4, AccessKit), or one that finds
                        # nothing (Qt). Leave time for screenmap if it fails.
                        try:
                            paths = _walk_focus(bus, name, t0 + budget * 0.7)
                        except Unknown:
                            paths = None
                    ref = _pick(bus, paths, deadline) if paths else None
                if ref:
                    _last_focus[name] = ref
                    return _read_atspi(bus, ref, deadline, app, pid, t0)
        except ConnectionError:
            if bus:
                _drop_bus(bus)
        except DBusError as e:
            log(f"field: AT-SPI said {e}")
        f = _read_screenmap("focused", deadline, t0, app, pid)
        return f or unknown("nothing focused", t0, app=app, pid=pid)
    except Unknown as e:
        return unknown(str(e), t0, app=app, pid=pid)
    except Exception as e:
        log(f"field: focused() failed: {type(e).__name__}")
        return unknown(type(e).__name__, t0, app=app, pid=pid)


def read(item: str, budget: float = BUDGET, app: str = None) -> Field:
    """Read one item again, by the `item` focused() gave. known=False once it is gone."""
    t0 = time.monotonic()
    deadline = t0 + budget
    try:
        if item and item.startswith("atspi:"):
            rest = item[len("atspi:"):]
            slash = rest.find("/")
            ref = (rest[:slash], rest[slash:])
            bus = a11y_bus(deadline)
            try:
                return _read_atspi(bus, ref, deadline, app, None, t0)
            except ConnectionError:
                _drop_bus(bus)
                return unknown("connection lost", t0, app=app)
            except DBusError:
                return unknown("item is gone", t0, app=app)
        if item and item.startswith("screenmap:"):
            item_id = int(item.split(":", 1)[1])
            answer = screenmap({"op": "item", "id": item_id}, deadline)
            win = (answer.get("item") or {}).get("window")
            f = _read_screenmap(win, deadline, t0, app, None, item_id) if win is not None else None
            return f or unknown("item is gone", t0, app=app)
        return unknown("no item", t0, app=app)
    except Unknown as e:
        return unknown(str(e), t0, app=app)
    except Exception as e:
        log(f"field: read() failed: {type(e).__name__}")
        return unknown(type(e).__name__, t0, app=app)


def _norm(s):
    return re.sub(r"\s+", " ", s.replace(OBJ, " ")).strip()


def selection(window: dict = None, budget: float = 0.3) -> Selection:
    """The selected text in the focused window, and where it came from.

    AT-SPI first. Then the Wayland primary selection, which outlives the thing
    it selected: it is returned only when its text is on screen in the focused
    window right now. Otherwise nothing.
    """
    t0 = time.monotonic()
    f = focused(window, budget=min(BUDGET, budget))
    if f.secret:
        return Selection(reason="password field")
    if f.known and f.selected:
        return Selection(f.selected, "atspi", f.item)
    try:
        left = t0 + budget - time.monotonic()
        primary = subprocess.run(["wl-paste", "--primary", "--no-newline", "--type", "text"],
                                 capture_output=True, timeout=max(0.05, left))
        held = primary.stdout.decode("utf-8", "replace") if primary.returncode == 0 else ""
    except Exception:
        held = ""
    if not held.strip():
        return Selection(item=f.item, reason="nothing selected")
    want = _norm(held)
    try:
        deadline = max(t0 + budget, time.monotonic() + 0.02)
        shown = screenmap({"op": "text", "window": "focused", "fresh": True}, deadline).get("text", "")
    except Unknown:
        return Selection(item=f.item, reason="cannot check the primary selection")
    if want and (want in _norm(shown) or (f.text and want in _norm(f.text))):
        return Selection(held, "primary", f.item)
    return Selection(item=f.item, reason="primary selection is not in the focused window")


# ---- fitting dictated text to what is already there -------------------------

_SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*\s*$")
_LIST_ITEM = re.compile(r"(?:^|\n)[ \t]*(?:[-*+•]|\d+[.)]|[a-zA-Z][.)])[ \t]+$")
_OPENERS = "([{\"'“‘«"
_NO_SPACE_BEFORE = ",.;:!?)]}…%"


# Little words that a title may start with ("The Office"). They are not names.
LITTLE = {"A", "An", "And", "As", "At", "But", "By", "For", "From", "How", "I", "If", "In", "Is", "It",
          "My", "Of", "On", "Or", "Our", "So", "That", "The", "This", "To", "We", "What", "When", "With",
          "You", "Your"}


def _names():
    words = set()
    try:
        import voicerules
        for term in voicerules.vocabulary()[0]:
            words.update(w for w in re.findall(r"[\w'’.-]+", term) if w[:1].isupper() and w not in LITTLE)
    except Exception:
        pass
    try:
        import learn
        for term in learn.terms():
            words.update(w for w in re.findall(r"[\w'’.-]+", term) if w[:1].isupper() and w not in LITTLE)
    except Exception:
        pass
    return words


def _keeps_capital(word, names):
    core = word.strip("\"'“”‘’()[]")
    if not core or not core[0].isupper():
        return True
    if core in ("I", "I'm", "I'll", "I've", "I'd", "I’m", "I’ll", "I’ve", "I’d"):
        return True
    if core in names or core.rstrip("'’s") in names:
        return True
    letters = [c for c in core if c.isalpha()]
    if len(letters) >= 2 and all(c.isupper() for c in letters):
        return True                      # acronym: API, NASA
    if any(c.isupper() for c in core[1:]) or any(c.isdigit() for c in core):
        return True                      # inner capital or digit: GitHub, iPhone, MP3
    return False


def fit(text: str, before, names=None) -> str:
    """Fit dictated text to what is before the caret.

    Unknown or empty `before`: the text comes back unchanged. After a sentence,
    a list marker or a line end the capital stays. Mid-sentence the first
    letter goes lower case unless the word is "I", a vocabulary name, an
    acronym or has an inner capital. A space goes in when the two would
    otherwise touch.
    """
    if not text or before is None or before == "":
        return text
    body = text.lstrip()
    if not body:
        return text
    last = before[-1]
    if body[0] in _NO_SPACE_BEFORE:
        return body
    if last in "\n\r":
        return body
    if _LIST_ITEM.search(before):
        return body if last.isspace() else " " + body
    space = "" if last.isspace() else " "
    if last in _OPENERS:
        prev = before[-2] if len(before) > 1 else " "
        if last in "([{“‘«" or prev.isspace():
            space = ""
    if _SENTENCE_END.search(before):
        return space + body
    stripped = before.rstrip()
    if stripped.endswith(":") or not stripped:
        return space + body
    if stripped[-1] in _OPENERS and len(stripped) == 1:
        return space + body
    first = re.match(r"\S+", body).group(0)
    if not _keeps_capital(first, _names() if names is None else set(names)):
        body = body[0].lower() + body[1:]
    return space + body
