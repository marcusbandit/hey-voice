#!/usr/bin/env python3
"""The scratchpad store, in a throwaway folder."""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = tempfile.TemporaryDirectory()
os.environ["GVOICE_HOME"] = TMP.name
import scratchpad as pad

failed = total = 0


def check(name, got, want=True):
    global failed, total
    total += 1
    if got != want:
        failed += 1
        print(f"FAIL {name}\n  expected: {want!r}\n  got:      {got!r}")


def refused(call, *args):
    try:
        call(*args)
    except pad.NoteError:
        return True
    return False


def mode(path):
    return oct(path.stat().st_mode & 0o777)


def main():
    a = pad.create("# Packing list\n\n- boots\n- a blue tent")
    path = Path(a["path"])
    check("title without the mark", a["title"], "Packing list")
    check("preview", a["preview"], "boots a blue tent")
    check("a plain Markdown file", path.read_text(), "# Packing list\n\n- boots\n- a blue tent")
    check("private folder", mode(pad.HOME), "0o700")
    check("private note", mode(path), "0o600")
    check("private index", mode(pad.HOME / "index.json"), "0o600")

    b = pad.create("Crème brûlée for eight")
    os.utime(b["path"], (time.time() + 5,) * 2)
    check("newest first", [n["id"] for n in pad.listing()], [b["id"], a["id"]])
    check("search ignores accents and case", [n["id"] for n in pad.search("BRULEE eight")], [b["id"]])
    check("search shows the line", pad.search("tent")[0]["match"], "- a blue tent")
    check("search needs every word", pad.search("blue eight"), [])

    # Versions.
    first = path.read_text()
    pad.update(a["id"], first + "\n- rope")
    pad.update(a["id"], first + "\n- rope\n- stove")
    check("quick saves are one version", [v["text"] for v in pad.history(a["id"])], [first])
    pad.update(a["id"], "oops")
    check("a big loss is always kept", [v["text"] for v in pad.history(a["id"])],
          [first + "\n- rope\n- stove", first])
    check("restore the newest", pad.restore(a["id"])["text"], first + "\n- rope\n- stove")
    check("what restore replaced is kept", pad.history(a["id"])[0]["text"], "oops")
    check("restore a chosen one", pad.restore(a["id"], pad.history(a["id"])[-1]["version"])["text"], first)
    check("append", pad.update(b["id"], "Buy cream", append=True)["text"], "Crème brûlée for eight\n\nBuy cream")
    check("private history", mode(pad.HOME / ".history" / a["id"]), "0o700")
    check("private version", mode(next((pad.HOME / ".history" / a["id"]).glob("*.md"))), "0o600")

    pad.delete(b["id"])
    check("deleted", [n["id"] for n in pad.listing()], [a["id"]])
    check("a deleted note comes back", pad.restore(b["id"])["text"], "Crème brûlée for eight\n\nBuy cream")

    # The files are the truth.
    path.write_text("Edited elsewhere")
    check("an outside edit shows", pad.get(a["id"])["title"], "Edited elsewhere")
    before = pad.listing()
    (pad.HOME / "index.json").write_text("{ half")
    check("a broken index is rebuilt", [n["id"] for n in pad.listing()], [n["id"] for n in before])
    (pad.HOME / "index.json").unlink()
    check("reindex", pad.reindex(), 2)
    (pad.HOME / "from-an-editor.md").write_text("Dropped in")
    check("a file dropped in is a note", pad.get("from-an-editor")["title"], "Dropped in")
    pad.delete("from-an-editor")

    # Nothing outside the folder.
    for bad in ("../../etc/passwd", "", ".history", "a/b", "/tmp/x", "A.md"):
        check(f"id {bad!r} refused", refused(pad.get, bad))
    check("unknown note", refused(pad.get, "nothing-here"))

    # A write that dies leaves the old text and no litter.
    real = os.replace

    def broken(*_):
        raise OSError("disk full")
    os.replace = broken
    try:
        with contextlib.suppress(OSError):
            pad.update(a["id"], "half written")
    finally:
        os.replace = real
    check("old text survives", path.read_text(), "Edited elsewhere")
    check("no litter", list(pad.HOME.rglob("*.tmp")), [])

    # Many writers at once.
    c = pad.create("start")["id"]
    threads = [threading.Thread(target=pad.update, args=(c, f"line{i}", True)) for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    check("no append lost", sorted(pad.get(c)["text"].split()), sorted(["start"] + [f"line{i}" for i in range(20)]))

    keep, pad.SAME_EDIT_SECONDS = pad.SAME_EDIT_SECONDS, 0
    for i in range(pad.KEEP_VERSIONS + 5):
        pad._keep(c, f"version {i}")
    pad.SAME_EDIT_SECONDS = keep
    check("history has an end", len(pad.history(c)), pad.KEEP_VERSIONS)

    # The command.
    def run(*args, said=None):
        return subprocess.run([sys.executable, str(HERE / "scratchpad.py"), *args], input=said,
                              capture_output=True, text=True)
    made = run("create", said="From the command\n").stdout.strip()
    check("command get", run("get", made).stdout.strip(), "From the command")
    check("command json", json.loads(run("get", made, "--json").stdout)["title"], "From the command")
    check("command list", json.loads(run("list", "--json").stdout)[0]["id"], made)
    bad = run("get", "nothing-here", "--json")
    check("command error", (bad.returncode, "error" in json.loads(bad.stdout)), (1, True))


main()
print(f"scratchpad: {total - failed}/{total} passed")
sys.exit(1 if failed else 0)
