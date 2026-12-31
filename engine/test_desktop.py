#!/usr/bin/env python3
"""The focused window, asked of invented compositors. No real one is touched."""

import json
import os
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path

RUN = tempfile.TemporaryDirectory(prefix="dk-")
os.environ["XDG_RUNTIME_DIR"] = RUN.name
for name in ("HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK", "NIRI_SOCKET"):
    os.environ.pop(name, None)
import desktop  # noqa: E402

desktop.log = lambda *a: None
desktop.shutil.which = lambda name: None


def i3(body):
    raw = json.dumps(body).encode()
    return b"i3-ipc" + struct.pack("=II", len(raw), 4) + raw


class Desktop(unittest.TestCase):
    def serve(self, name, answer):
        path = Path(RUN.name) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(path))
        s.listen()
        self.asked = []

        def work():
            try:
                c, _ = s.accept()
                self.asked.append(c.recv(4096))
                for i in range(0, len(answer), 50):     # in pieces, as a big tree comes
                    c.sendall(answer[i:i + 50])
                c.close()
            except OSError:
                pass
        threading.Thread(target=work, daemon=True).start()
        self.addCleanup(path.unlink, True)
        self.addCleanup(s.close)

    def test_hyprland(self):
        self.serve("hypr/abc_1/.socket.sock", b'{"class":"kitty","pid":7,"address":"0x1"}')
        self.assertEqual(desktop.active_window(), {"class": "kitty", "pid": 7, "address": "0x1"})
        self.assertEqual(self.asked, [b"j/activewindow"])

    def test_sway(self):
        leaf = {"id": 9, "focused": True, "app_id": "foot", "name": "~ " + "x" * 200, "pid": 42}
        self.serve("sway-ipc.1000.5.sock", i3({"focused": False, "nodes": [
            {"nodes": [{"focused": False, "app_id": "zen", "pid": 1}]}, {"floating_nodes": [leaf]}]}))
        got = desktop.active_window()
        self.assertEqual((got["class"], got["pid"], got["address"]), ("foot", 42, "sway:9"))

    def test_sway_under_xwayland(self):
        self.serve("sway-ipc.1000.5.sock", i3({"focused": True, "pid": 3, "app_id": None, "name": "Game", "id": 1,
                                              "window_properties": {"class": "steam_app_570", "instance": "game"}}))
        self.assertEqual(desktop.active_window()["class"], "steam_app_570")

    def test_an_empty_workspace_is_no_window(self):
        self.serve("sway-ipc.1000.5.sock", i3({"nodes": [{"focused": True, "type": "workspace", "id": 2}]}))
        self.assertEqual(desktop.active_window(), {})

    def test_niri(self):
        self.serve("niri.wayland-1.5.sock",
                   b'{"Ok":{"FocusedWindow":{"id":3,"title":"Notes","app_id":"Alacritty","pid":8}}}\n')
        self.assertEqual(desktop.active_window()["class"], "Alacritty")

    def test_niri_without_a_window(self):
        self.serve("niri.wayland-1.5.sock", b'{"Ok":{"FocusedWindow":null}}\n')
        self.assertEqual(desktop.active_window(), {})

    def test_a_socket_left_behind_is_passed_over(self):
        dead = Path(RUN.name) / "hypr/old_1/.socket.sock"
        dead.parent.mkdir(parents=True, exist_ok=True)
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(dead))
        s.close()
        self.addCleanup(dead.unlink, True)
        self.serve("niri.wayland-1.5.sock", b'{"Ok":{"FocusedWindow":{"id":3,"app_id":"foot","pid":8}}}\n')
        self.assertEqual(desktop.active_window()["class"], "foot")

    def test_no_compositor(self):
        self.assertEqual(desktop.active_window(), {})


if __name__ == "__main__":
    unittest.main()
