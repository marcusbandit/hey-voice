"""Learn spellings from the fixes the user makes after dictating.

After a paste, watch() keeps reading the same text box. When the user stops
editing it (sends it, empties it, starts a new dictation, or 90 seconds pass)
the last version is compared with what was pasted. Small replacements where
the two words sound or look alike are learned; everything else is ignored.

A learned entry is applied to every later dictation, so a wrong one does
damage every time. Hence:

  - A misheard form that is not an English word goes active at once: no
    correct sentence contains it, so rewriting it cannot break one.
  - A misheard form that is a real word is kept with one word of context on
    each side, applied only between those two words, and only after the same
    fix was made twice.
  - Correcting a learned fix back rejects it for good.

$GVOICE_HOME/learned.json holds the corrected words and their context words,
nothing else of what was typed. Field contents are private: never log them.
"""

import difflib
import fcntl
import glob
import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import richtext

WATCH_SECONDS = 90.0
WATCH_INTERVAL = 0.4
APPEAR_SECONDS = 3.0
MISSES = 3                 # unreadable this many times in a row still counts as there
ACTIVATE_REAL_AFTER = 2  # same fix, same context, this many times


def log(*a):
    """Replaced by the daemon with its own logger. Never pass field text."""


def home() -> Path:
    return Path(os.environ.get("GVOICE_HOME") or Path.home() / ".local/share/gvoice")


# ---- is it an English word -------------------------------------------------

WORD_SOURCES = [
    "{home}/words.txt",
    "/usr/share/dict/words",
    "/usr/share/dict/american-english",
    "/usr/share/dict/british-english",
    "/usr/share/hunspell/en_US.dic",
    "/usr/share/hunspell/en_GB.dic",
    "/usr/share/myspell/dicts/en_US.dic",
    "/usr/share/myspell/en_US.dic",
    "/usr/share/wine/gecko/*/dictionaries/en-US.dic",
    "/usr/lib/*/dictionaries/en-US.dic",
    "/opt/*/dictionaries/en-US.dic",
]

_words = {"set": None, "source": None}


def word_list():
    """(set of lower-case words, path), from the first list found. (None, None) if none is."""
    if _words["set"] is None:
        _words["set"], _words["source"] = set(), None
        for pattern in WORD_SOURCES:
            for path in sorted(glob.glob(pattern.format(home=home()))):
                try:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        lines = f.read().splitlines()
                except OSError:
                    continue
                if path.endswith(".dic") and lines and lines[0].strip().isdigit():
                    lines = lines[1:]  # hunspell: a count, then word/FLAGS
                words = {ln.split("/", 1)[0].strip().lower() for ln in lines}
                words.discard("")
                if len(words) > 1000:
                    _words["set"], _words["source"] = words, path
                    break
            if _words["source"]:
                break
    return (_words["set"] or None), _words["source"]


_SUFFIXES = (("ies", "y"), ("ied", "y"), ("ier", "y"), ("iest", "y"), ("ily", "y"),
             ("ing", ""), ("ing", "e"), ("ed", ""), ("ed", "e"), ("es", ""), ("s", ""),
             ("er", ""), ("er", "e"), ("ers", ""), ("est", ""), ("ly", ""), ("ness", ""),
             ("ment", ""), ("able", ""), ("ful", ""), ("less", ""))


def is_word(word: str) -> bool:
    """Is this an English word, or a regular form of one?

    With no word list on the system every word counts as real, which only
    makes learning more careful.
    """
    words, _ = word_list()
    w = re.sub(r"['’]s$", "", word.lower())
    if not words:
        return True
    if w in words:
        return True
    for suffix, add in _SUFFIXES:
        if w.endswith(suffix) and len(w) - len(suffix) >= 2:
            stem = w[:-len(suffix)] + add
            if stem in words:
                return True
            if len(stem) > 2 and stem[-1] == stem[-2] and stem[:-1] in words:
                return True  # running -> run
    return False


def all_real(phrase: str) -> bool:
    words = re.findall(r"[^\W\d_]+", phrase)
    return bool(words) and all(is_word(w) for w in words)


# ---- what counts as a spelling correction ----------------------------------

