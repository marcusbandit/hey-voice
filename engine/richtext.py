"""Lists that arrive as real lists.

html() writes a dictated list as HTML and offer() puts it on the clipboard
beside the plain words, so one paste gives a real list in an app that knows
them (Gmail, Docs, Notion) and "1. " lines everywhere else. The app decides.

wl-copy can only offer one kind of content at a time, so offer() speaks the
compositor's data-control protocol itself. Standard library only.
"""

import array
import html as escape
import os
import re
import select
import socket
import struct
import threading
import time
from pathlib import Path

PLAIN = ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING", "STRING", "TEXT")
_ITEM = re.compile(r"(?:(\d+)\.|-) +(\S.*)")


def log(*a):
    """Replaced by the daemon with its own logger."""


# ---- the list --------------------------------------------------------------

def _runs(text):
    """[(first number, 0 for a bulleted list, None for plain lines; the lines)]"""
    out = []
    for line in text.split("\n"):
        m = _ITEM.fullmatch(line.rstrip())
        if not m:
            kind, body = None, line
        else:
            kind, body = int(m[1]) if m[1] else 0, m[2]
        last = out[-1] if out else None
        goes_on = last and (last[0] is None if kind is None else
                            last[0] == 0 if kind == 0 else
                            last[0] and kind == last[0] + len(last[1]))
        if goes_on:
            last[1].append(body)
        else:
            out.append((kind, [body]))
    return out


def html(text):
    """The text with its lists as HTML, or None when there is no list in it.

    One item alone is no list: "1. " can also be how a sentence starts.
    """
    runs = _runs(text)
    if not any(kind is not None and len(lines) > 1 for kind, lines in runs):
        return None
    out = []
    for kind, lines in runs:
        if kind is None:
            for part in re.split(r"\n\s*\n", "\n".join(lines).strip("\n")):
                if part.strip():
                    # A leading space parts it from the words already there.
                    lead = "&nbsp;" if part[0] == " " and not out else ""
                    body = "<br>".join(escape.escape(x.strip(), False) for x in part.split("\n"))
                    out.append(f"<p>{lead}{body}</p>")
            continue
        tag = "ol" if kind else "ul"
        start = f' start="{kind}"' if kind and kind > 1 else ""
        out.append(f"<{tag}{start}>" + "".join(f"<li>{escape.escape(x, False)}</li>" for x in lines) + f"</{tag}>")
    return '<meta charset="utf-8">' + "".join(out)


def find(text, box):
    """The part of a text box that holds this text, as it stands there, or None.

    A real list has its numbers beside the words and not among them.
    """
    if text in box:
        return text
    if html(text) is None:
        return None
    words = [w for _, lines in _runs(text) for line in lines for w in line.split()]
    m = re.search(r"(?:\s|\d+\.\s|[•◦▪\-]\s|\ufffc)+".join(map(re.escape, words)), box)
    return m[0] if m else None


# ---- the clipboard ---------------------------------------------------------

_KINDS = ("ext_data_control_manager_v1", "zwlr_data_control_manager_v1")
_DISPLAY, _REGISTRY, _SYNC, _MANAGER, _SEAT, _DEVICE, _SOURCE, _SYNC2 = range(1, 9)


def _string(s):
    raw = s.encode() + b"\0"
    return struct.pack("=I", len(raw)) + raw + b"\0" * (-len(raw) % 4)


