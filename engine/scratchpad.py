#!/usr/bin/env python3
"""The scratchpad: notes to dictate into.

    scratchpad.py list [--json]              every note, newest change first
    scratchpad.py get <id> [--json]
    scratchpad.py create [text]              text from the arguments or stdin, prints the id
    scratchpad.py update <id> [text] [--append]
    scratchpad.py delete <id>
    scratchpad.py search <words> [--json]    notes that hold every word
    scratchpad.py history <id> [--json]      older versions, newest first
    scratchpad.py restore <id> [version]     also brings back a deleted note
    scratchpad.py reindex

Each note is a plain Markdown file in $GVOICE_HOME/scratchpad, and the files are
the truth: index.json only makes listing quick and is rebuilt whenever it does
not match them, so a note may be edited in any editor. Older versions are plain
files too, in .history/<id>/. Standard library only, so the app and the launcher
can use it on the system python.
"""

import argparse
import contextlib
import fcntl
import json
import os
import re
import secrets
import sys
import time
import unicodedata
from pathlib import Path

SHARE = Path(os.environ.get("GVOICE_HOME", Path.home() / ".local/share/gvoice"))
HOME = SHARE / "scratchpad"
KEEP_VERSIONS = 50
# Dictating into an open note saves often. Saves this close together are one
# version, or the history would hold the same sentence fifty times.
SAME_EDIT_SECONDS = 60
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class NoteError(Exception):
    pass


# ---- files -----------------------------------------------------------------

def _private(folder):
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder


def write_private(path, text):
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def _path(note_id):
    if not _ID.fullmatch(note_id or ""):
        raise NoteError(f"not a note id: {note_id}")
    return HOME / f"{note_id}.md"