STOPWORDS = set("""
a an the and or but nor so yet if then than that this these those there their theirs they
they're them its it's it is are was were be been being am have has had having do does did
done to too two of off on in into onto at by for from with without as up down out over under
i me my mine we us our ours you your yours you're he him his she her hers who whom whose which
what when where why how not no yes all any some each every few more most other such own same
can could will would shall should may might must just also only very here now again once
let let's lets oh ok okay well like
""".split())


def squash(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def phonetic(word: str) -> str:
    """A rough sound key: consonants by how they sound, vowels gone.

    Sounds Whisper confuses share a letter: ch, sh, j and a soft g all become j.
    """
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return ""
    for a, b in (("tch", "j"), ("sch", "sk"), ("ph", "f"), ("ck", "k"), ("ch", "j"),
                 ("sh", "j"), ("th", "0"), ("wh", "w"), ("gh", ""), ("kn", "n"), ("wr", "r"),
                 ("qu", "kw"), ("q", "k"), ("x", "ks"), ("dg", "j"), ("z", "s"), ("v", "f")):
        w = w.replace(a, b)
    w = re.sub(r"c(?=[eiy])", "s", w).replace("c", "k")
    w = re.sub(r"g(?=[eiy])", "j", w)
    if not w:
        return ""
    head = "a" if w[0] in "aeiouy" else w[0]
    key = head + re.sub(r"[aeiouyhw]", "", w[1:])
    return re.sub(r"(.)\1+", r"\1", key)


def _stem(w: str) -> str:
    for suffix in ("ing", "ed", "es", "s", "er", "est", "ly", "'s", "’s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[:-len(suffix)]
            break
    if w.endswith("e") and len(w) > 3:
        w = w[:-1]
    return re.sub(r"(.)\1$", r"\1", w)


def _consonants(w: str) -> str:
    return re.sub(r"[aeiouy]", "", w)


def is_spelling_fix(heard: str, meant: str, at_start: bool = False) -> bool:
    """Is going from `heard` to `meant` fixing a spelling, not changing what is said?"""
    if heard == meant:
        return False
    hs, ms = squash(heard), squash(meant)
    if not hs or not ms or max(len(hs), len(ms)) > 40:
        return False
    if any(c.isdigit() for c in hs) != any(c.isdigit() for c in ms):
        return False  # "two" to "2" is formatting
    words = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?", f"{heard} {meant}".lower())
    if any(w in STOPWORDS for w in words):
        return False  # grammar: a/an, their/there, then/than
    if hs == ms:
        if heard.lower() != meant.lower():
            return True  # spacing or hyphen: "web socket" to "WebSocket"
        # Only the case changed.
        letters = [c for c in meant if c.isalpha()]
        inner = any(c.isupper() for c in meant[1:])
        acronym = len(letters) >= 2 and all(c.isupper() for c in letters)
        if inner or acronym:
            return True  # github to GitHub, api to API
        if meant[:1].isupper() and heard[:1].islower():
            return not at_start and not all_real(heard)
        return False
    if len(hs) < 3 or len(ms) < 3:
        return False
    if _stem(hs) == _stem(ms) or hs.startswith(ms) or ms.startswith(hs):
        return False  # walk, walks, walked; a word cut short or run on
    real = all_real(heard) and all_real(meant)
    if real and _consonants(hs) == _consonants(ms):
        return False  # run/ran, sit/sat, begin/began: a tense, not a spelling
    d = levenshtein(hs, ms) / max(len(hs), len(ms))
    ph, pm = phonetic(heard), phonetic(meant)
    pd = levenshtein(ph, pm) / max(len(ph), len(pm), 1)
    if real:
        # Two real words: only when they sound alike. A synonym does not.
        return (d <= 0.34 and pd <= 0.34) or (ph == pm and d <= 0.6)
    return d <= 0.25 or (d <= 0.5 and pd <= 0.34) or (ph == pm and d <= 0.7)


class Correction(tuple):
    """(heard, meant), plus the word before and after `heard` ("^" and "$" at the edges)."""

    def __new__(cls, heard, meant, left="^", right="$"):
        self = super().__new__(cls, (heard, meant))
        self.heard, self.meant, self.left, self.right = heard, meant, left, right
        return self

    def __repr__(self):
        return f"Correction({self.heard!r}, {self.meant!r}, left={self.left!r}, right={self.right!r})"


_WORD = re.compile(r"[^\W_]+(?:['’.\-][^\W_]+)*")
_POSSESSIVE = re.compile(r"['’]s$", re.IGNORECASE)


def changes(before: str, after: str) -> list:
    """Every small word swap from `before` to `after`, as Corrections, judged or not.

    Nothing when the text was reworded: more than three separate swaps, a swap
    of more than three words, or too much of it changed.
    """
    if not before or not after or before == after:
        return []
    bw = list(_WORD.finditer(before))
    aw = list(_WORD.finditer(after))
    if not bw or not aw:
        return []
    btok = [m.group(0) for m in bw]
    atok = [m.group(0) for m in aw]
    ops = difflib.SequenceMatcher(None, [t.lower() for t in btok], [t.lower() for t in atok],
                                  autojunk=False).get_opcodes()

    replaces = [op for op in ops if op[0] == "replace"]
    changed = sum(i2 - i1 for tag, i1, i2, _j1, _j2 in ops if tag in ("replace", "delete"))
    interior = sum(j2 - j1 for k, (tag, i1, i2, j1, j2) in enumerate(ops)
                   if tag == "insert" and 0 < k < len(ops) - 1)
    if len(replaces) > 3 or any(i2 - i1 > 3 or j2 - j1 > 3 for _t, i1, i2, j1, j2 in replaces):
        return []
    if changed > max(1, 0.4 * len(btok)) or changed + interior > max(2, 0.5 * len(btok)):
        return []

    out = []
    for tag, i1, i2, j1, j2 in ops:
        spans = []
        if tag == "replace":
            spans.append((i1, i2, j1, j2))
        elif tag == "equal":
            spans += [(i1 + k, i1 + k + 1, j1 + k, j1 + k + 1)
                      for k in range(i2 - i1) if btok[i1 + k] != atok[j1 + k]]
        for a1, a2, b1, b2 in spans:
            heard = before[bw[a1].start():bw[a2 - 1].end()]
            meant = after[aw[b1].start():aw[b2 - 1].end()]
            ph, pm = _POSSESSIVE.search(heard), _POSSESSIVE.search(meant)
            if ph and pm:
                heard, meant = heard[:ph.start()], meant[:pm.start()]
            fix = Correction(heard, meant, btok[a1 - 1].lower() if a1 > 0 else "^",
                             btok[a2].lower() if a2 < len(btok) else "$")
            lead = before[:bw[a1].start()].rstrip(" \t\"'“‘(")
            fix.at_start = not lead or lead[-1] in ".!?\n"
            out.append(fix)
    return out


def corrections(before: str, after: str) -> list:
    """The spelling corrections that turn `before` into `after`, as [(heard, meant)].

    Each one is a Correction, which unpacks as (heard, meant) and also carries
    the context words. Rewording, added or deleted text, punctuation, tense
    and synonyms give nothing. When in doubt, nothing: a miss costs one more
    fix, a false entry costs every later dictation.
    """
    return [c for c in changes(before, after) if is_spelling_fix(c.heard, c.meant, c.at_start)]


# ---- the store -------------------------------------------------------------

def store_path() -> Path:
    return home() / "learned.json"


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


_lock = threading.Lock()


@contextmanager
def _locked():
    """One writer at a time, across threads and across the settings app."""
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _lock:
        fd = os.open(path.with_name(".learned.json.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def _read():
    try:
        data = json.loads(store_path().read_text())
        entries = data.get("entries", []) if isinstance(data, dict) else []
        return [e for e in entries if isinstance(e, dict) and e.get("heard") and e.get("meant")]
    except (OSError, ValueError):
        return []


def _write(entries):
    path = store_path()
    tmp = path.with_name(f".learned.json.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "entries": entries}, f, indent=1, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _same_context(e, left, right):
    return (e.get("left"), e.get("right")) == (left, right)


def record(fix: Correction, app: str = None) -> dict:
    """Store one correction. Returns the entry it made, counted or rejected."""
    heard, meant = fix.heard.strip(), fix.meant.strip()
    gated = all_real(heard)
    left, right = (fix.left, fix.right) if gated else (None, None)
    with _locked():
        entries = _read()
        same = [e for e in entries if e["heard"].lower() == heard.lower() and e["meant"] == meant
                and (not gated or _same_context(e, left, right))]
        if same:
            e = same[0]
            e.update(count=e.get("count", 1) + 1, last=_now(), app=app or e.get("app"))
            if e.get("state") == "suggested" and (not gated or e["count"] >= ACTIVATE_REAL_AFTER):
                e["state"] = "active" if not _conflicts(entries, e) else "suggested"
        else:
            e = {"id": uuid.uuid4().hex[:8], "heard": heard, "meant": meant, "left": left,
                 "right": right, "count": 1, "first": _now(), "last": _now(), "app": app,
                 "state": "suggested" if gated and ACTIVATE_REAL_AFTER > 1 else "active"}
            if e["state"] == "active" and _conflicts(entries, e):
                e["state"] = "suggested"
            entries.append(e)
        _write(entries)
        return e


def revert(heard: str, meant: str) -> list:
    """The user put back what learned entries took out: reject them for good."""
    hit = []
    with _locked():
        entries = _read()
        for e in entries:
            if (e.get("state") != "rejected" and e["meant"].lower() == heard.strip().lower()
                    and e["heard"].lower() == meant.strip().lower()):
                e.update(state="rejected", last=_now())
                hit.append(dict(e))
        if hit:
            _write(entries)
    return hit


def _conflicts(entries, e):
    """Another active entry already rewrites the same words to something else."""
    return any(o is not e and o.get("state") == "active" and o["heard"].lower() == e["heard"].lower()
               and o["meant"] != e["meant"] and _same_context(o, e.get("left"), e.get("right"))
               for o in entries)


# ---- for a settings app ----------------------------------------------------

def list_entries() -> list:
    return [dict(e) for e in _read()]


def add(heard: str, meant: str, left: str = None, right: str = None) -> dict:
    """An entry the user typed in themselves: active as given."""
    heard, meant = heard.strip(), meant.strip()
    if not heard or not meant or heard == meant:
        raise ValueError("heard and meant must be two different spellings")
    with _locked():
        entries = _read()
        for e in entries:
            if e["heard"].lower() == heard.lower() and _same_context(e, left, right):
                e.update(meant=meant, state="active", last=_now())
                _write(entries)
                return dict(e)
        e = {"id": uuid.uuid4().hex[:8], "heard": heard, "meant": meant, "left": left,
             "right": right, "count": 0, "first": _now(), "last": _now(), "app": None,
             "state": "active"}
        entries.append(e)
        _write(entries)
        return dict(e)


def _set(entry_id, **changes):
    with _locked():
        entries = _read()
        for e in entries:
            if e.get("id") == entry_id:
                e.update(changes, last=_now())
                _write(entries)
                return True
    return False


def remove(entry_id: str) -> bool:
    with _locked():
        entries = _read()
        kept = [e for e in entries if e.get("id") != entry_id]
        if len(kept) == len(entries):
            return False
        _write(kept)
        return True


def reject(entry_id: str) -> bool:
    return _set(entry_id, state="rejected")


def activate(entry_id: str) -> bool:
    return _set(entry_id, state="active")


# ---- applying what was learned ---------------------------------------------

_cache = {"stamp": None, "rules": [], "terms": []}


def _phrase(words: str) -> str:
    return r"\s+".join(re.escape(w) for w in words.split())


def _compile(entries):
    rules = []
    active = [e for e in entries if e.get("state") == "active"]
    for e in sorted(active, key=lambda e: len(e["heard"]), reverse=True):
        heard, left, right = e["heard"], e.get("left"), e.get("right")
        h = rf"(?P<h>{_phrase(heard)})"
        if left is None and right is None:
            pattern = rf"(?<![\w'’\-]){h}(?![\w\-])"
        else:
            lp = r"^(?P<l>\W*)" if left == "^" else rf"(?<![\w'’\-])(?P<l>{_phrase(left)}\W+)"
            rp = r"(?P<r>\W*)$" if right == "$" else rf"(?P<r>\W+{_phrase(right)})(?![\w\-])"
            pattern = lp + h + rp
        try:
            rules.append((re.compile(pattern, re.IGNORECASE), e["meant"]))
        except re.error:
            continue
    seen, terms = set(), []
    for e in active:
        m = e["meant"]
        if m not in seen and not (m.islower() and all_real(m)):
            seen.add(m)
            terms.append(m)
    return rules, terms


def _load():
    try:
        st = store_path().stat()
        stamp = (str(store_path()), st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        stamp = None
    if stamp != _cache["stamp"]:
        _cache["rules"], _cache["terms"] = _compile(_read()) if stamp else ([], [])
        _cache["stamp"] = stamp
    return _cache


def _cased(meant, matched):
    if meant.islower() and matched[:1].isupper():
        return meant[:1].upper() + meant[1:]
    return meant


def apply(text: str) -> str:
    """Rewrite with every active entry: whole words, any case, longest first."""
    for pattern, meant in _load()["rules"]:
        def swap(m, meant=meant):
            out = _cased(meant, m.group("h"))
            if "l" in m.groupdict():
                return m.group("l") + out + m.group("r")
            return out
        text = pattern.sub(swap, text)
    return text


def terms() -> list:
    """The active spellings, for Whisper's prompt. Plain lower-case words are left out."""
    return list(_load()["terms"])


# ---- watching a text box after a paste --------------------------------------

def _region(text, base, start, end):
    """The part of `text` that grew from base[start:end], found by what did not change around it."""
    prefix_len, suffix_len = start, len(base) - end
    cp = 0
    limit = min(prefix_len, len(text))
    while cp < limit and text[cp] == base[cp]:
        cp += 1
    cs = 0
    limit = min(suffix_len, len(text) - cp)
    while cs < limit and text[-1 - cs] == base[-1 - cs]:
        cs += 1
    return text[cp:len(text) - cs]


def _similar(a, b):
    aw, bw = squash_words(a), squash_words(b)
    if not aw or not bw:
        return 0.0
    return difflib.SequenceMatcher(None, aw, bw, autojunk=False).ratio()


def squash_words(s):
    return [w.lower() for w in _WORD.findall(s)]


def _locate(text, pasted, caret):
    """Where the paste landed: the copy that ends nearest the caret."""
    spots, i = [], text.find(pasted)
    while i >= 0:
        spots.append(i)
        i = text.find(pasted, i + 1)
    if not spots:
        return None
    if caret is None:
        return spots[-1]
    return min(spots, key=lambda s: abs(s + len(pasted) - caret))


def watch(pasted: str, field_ref, stop: threading.Event = None, *, reader=None, app: str = None,
          seconds: float = WATCH_SECONDS, interval: float = WATCH_INTERVAL,
          appear: float = APPEAR_SECONDS, save: bool = True,
          clock=time.monotonic, sleep=time.sleep) -> list:
    """Follow one text box after a paste and learn the user's fixes.

    `field_ref` is the field.Field read before the paste, or its `item`.
    `stop` is set by the daemon when a new dictation starts. Runs until the
    box is emptied (sent), the pasted text is gone from it, the box itself is
    gone, `stop` is set, or `seconds` pass. Returns the corrections learned.
    """
    pasted = pasted.strip()
    item = getattr(field_ref, "item", field_ref)
    app = app or getattr(field_ref, "app", None)
    if not pasted or not item or getattr(field_ref, "secret", False):
        return []
    if reader is None:
        import field
        reader = lambda: field.read(item, app=app)  # noqa: E731

    def stopped():
        return stop is not None and stop.is_set()

    start = clock()
    base = spot = None
    while clock() - start < appear and not stopped():
        f = reader()
        if f.secret:
            return []
        there = richtext.find(pasted, f.text) if f.known and f.text else None
        if there:
            pasted = there      # a real list keeps its numbers out of the text
            base, spot = f.text, _locate(f.text, pasted, f.caret)
            break
        sleep(interval)
    if base is None:
        return []

    last, missed = pasted, 0
    while clock() - start < seconds and not stopped():
        sleep(interval)
        if stopped():
            break
        f = reader()
        if f.secret:
            break
        if not f.known or f.text is None:
            missed += 1            # a busy app answers late now and then
            if missed > MISSES:
                break
            continue
        missed = 0
        if not f.text.strip():
            break  # sent or cleared: the version before is the final one
        region = _region(f.text, base, spot, spot + len(pasted))
        if _similar(region, pasted) < 0.5:
            break  # the pasted text is gone, so its fixes cannot be told apart
        last = region

    found, undone = [], 0
    for fix in changes(pasted, last):
        try:
            if save and revert(fix.heard, fix.meant):
                undone += 1
                continue
            if is_spelling_fix(fix.heard, fix.meant, fix.at_start):
                found.append(fix)
                if save:
                    record(fix, app)
        except OSError as e:
            log(f"learn: could not save: {type(e).__name__}")
    if found or undone:
        log(f"learn: {len(found)} correction(s) noted, {undone} rejected")
    return found