class _Wire:
    """Just enough of a Wayland connection to own the clipboard."""

    def __init__(self, timeout):
        name = os.environ.get("WAYLAND_DISPLAY") or "wayland-0"
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        self.sock.settimeout(timeout)
        self.data, self.fds = b"", []
        try:
            self.sock.connect(str(Path(os.environ.get("XDG_RUNTIME_DIR", "/")) / name))
        except OSError:
            self.sock.close()
            raise

    def send(self, obj, op, body=b""):
        self.sock.sendall(struct.pack("=II", obj, (len(body) + 8) << 16 | op) + body)

    def event(self):
        while True:
            if len(self.data) >= 8:
                obj, head = struct.unpack_from("=II", self.data)
                size = head >> 16
                if len(self.data) >= size:
                    body, self.data = self.data[8:size], self.data[size:]
                    if obj == _DISPLAY and head & 0xffff == 0:
                        raise OSError("the compositor refused: " + body[12:].rstrip(b"\0").decode(errors="replace"))
                    return obj, head & 0xffff, body
            got, extra, _, _ = self.sock.recvmsg(65536, socket.CMSG_SPACE(28 * 4), socket.MSG_CMSG_CLOEXEC)
            if not got:
                raise OSError("the compositor hung up")
            self.data += got
            for level, kind, raw in extra:
                if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                    fds = array.array("i")
                    fds.frombytes(raw[:len(raw) - len(raw) % 4])
                    self.fds += fds

    def close(self):
        for fd in self.fds:
            os.close(fd)
        self.fds = []
        self.sock.close()


def _write(fd, data, seconds=5.0):
    """Into an app's pipe, giving up on one that stopped reading."""
    try:
        os.set_blocking(fd, False)
        end = time.monotonic() + seconds
        while data:
            left = end - time.monotonic()
            if left <= 0 or not select.select([], [fd], [], left)[1]:
                return
            data = data[os.write(fd, data):]
    except OSError:
        pass                    # it hung up: it has what it wanted
    finally:
        os.close(fd)


def _serve(wire, kinds):
    """Hand the content out until something else is copied."""
    try:
        wire.sock.settimeout(None)
        while True:
            obj, op, body = wire.event()
            if obj == _SOURCE and op == 0:
                size = struct.unpack_from("=I", body)[0]
                kind, fd = body[4:3 + size].decode(errors="replace"), wire.fds.pop(0)
                threading.Thread(target=_write, args=(fd, kinds.get(kind, b"")), daemon=True).start()
            elif obj == _SOURCE and op == 1:
                return
    except (OSError, ValueError, IndexError) as e:
        log("clipboard: stopped serving:", e)
    finally:
        wire.close()


def offer(text, rich, timeout=1.0):
    """Put a text on the clipboard, plain and as HTML. Raises OSError when it cannot.

    It is there when this returns, and stays until something else is copied.
    """
    kinds = {k: text.encode() for k in PLAIN}
    # Last, for whoever takes the first kind there is.
    kinds["text/html"] = rich.encode()
    wire = _Wire(timeout)
    try:
        wire.send(_DISPLAY, 1, struct.pack("=I", _REGISTRY))
        wire.send(_DISPLAY, 0, struct.pack("=I", _SYNC))
        here = {}
        while True:
            obj, op, body = wire.event()
            if obj == _SYNC:
                break
            if obj == _REGISTRY and op == 0:
                name, size = struct.unpack_from("=II", body)
                here.setdefault(body[8:7 + size].decode(), name)
        manager = next((k for k in _KINDS if k in here), None)
        if not manager or "wl_seat" not in here:
            raise OSError("this compositor has no data-control")
        for kind, new in ((manager, _MANAGER), ("wl_seat", _SEAT)):
            wire.send(_REGISTRY, 0, struct.pack("=I", here[kind]) + _string(kind) + struct.pack("=II", 1, new))
        wire.send(_MANAGER, 1, struct.pack("=II", _DEVICE, _SEAT))
        wire.send(_MANAGER, 0, struct.pack("=I", _SOURCE))
        for kind in kinds:
            wire.send(_SOURCE, 0, _string(kind))
        wire.send(_DEVICE, 0, struct.pack("=I", _SOURCE))
        wire.send(_DISPLAY, 0, struct.pack("=I", _SYNC2))
        while wire.event()[0] != _SYNC2:
            pass
    except BaseException:
        wire.close()
        raise
    threading.Thread(target=_serve, args=(wire, kinds), daemon=True).start()