@contextlib.contextmanager
def _locked():
    _private(HOME)
    fd = os.open(HOME / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


# ---- the index -------------------------------------------------------------

def _describe(path, created=None):
    text, stat = _read(path), path.stat()
    lines = [re.sub(r"^(?:#+|[-*>]|\d+\.)\s+", "", line.strip()) for line in text.splitlines() if line.strip()]
    return {"id": path.stem, "title": (lines[0] if lines else "")[:80],
            "preview": " ".join(lines[1:])[:160], "words": len(text.split()),
            "created": created or stat.st_mtime, "updated": stat.st_mtime,
            "stamp": [stat.st_mtime_ns, stat.st_size]}


def _index(rebuild=False):
    """The index, with every note whose file changed read again. Call it locked."""
    file = HOME / "index.json"
    try:
        old = {} if rebuild else json.loads(_read(file))["notes"]
    except (OSError, ValueError, KeyError, TypeError):
        old = {}
    old = old if isinstance(old, dict) else {}
    new = {}
    for path in HOME.glob("*.md"):
        if not _ID.fullmatch(path.stem):
            continue
        try:
            stat = path.stat()
            entry = old.get(path.stem)
            if not isinstance(entry, dict) or entry.get("stamp") != [stat.st_mtime_ns, stat.st_size]:
                entry = _describe(path, entry.get("created") if isinstance(entry, dict) else _born(path.stem))
            new[path.stem] = entry
        except FileNotFoundError:
            continue
    if new != old or not file.exists():
        write_private(file, json.dumps({"notes": new}, ensure_ascii=False, indent=1) + "\n")
    return new


def _born(note_id):
    """When a note was made, from its id: 20260102-030405-ab12."""
    try:
        return time.mktime(time.strptime(note_id[:15], "%Y%m%d-%H%M%S"))
    except ValueError:
        return None


def _public(entry):
    return {k: v for k, v in entry.items() if k != "stamp"}


# ---- versions --------------------------------------------------------------

def _versions(note_id):
    return sorted((HOME / ".history" / note_id).glob("*.md"), key=lambda p: int(p.stem), reverse=True)


def _keep(note_id, text, always=False):
    """Put away what a note said before it changes."""
    past = _versions(note_id)
    if past and _read(past[0]) == text:
        return
    now = time.time_ns() // 1_000_000
    if past and not always and 0 <= now - int(past[0].stem) < SAME_EDIT_SECONDS * 1000:
        return
    _private(HOME / ".history")
    folder = _private(HOME / ".history" / note_id)
    write_private(folder / f"{max(now, int(past[0].stem) + 1 if past else 0)}.md", text)
    for path in _versions(note_id)[KEEP_VERSIONS:]:
        path.unlink(missing_ok=True)


# ---- what the app calls ----------------------------------------------------

def listing():
    with _locked():
        return [_public(e) for e in sorted(_index().values(), key=lambda e: e["updated"], reverse=True)]


def get(note_id):
    path = _path(note_id)
    with _locked():
        entry = _index().get(note_id)
        if not entry:
            raise NoteError(f"no note {note_id}")
        return {**_public(entry), "text": _read(path), "path": str(path)}


def create(text=""):
    with _locked():
        while True:
            note_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
            if not _path(note_id).exists() and not _versions(note_id):
                break
        write_private(_path(note_id), text)
        _index()
    return get(note_id)


def update(note_id, text, append=False):
    path = _path(note_id)
    with _locked():
        if not path.exists():
            raise NoteError(f"no note {note_id}")
        old = _read(path)
        if append:
            text = old.rstrip("\n") + ("\n\n" if old.strip() else "") + text
        if text != old:
            # A save that throws most of the note away is always kept, however
            # soon it comes: that is the one somebody wants back.
            _keep(note_id, old, always=len(text) < len(old) * 0.7)
            write_private(path, text)
        _index()
    return get(note_id)


def delete(note_id):
    """The note goes, its history stays: restore() brings it back."""
    path = _path(note_id)
    with _locked():
        if not path.exists():
            raise NoteError(f"no note {note_id}")
        _keep(note_id, _read(path), always=True)
        path.unlink()
        _index()


def fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


def search(query):
    wanted = fold(query).split()
    if not wanted:
        return []
    out = []
    for note in listing():
        with contextlib.suppress(FileNotFoundError):
            text = _read(_path(note["id"]))
            if all(w in fold(text) for w in wanted):
                line = max(text.splitlines(), key=lambda x: sum(w in fold(x) for w in wanted))
                out.append({**note, "match": line.strip()[:200]})
    return out


def history(note_id):
    _path(note_id)
    with _locked():
        return [{"version": p.stem, "saved": int(p.stem) / 1000, "text": _read(p)} for p in _versions(note_id)]


def restore(note_id, version=None):
    """Go back to a version, the newest one by default. What is there now is kept."""
    path = _path(note_id)
    with _locked():
        past = {p.stem: p for p in _versions(note_id)}
        if not past:
            raise NoteError(f"{note_id} has no older version")
        chosen = past.get(str(version)) if version else next(iter(past.values()))
        if not chosen:
            raise NoteError(f"{note_id} has no version {version}")
        text = _read(chosen)
        if path.exists():
            _keep(note_id, _read(path), always=True)
        write_private(path, text)
        _index()
    return get(note_id)


def reindex():
    with _locked():
        return len(_index(rebuild=True))


# ---- the command -----------------------------------------------------------

def _when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def main(argv=None):
    p = argparse.ArgumentParser(prog="scratchpad", description="Notes to dictate into.")
    sub = p.add_subparsers(dest="cmd", required=True)
    js = argparse.ArgumentParser(add_help=False)
    js.add_argument("--json", action="store_true")
    sub.add_parser("list", parents=[js])
    for name in ("get", "history", "delete"):
        sub.add_parser(name, parents=[js]).add_argument("id")
    sub.add_parser("create", parents=[js]).add_argument("text", nargs="*")
    u = sub.add_parser("update", parents=[js])
    u.add_argument("id")
    u.add_argument("text", nargs="*")
    u.add_argument("--append", action="store_true")
    sub.add_parser("search", parents=[js]).add_argument("words", nargs="+")
    r = sub.add_parser("restore", parents=[js])
    r.add_argument("id")
    r.add_argument("version", nargs="?")
    sub.add_parser("reindex", parents=[js])
    a = p.parse_args(argv)

    def said():
        return " ".join(a.text) if a.text else sys.stdin.read()

    try:
        if a.cmd == "list":
            out = listing()
            plain = [f"{n['id']}  {_when(n['updated'])}  {n['title'] or '(empty)'}" for n in out]
        elif a.cmd == "get":
            out = get(a.id)
            plain = [out["text"]]
        elif a.cmd == "create":
            out = create(said())
            plain = [out["id"]]
        elif a.cmd == "update":
            out = update(a.id, said(), a.append)
            plain = [out["id"]]
        elif a.cmd == "delete":
            delete(a.id)
            out, plain = {"id": a.id, "deleted": True}, [f"deleted {a.id}"]
        elif a.cmd == "search":
            out = search(" ".join(a.words))
            plain = [f"{n['id']}  {n['title']}\n    {n['match']}" for n in out]
        elif a.cmd == "history":
            out = history(a.id)
            plain = [f"{v['version']}  {_when(v['saved'])}  {' '.join(v['text'].split())[:80]}" for v in out]
        elif a.cmd == "restore":
            out = restore(a.id, a.version)
            plain = [out["id"]]
        else:
            count = reindex()
            out, plain = {"notes": count}, [f"{count} notes"]
    except NoteError as e:
        if a.json:
            print(json.dumps({"error": str(e)}))
        else:
            print(e, file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False) if a.json else "\n".join(plain))
    return 0


if __name__ == "__main__":
    sys.exit(main())
