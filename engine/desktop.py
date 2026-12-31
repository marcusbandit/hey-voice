"""The desktop this runs on: which window has the focus, and how to show a line of text.

Every compositor is asked over its own socket, found on disk rather than in the
environment: systemd can start the daemon before the compositor exists, and then
no variable names it.

A window is a dict with the keys Hyprland uses, whatever the compositor:
class, initialClass, title, pid, address. {} when nothing is known, and then text
is pasted with Ctrl+V.
"""

import json
import os
import shutil
import socket
import struct
import subprocess
import time
from pathlib import Path

log = print


class Unreachable(Exception):
    pass


def runtime() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def _newest(paths):
    live = []
    for p in paths:
        try:
            if p.is_socket():
                live.append((p.stat().st_mtime, p))
        except OSError:
            continue
    return max(live)[1] if live else None


def _named(variable):
    """The socket a variable names, if it is really there."""
    path = os.environ.get(variable)
    return Path(path) if path and Path(path).is_socket() else None


def hyprland_socket():
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if sig:
        path = runtime() / "hypr" / sig / ".socket.sock"
        if path.is_socket():
            return path
    return _newest((runtime() / "hypr").glob("*/.socket.sock"))


def sway_socket():
    return _named("SWAYSOCK") or _newest(runtime().glob("sway-ipc.*.sock"))


def niri_socket():
    return _named("NIRI_SOCKET") or _newest(runtime().glob("niri.*.sock"))


def _connect(path, deadline):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(max(0.001, deadline - time.monotonic()))
    try:
        s.connect(str(path))
    except OSError:
        s.close()
        raise
    return s


def _recv(s, deadline):
    s.settimeout(max(0.001, deadline - time.monotonic()))
    return s.recv(1 << 16)


def _hyprland(path, deadline):
    with _connect(path, deadline) as s:
        s.sendall(b"j/activewindow")
        buf = b""
        while chunk := _recv(s, deadline):
            buf += chunk
    return json.loads(buf or b"{}")


_I3 = b"i3-ipc"
_GET_TREE = 4


def _sway(path, deadline):
    with _connect(path, deadline) as s:
        s.sendall(_I3 + struct.pack("=II", 0, _GET_TREE))
        buf, need = b"", len(_I3) + 8
        while len(buf) < need:
            chunk = _recv(s, deadline)
            if not chunk:
                raise OSError("sway hung up")
            buf += chunk
            if len(buf) >= 14:
                need = 14 + struct.unpack("=I", buf[6:10])[0]
    stack = [json.loads(buf[14:need])]
    while stack:
        node = stack.pop()
        if node.get("focused"):
            if not node.get("pid"):
                return {}               # an empty workspace has the focus
            x11 = node.get("window_properties") or {}
            return {"class": node.get("app_id") or x11.get("class") or "", "initialClass": x11.get("instance") or "",
                    "title": node.get("name") or "", "pid": node["pid"], "address": f"sway:{node.get('id')}"}
        stack += (node.get("nodes") or []) + (node.get("floating_nodes") or [])
    return {}


def _niri(path, deadline):
    with _connect(path, deadline) as s:
        s.sendall(b'"FocusedWindow"\n')
        buf = b""
        while b"\n" not in buf:
            chunk = _recv(s, deadline)
            if not chunk:
                break
            buf += chunk
    win = ((json.loads(buf or b"{}").get("Ok") or {}).get("FocusedWindow")) or {}
    if not win:
        return {}
    return {"class": win.get("app_id") or "", "initialClass": "", "title": win.get("title") or "",
            "pid": win.get("pid"), "address": f"niri:{win.get('id')}"}


def _kwin(tool, deadline):
    """KWin has no socket to ask. kdotool, where it is installed, asks through a script."""
    left = max(0.05, deadline - time.monotonic())
    out = subprocess.run([tool, "getactivewindow", "getwindowclassname", "getwindowname", "getwindowpid"],
                         capture_output=True, text=True, timeout=left).stdout.split("\n")
    if len(out) < 3:
        return {}
    pid = out[2].strip()
    return {"class": out[0].strip(), "initialClass": "", "title": out[1],
            "pid": int(pid) if pid.isdigit() else None, "address": ""}


def ask(deadline) -> dict:
    """The focused window, or Unreachable when no compositor here can be asked."""
    for find, query in ((hyprland_socket, _hyprland), (sway_socket, _sway), (niri_socket, _niri)):
        path = find()
        if not path:
            continue
        try:
            return query(path, deadline)
        except (ConnectionRefusedError, FileNotFoundError):
            continue                    # left behind by a compositor that is gone
        except (OSError, ValueError) as e:
            raise Unreachable(f"{query.__name__[1:]}: {e}") from None
    tool = shutil.which("kdotool")
    if tool:
        try:
            return _kwin(tool, deadline)
        except (OSError, subprocess.SubprocessError) as e:
            raise Unreachable(f"kdotool: {e}") from None
    raise Unreachable("no compositor to ask")


_told = None


def active_window(seconds: float = 1.0) -> dict:
    """The focused window, {} when it cannot be known."""
    global _told
    try:
        window = ask(time.monotonic() + seconds)
        _told = None
        return window or {}
    except Unreachable as e:
        if str(e) != _told:             # once, not at every dictation
            log("focused window unknown:", e)
            _told = str(e)
        return {}


def notify(text: str):
    """A line on the screen for a moment, without the indicator."""
    try:
        subprocess.Popen(["notify-send", "--app-name=Voice", "--expire-time=4000", "--transient", text],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        log("could not show a notice:", e)
