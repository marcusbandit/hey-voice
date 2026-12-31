#!/usr/bin/env python3
"""Statistics on what the user says: a store of every dictation and a summary of it.

The daemon calls record() after each dictation. backfill() fills the store from
the user journal and the saved clips. summary() returns one dict for a dashboard.

Standard library only at import time, because the daemon imports this module.
numpy and faster_whisper are only needed by the VAD worker that backfill starts.

Rows and where their parts come from:

  source "live"     record() from the daemon: everything it passes.
  source "journal"  a "Ns audio -> ... realtime): 'text'" journal line. raw is
                    that text, final is what the paste lines after it typed,
                    lang is the majority of the confidence lines before it, the
                    clip is matched by time and duration. app is unknown.
  source "clip"     a clip older than the journal (the journal only reaches back
                    so far). Time, length and pauses only: there is no text, so
                    these rows count for streaks, the heatmap, hours spoken and
                    pauses, never for anything about words. Some of them were
                    cancelled dictations, which cannot be told apart any more.

Pauses are the silences between Silero VAD speech spans (not the silence
before the first or after the last word). Their word position is an estimate,
because Whisper is not asked for word timings: the words of the text are spread
evenly over the speech time (pauses excluded), the pause lands after the word at
that share, and it moves to a word ending in , . ; : ? ! when one is within two
words, since Whisper punctuates where the speaker stops. The error grows with
length, so summary() only reads pause positions from dictations of at most
PAUSE_WORDS_MAX_WORDS words.

Word metrics read raw (what Whisper heard, after the vocabulary fixes), never
final, because final also has the rules' rewrites (an address in place of "my
mail") and is missing for many rows.
"""

import ast
import json
import math
import os
import re
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import wave
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

SAMPLE_RATE = 16000
MIN_RECORDING_SECONDS = 0.35  # the daemon ignores anything shorter
TYPING_WPM = 40
PAUSE_MIN_SECONDS = 0.3  # shorter gaps are the breaths between words
LONG_PAUSE_SECONDS = 1.5
PAUSE_WORDS_MAX_WORDS = 120
PACE_MIN_SPEECH_SECONDS = 3.0
DISTINCTIVE_DAYS = 30
VAD_WORKERS = 4

STOPWORDS = frozenset("""
a about above after again against all also am an and any are aren't as at be
because been before being below between both but by can can't cannot could
couldn't did didn't do does doesn't doing don't down during each else even ever
few for from further get gets got had hadn't has hasn't have haven't having he
he'd he'll he's her here here's hers herself him himself his how how's i i'd
i'll i'm i've if in into is isn't it it'd it'll it's its itself just let let's
like me more most mustn't my myself no nor not now of off ok okay on once only
or other ought our ours ourselves out over own really right same shan't she
she'd she'll she's should shouldn't so some such than that that's the their
theirs them themselves then there there's these they they'd they'll they're
they've thing things this those though through to too under until up us very
was wasn't we we'd we'll we're we've were weren't what what's when when's where
where's which while who who's whom why why's will with won't would wouldn't yeah
yes you you'd you'll you're you've your yours yourself yourselves
um uh uhm erm er hmm mm ah eh oh
going gonna want wanna one also maybe actually basically literally kind sort
""".split())

FILLERS = {
    "um": r"\bu+h*m+\b",
    "uh": r"\bu+h+\b",
    "erm": r"\ber+m\b",
    "er": r"\ber\b",
    "hmm": r"\bh+m+\b",
    "ah": r"\bah\b",
    "basically": r"\bbasically\b",
    "actually": r"\bactually\b",
    "literally": r"\bliterally\b",
    "you know": r"\byou know\b",
    "kind of": r"\bkind of\b",
    "sort of": r"\bsort of\b",
}
FILLER_RES = {k: re.compile(v) for k, v in FILLERS.items()}

CORRECTIONS = [
    r"\bno,? wait\b", r"\bwait,? no\b", r"\bi mean\b", r"\bscratch that\b",
    r"\bor rather\b", r"\bactually,? no\b", r"\bno,? no\b", r"\bsorry,? i meant?\b",
    r"\blet me rephrase\b",
]
CORRECTION_RE = re.compile("|".join(CORRECTIONS))

WORD_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*|\d+(?:[.,]\d+)*")
SENTENCE_END = re.compile(r"[.!?。！？]+(?=\s|$)")
CLAUSE_END = re.compile(r"[,.;:!?。、！？]$")
CLAUSE_SPLIT = re.compile(r"[,.;:!?。、！？()\"]+")
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
CLIP_NAME = re.compile(r"^(\d{8}-\d{6})(?:-(\d+))?\.wav$")

JOURNAL_LINE = re.compile(
    r"^(?P<ts>\S+) \S+ (?P<ident>[^:\[]+)(?:\[(?P<pid>\d+)\])?: (?P<msg>.*)$")
AUDIO_LINE = re.compile(
    r"^\[gvoice [\d:]+\] (?P<dur>[\d.]+)s audio -> (?P<el>[\d.]+)s transcribe "
    r"\([\d.]+x realtime\): (?P<text>.*)$")
PASTE_LINE = re.compile(r"^\[gvoice [\d:]+\] (?:pasted \([^)]*\)[^:]*|typed): (?P<text>.*)$")
CONFIDENCE_LINE = re.compile(r"^\[gvoice [\d:]+\] confidence \[(?P<lang>[\w-]+)\]")
RELEASE_LINE = re.compile(r"^\[gvoice [\d:]+\] release to text in ")
CANCEL_LINE = re.compile(r"^\[gvoice [\d:]+\] .*\bcancel", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS dictations (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    at REAL NOT NULL,
    seconds REAL NOT NULL,
    lang TEXT,
    raw TEXT,
    final TEXT,
    app TEXT,
    clip TEXT,
    source TEXT NOT NULL,
    pauses TEXT,
    speech_seconds REAL,
    vad TEXT,
    added REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS dictations_at ON dictations(at);
CREATE INDEX IF NOT EXISTS dictations_vad ON dictations(vad);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS forgotten (key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS daily (day TEXT PRIMARY KEY, blob TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS bump_ins AFTER INSERT ON dictations BEGIN
    INSERT INTO meta VALUES ('version', '1')
    ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + 1; DELETE FROM daily WHERE day = date(NEW.at, 'unixepoch', 'localtime'); END;
CREATE TRIGGER IF NOT EXISTS bump_upd AFTER UPDATE ON dictations BEGIN
    INSERT INTO meta VALUES ('version', '1')
    ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + 1; DELETE FROM daily WHERE day IN (date(OLD.at, 'unixepoch', 'localtime'), date(NEW.at, 'unixepoch', 'localtime')); END;
CREATE TRIGGER IF NOT EXISTS bump_del AFTER DELETE ON dictations BEGIN
    INSERT INTO meta VALUES ('version', '1')
    ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + 1; DELETE FROM daily WHERE day = date(OLD.at, 'unixepoch', 'localtime'); END;
"""

_ready = set()
_ready_lock = threading.Lock()


def log(*a):
    print("[speechstats]", *a, file=sys.stderr, flush=True)


def home() -> Path:
    return Path(os.environ.get("GVOICE_HOME", Path.home() / ".local/share/gvoice"))


def db_path() -> Path:
    return home() / "speech.db"


def connect() -> sqlite3.Connection:
    path = db_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    con.execute("PRAGMA busy_timeout = 30000")
    con.execute("PRAGMA secure_delete = ON")
    with _ready_lock:
        if str(path) not in _ready:
            os.chmod(path, 0o600)
            con.execute("PRAGMA journal_mode = WAL")
            con.executescript(SCHEMA)
            _ready.add(str(path))
    return con


# ---------------------------------------------------------------- text helpers

def term_uses(terms, days: int = 60) -> dict:
    """{term: how many dictations of the last days typed it}, for the terms that were."""
    db = connect()
    try:
        texts = [r[0] for r in db.execute("SELECT final FROM dictations WHERE final IS NOT NULL AND at > ?",
                                          (time.time() - days * 86400,))]
    finally:
        db.close()
    uses = {}
    for term in set(terms):
        whole = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)")
        count = sum(1 for text in texts if term in text and whole.search(text))
        if count:
            uses[term] = count
    return uses


def is_cjk(text: str | None) -> bool:
    if not text:
        return False
    chars = len(text.replace(" ", ""))
    return chars > 0 and len(CJK_RE.findall(text)) / chars > 0.3


def words_of(text: str) -> list[str]:
    return WORD_RE.findall(text.lower().replace("\u2019", "'"))


def sentences_of(text: str) -> list[int]:
    """Words per sentence, by Whisper's punctuation."""
    out = []
    for part in SENTENCE_END.split(text):
        n = len(words_of(part))
        if n:
            out.append(n)
    return out


def clip_key(clip) -> str | None:
    return Path(clip).name if clip else None


def clip_time(name: str) -> float | None:
    m = CLIP_NAME.match(name)
    if not m:
        return None
    return time.mktime(time.strptime(m.group(1), "%Y%m%d-%H%M%S"))


def wav_seconds(path) -> float | None:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / w.getframerate()
    except Exception:
        return None


# ---------------------------------------------------------------- pauses

def pauses_from_spans(spans, raw: str | None):
    """(pauses, speech_seconds) from VAD spans in samples at 16 kHz.

    after_word_index points into raw.split(), and is an estimate: see the
    module docstring.
    """
    spans = sorted((int(s["start"]), int(s["end"])) for s in spans or [])
    if not spans:
        return [], 0.0
    lengths = [max(0, e - s) for s, e in spans]
    speech = sum(lengths)
    tokens = raw.split() if raw and not is_cjk(raw) else []
    pauses = []
    before = 0
    for i in range(len(spans) - 1):
        before += lengths[i]
        gap = spans[i + 1][0] - spans[i][1]
        if gap <= 0:
            continue
        index = None
        if len(tokens) >= 2 and speech > 0:
            guess = min(len(tokens) - 1, max(0, round(len(tokens) * before / speech) - 1))
            near = [j for j in range(max(0, guess - 2), min(len(tokens), guess + 3))
                    if CLAUSE_END.search(tokens[j])]
            index = min(near, key=lambda j: (abs(j - guess), j)) if near else guess
            if index >= len(tokens) - 1:
                index = len(tokens) - 2
        pauses.append({"after_word_index": index,
                       "start_s": round(spans[i][1] / SAMPLE_RATE, 3),
                       "seconds": round(gap / SAMPLE_RATE, 3)})
    return pauses, round(speech / SAMPLE_RATE, 3)


# ---------------------------------------------------------------- writing

def record(at, seconds, raw, final, app, lang, clip, spans=None):
    """Store one live dictation. Never raises; returns the row id or None.

    at is the unix time the recording started, seconds its audio length.
    spans is speech_spans()'s [{start, end}, ...] in samples, or None, in which
    case the next backfill measures the clip if there is one.
    """
    try:
        if spans is not None:
            pauses, speech = pauses_from_spans(spans, raw)
            pauses, vad = json.dumps(pauses), "ok"
        else:
            pauses, speech, vad = None, None, ("pending" if clip else None)
        key = clip_key(clip) or f"live-{float(at):.3f}"
        con = connect()
        try:
            if con.execute("SELECT 1 FROM forgotten WHERE key = ?", (key,)).fetchone():
                return None
            cur = con.execute(
                "INSERT OR IGNORE INTO dictations (key, at, seconds, lang, raw, final, app,"
                " clip, source, pauses, speech_seconds, vad, added)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, float(at), float(seconds), lang, raw, final, app,
                 str(clip) if clip else None, "live", pauses, speech, vad, time.time()))
            return cur.lastrowid if cur.rowcount else None
        finally:
            con.close()
    except Exception as e:
        try:
            log("record failed:", type(e).__name__, e)
        except Exception:
            pass
        return None


def forget(row_id=None, everything=False) -> int:
    con = connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        if everything:
            n = con.execute("SELECT COUNT(*) FROM dictations").fetchone()[0]
            con.execute("DELETE FROM dictations")
            con.execute("DELETE FROM daily")
            con.execute("INSERT OR REPLACE INTO meta VALUES ('forgotten_before', ?)",
                        (str(time.time()),))
        else:
            keys = con.execute("SELECT key FROM dictations WHERE id = ?", (row_id,)).fetchall()
            n = len(keys)
            con.executemany("INSERT OR IGNORE INTO forgotten VALUES (?)", keys)
            con.execute("DELETE FROM dictations WHERE id = ?", (row_id,))
        con.execute("DELETE FROM meta WHERE k LIKE 'summary:%'")
        con.execute("COMMIT")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return n
    finally:
        con.close()


# ---------------------------------------------------------------- backfill

def read_journal() -> list[str]:
    out = subprocess.run(
        ["journalctl", "--user", "-u", "gvoice", "-o", "short-iso", "--no-pager"],
        capture_output=True, text=True, errors="replace")
    return out.stdout.splitlines()


def parse_journal(lines) -> dict:
    """Dictations from journal lines, plus what the clip matcher needs.

    A paste before a dictation's line belongs to it (streaming types pieces
    while the key is held), as does the paste right after it. "release to text"
    closes a dictation; one that types nothing is closed after 10 s.
    """
    dictations, cancels = [], []
    pending, langs = [], Counter()
    current, current_t = None, 0.0
    first = None
    for line in lines:
        m = JOURNAL_LINE.match(line)
        if not m or not m.group("ident").startswith("voice-daemon"):
            continue
        try:
            t = datetime.fromisoformat(m.group("ts")).timestamp()
        except ValueError:
            continue
        if first is None:
            first = t
        msg = m.group("msg")
        if current is not None and t - current_t > 10:
            current = None
        if (a := AUDIO_LINE.match(msg)):
            try:
                text = ast.literal_eval(a.group("text"))
            except Exception:
                continue
            if not isinstance(text, str):
                continue
            current = {"t": t, "seconds": float(a.group("dur")), "elapsed": float(a.group("el")),
                       "raw": text, "pastes": pending,
                       "lang": langs.most_common(1)[0][0] if langs else None,
                       "pid": m.group("pid")}
            current_t = t
            dictations.append(current)
            pending, langs = [], Counter()
        elif (p := PASTE_LINE.match(msg)):
            try:
                text = ast.literal_eval(p.group("text"))
            except Exception:
                continue
            (current["pastes"] if current is not None else pending).append(text)
        elif (c := CONFIDENCE_LINE.match(msg)):
            langs[c.group("lang")] += 1
        elif RELEASE_LINE.match(msg):
            current = None
        elif CANCEL_LINE.match(msg):
            cancels.append(t)
    for d in dictations:
        d["final"] = " ".join(x for x in d.pop("pastes") if x) or None
    return {"dictations": dictations, "first": first, "cancels": cancels}


def list_clips() -> list[dict]:
    clips = []
    for path in sorted((home() / "clips").glob("*.wav")):
        stamp = clip_time(path.name)
        if stamp is None:
            continue
        clips.append({"path": str(path), "name": path.name, "stamp": stamp,
                      "seconds": wav_seconds(path)})
    return clips


def match_clips(dictations, clips):
    """Pair journal dictations with clips: same length to 0.1 s, saved just
    before the transcript line (by the transcription time it reports)."""
    by_second = defaultdict(list)
    for c in clips:
        by_second[int(c["stamp"])].append(c)
    used = set()
    for d in dictations:
        expect = d["t"] - d["elapsed"]
        best = None
        for s in range(int(expect) - 15, int(d["t"]) + 2):
            for c in by_second.get(s, ()):
                if c["name"] in used or c["seconds"] is None:
                    continue
                if abs(c["seconds"] - d["seconds"]) > 0.06:
                    continue
                score = abs(c["stamp"] - expect)
                if best is None or score < best[0]:
                    best = (score, c)
        d["clip"] = None
        if best:
            used.add(best[1]["name"])
            d["clip"] = best[1]
    return used


def backfill(vad=True, workers=VAD_WORKERS, journal_lines=None) -> dict:
    """Import the journal and old clips, then measure pauses. Safe to rerun."""
    started = time.time()
    parsed = parse_journal(journal_lines if journal_lines is not None else read_journal())
    dictations, first = parsed["dictations"], parsed["first"]
    clips = list_clips()
    used = match_clips(dictations, clips)
    report = Counter()
    report["journal_dictations"] = len(dictations)
    report["clips"] = len(clips)
    unmatched = Counter()

    con = connect()
    try:
        forgotten = {k for (k,) in con.execute("SELECT key FROM forgotten")}
        row = con.execute("SELECT v FROM meta WHERE k = 'forgotten_before'").fetchone()
        cutoff = float(row[0]) if row else 0.0
        live = [(a, s) for a, s in con.execute(
            "SELECT at, seconds FROM dictations WHERE source = 'live'")]
        live.sort()

        def near_live(at, seconds):
            import bisect
            i = bisect.bisect_left(live, (at - 10, -1))
            while i < len(live) and live[i][0] <= at + 10:
                if abs(live[i][1] - seconds) < 0.15:
                    return True
                i += 1
            return False

        rows = []
        for d in dictations:
            c = d["clip"]
            at = (c["stamp"] if c else d["t"] - d["elapsed"]) - d["seconds"]
            key = c["name"] if c else f"journal-{d['t']:.0f}-{d['seconds']:.1f}"
            if not c:
                report["journal_without_clip"] += 1
            if key in forgotten or at < cutoff or near_live(at, d["seconds"]):
                report["skipped_known_or_forgotten"] += 1
                continue
            rows.append((key, at, d["seconds"], d["lang"], d["raw"], d["final"], None,
                         c["path"] if c else None, "journal", None, None,
                         "pending" if c else None, time.time()))
        for c in clips:
            if c["name"] in used:
                continue
            if c["seconds"] is None:
                unmatched["unreadable wav"] += 1
                continue
            if c["seconds"] < MIN_RECORDING_SECONDS:
                unmatched["shorter than the daemon accepts"] += 1
                continue
            if first is not None and c["stamp"] >= first:
                end = c["stamp"]
                if any(end - 5 <= t <= end + 300 for t in parsed["cancels"]):
                    unmatched["cancelled near the clip (journal says so)"] += 1
                else:
                    unmatched["no transcript line in the journal"] += 1
                continue
            if c["name"] in forgotten or c["stamp"] - c["seconds"] < cutoff:
                continue
            rows.append((c["name"], c["stamp"] - c["seconds"], c["seconds"], None, None, None,
                         None, c["path"], "clip", None, None, "pending", time.time()))
        con.execute("BEGIN IMMEDIATE")
        cur = con.executemany(
            "INSERT OR IGNORE INTO dictations (key, at, seconds, lang, raw, final, app, clip,"
            " source, pauses, speech_seconds, vad, added) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows)
        inserted = max(cur.rowcount, 0)
        con.execute("COMMIT")
        report["rows_inserted"] = inserted
        report["rows_already_there"] = len(rows) - inserted
    finally:
        con.close()
    report["clips_not_imported"] = dict(unmatched)
    report["clips_before_journal_imported_without_text"] = sum(
        1 for r in rows if r[8] == "clip")
    if vad:
        report.update(measure_pauses(workers))
    report["seconds"] = round(time.time() - started, 1)
    return dict(report)


def measure_pauses(workers=VAD_WORKERS) -> dict:
    """Run Silero VAD over every pending clip, in low-priority worker processes."""
    con = connect()
    try:
        todo = con.execute(
            "SELECT id, clip, raw FROM dictations WHERE vad = 'pending'").fetchall()
    finally:
        con.close()
    if not todo:
        return {"vad_measured": 0, "vad_missing": 0, "vad_failed": 0}
    raw_of = {clip: (rid, raw) for rid, clip, raw in todo}
    missing = [rid for rid, clip, _ in todo if not Path(clip).exists()]
    paths = [(os.path.getsize(c), c) for _, c, _ in todo if Path(c).exists()]
    paths.sort(reverse=True)
    shares = [[] for _ in range(max(1, workers))]
    loads = [0] * len(shares)
    for size, path in paths:
        i = loads.index(min(loads))
        shares[i].append(path)
        loads[i] += size

    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
               MKL_NUM_THREADS="1", PYTHONUNBUFFERED="1")
    cmd = ["nice", "-n", "19", "ionice", "-c3", "uv", "run", "-q", "--no-project",
           "--with", "faster-whisper", "--with", "numpy", "python", "-I",
           str(Path(__file__).resolve()), "_vad"]
    procs = []
    for share in shares:
        if not share:
            continue
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, env=env)
        threading.Thread(target=_feed, args=(p, share), daemon=True).start()
        procs.append(p)

    results = []
    lock = threading.Lock()

    def drain(p):
        for line in p.stdout:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            with lock:
                results.append(item)

    readers = [threading.Thread(target=drain, args=(p,), daemon=True) for p in procs]
    for r in readers:
        r.start()
    counts = Counter(vad_missing=len(missing))
    con = connect()
    try:
        con.executemany("UPDATE dictations SET vad = 'missing' WHERE id = ?",
                        [(i,) for i in missing])
        total, done, last = len(paths), 0, time.time()
        while True:
            alive = any(r.is_alive() for r in readers)
            with lock:
                batch, results[:] = results[:], []
            if batch:
                updates, failed = [], []
                for item in batch:
                    rid, raw = raw_of[item["path"]]
                    if "error" in item:
                        failed.append((rid,))
                        continue
                    spans = [{"start": s, "end": e} for s, e in item["spans"]]
                    pauses, speech = pauses_from_spans(spans, raw)
                    updates.append((json.dumps(pauses), speech, rid))
                con.execute("BEGIN IMMEDIATE")
                con.executemany("UPDATE dictations SET pauses = ?, speech_seconds = ?,"
                                " vad = 'ok' WHERE id = ?", updates)
                con.executemany("UPDATE dictations SET vad = 'error' WHERE id = ?", failed)
                con.execute("COMMIT")
                counts["vad_measured"] += len(updates)
                counts["vad_failed"] += len(failed)
                done += len(batch)
                if time.time() - last > 30:
                    log(f"vad {done}/{total}")
                    last = time.time()
            if not alive and not batch:
                break
            time.sleep(0.5)
    finally:
        con.close()
    for p in procs:
        p.wait()
    counts["vad_not_returned"] = len(paths) - counts["vad_measured"] - counts["vad_failed"]
    return dict(counts)


def _feed(proc, paths):
    try:
        for path in paths:
            proc.stdin.write(path + "\n")
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass


def _vad_worker():
    """Read clip paths on stdin, write {path, spans} lines. Same VAD settings
    and DC blocking as the daemon's speech_spans."""
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    opts = VadOptions(min_silence_duration_ms=100, min_speech_duration_ms=100, speech_pad_ms=0)
    window = 401
    for line in sys.stdin:
        path = line.strip()
        if not path:
            continue
        try:
            with wave.open(path, "rb") as w:
                x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
            x = x.astype(np.float32) / 32768.0
            if x.size < window:
                x = (x - x.mean()).astype(np.float32)
            else:
                pad = (window - 1) // 2
                cum = np.concatenate(([0.0], np.cumsum(np.pad(x, (pad, pad), mode="edge"),
                                                        dtype=np.float64)))
                x = (x - ((cum[window:] - cum[:-window]) / window)[:x.size]).astype(np.float32)
            spans = get_speech_timestamps(x, opts) if x.size else []
            out = {"path": path, "spans": [[s["start"], s["end"]] for s in spans]}
        except Exception as e:
            out = {"path": path, "error": type(e).__name__}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


# ---------------------------------------------------------------- summary
#
# Everything summary() needs from one day's dictations is folded into a "day
# blob" once and kept in the daily table. Triggers drop a day's blob whenever a
# row of that day changes, so only today's is rebuilt after a dictation, and a
# summary is a merge of small dicts.

DAY_SQL = "date(at, 'unixepoch', 'localtime')"


def _median(values):
    return round(statistics.median(values), 2) if values else None


def _pct(values, q):
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1)], 2)


def _buckets(values, edges):
    s = sorted(values)
    import bisect
    out = []
    for lo, hi in zip(edges, edges[1:] + [None]):
        a = bisect.bisect_left(s, lo)
        b = len(s) if hi is None else bisect.bisect_left(s, hi)
        out.append({"from": lo, "to": hi, "count": b - a})
    return out


def _week(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _ngrams(raw: str, counts: Counter):
    for part in CLAUSE_SPLIT.split(raw.lower().replace("\u2019", "'")):
        tokens = words_of(part)
        n_tok = len(tokens)
        for i in range(n_tok - 1):
            first = tokens[i]
            if first in STOPWORDS or first.isdigit():
                continue
            for n in (2, 3, 4):
                if i + n > n_tok:
                    break
                last = tokens[i + n - 1]
                if last in STOPWORDS or last.isdigit():
                    continue
                counts[" ".join(tokens[i:i + n])] += 1


def _day_blob(rows) -> dict:
    """Partial aggregates of one day's rows: (id, at, seconds, raw, app, pauses, speech)."""
    hours = [0] * 24
    apps, wc, ng, opening, fill, pw = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
    secs, wpd, sent, pace, pz = [], [], [], [], []
    b = {"n": 0, "text": 0, "cjk": 0, "words": 0, "audio_s": 0.0, "audio_text_s": 0.0,
         "corr": 0, "corr_rows": 0, "pace_words": 0, "pace_speech": 0.0,
         "pz_rows": 0, "speech_s": 0.0, "pw_rows": 0, "longest_sent": None, "longest_pause": None}
    for rid, at, seconds, raw, app, pauses, speech in rows:
        b["n"] += 1
        b["audio_s"] += seconds
        secs.append(round(seconds, 2))
        hours[datetime.fromtimestamp(at).hour] += 1
        if app:
            apps[app] += 1
        words = []
        if raw is not None and is_cjk(raw):
            b["cjk"] += 1
        elif raw is not None:
            words = words_of(raw)
            n = len(words)
            b["text"] += 1
            b["words"] += n
            b["audio_text_s"] += seconds
            wpd.append(n)
            wc.update(w for w in words if not w.isdigit())
            if words:
                opening[words[0]] += 1
            _ngrams(raw, ng)
            for length in sentences_of(raw):
                sent.append(length)
                if b["longest_sent"] is None or length > b["longest_sent"][0]:
                    b["longest_sent"] = [length, rid]
            low = " ".join(words)
            for name, rx in FILLER_RES.items():
                k = len(rx.findall(low))
                if k:
                    fill[name] += k
            c = len(CORRECTION_RE.findall(raw.lower()))
            if c:
                b["corr"] += c
                b["corr_rows"] += 1
            if speech and speech >= PACE_MIN_SPEECH_SECONDS and n:
                pace.append(round(n / speech * 60, 1))
                b["pace_words"] += n
                b["pace_speech"] += speech
        if pauses is not None:
            b["pz_rows"] += 1
            b["speech_s"] += speech or 0.0
            tokens = raw.split() if words and len(words) <= PAUSE_WORDS_MAX_WORDS else None
            if tokens:
                b["pw_rows"] += 1
            for p in json.loads(pauses):
                s = p["seconds"]
                if s < PAUSE_MIN_SECONDS:
                    continue
                pz.append(s)
                if b["longest_pause"] is None or s > b["longest_pause"][0]:
                    b["longest_pause"] = [s, rid]
                i = p.get("after_word_index")
                if s >= LONG_PAUSE_SECONDS and tokens and i is not None and 0 <= i < len(tokens):
                    w = words_of(tokens[i])
                    if w:
                        pw[w[-1]] += 1
    b.update(hours=hours, apps=apps, wc=wc, ng=ng, open=opening, fill=fill, pw=pw,
             secs=secs, wpd=wpd, sent=sent, pace=pace, pz=pz)
    return b


def _load_days(con) -> dict:
    """{date: blob} for every day with dictations, building missing blobs."""
    days = [d for (d,) in con.execute(f"SELECT DISTINCT {DAY_SQL} FROM dictations")]
    blobs = {d: json.loads(v) for d, v in con.execute("SELECT day, blob FROM daily")}
    missing = [d for d in days if d not in blobs]
    if missing:
        con.execute("BEGIN IMMEDIATE")
        try:
            grouped = defaultdict(list)
            marks = ",".join("?" * len(missing))
            for row in con.execute(
                    f"SELECT {DAY_SQL}, id, at, seconds, raw, app, pauses, speech_seconds"
                    f" FROM dictations WHERE {DAY_SQL} IN ({marks}) ORDER BY at", missing):
                grouped[row[0]].append(row[1:])
            for d, rows in grouped.items():
                blob = _day_blob(rows)
                con.execute("INSERT OR REPLACE INTO daily VALUES (?, ?)", (d, json.dumps(blob)))
                blobs[d] = json.loads(json.dumps(blob))
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    keep = set(days)
    return {date.fromisoformat(d): b for d, b in blobs.items() if d in keep}


def _merge(blobs, key) -> Counter:
    total = Counter()
    for b in blobs:
        total.update(b[key])
    return total


def _top_phrases(counts: Counter, limit=25):
    top = [(g, c) for g, c in counts.most_common(limit * 6) if c >= 3]
    kept = []
    for g, c in top:
        # A phrase that is nearly always part of a longer one is the same phrase.
        if any(g != k and f" {g} " in f" {k} " and kc >= 0.8 * c for k, kc in top):
            continue
        if len(set(g.split())) == 1:
            continue
        kept.append({"phrase": g, "count": c})
        if len(kept) == limit:
            break
    return kept


def _distinctive(recent: Counter, older: Counter, limit=20):
    nr, no = sum(recent.values()), sum(older.values())
    if nr < 1000 or no < 1000:
        return None
    vocab = len(set(recent) | set(older))
    out = []
    for w, c in recent.items():
        if c < 5 or w in STOPWORDS:
            continue
        o = older.get(w, 0)
        # Log odds ratio with add-one smoothing, divided by its standard error.
        lr = math.log((c + 1) / (nr + vocab)) - math.log((o + 1) / (no + vocab))
        z = lr / math.sqrt(1 / (c + 1) + 1 / (o + 1))
        if z > 2:
            out.append((z, w, c, o))
    out.sort(reverse=True)
    return [{"word": w, "recent": c, "before": o, "z": round(z, 2)}
            for z, w, c, o in out[:limit]]


def app_names() -> dict:
    """Window class to the name the launcher shows, from the desktop entries."""
    names = {}
    dirs = [os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share"),
            *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")]
    for folder in reversed(dirs):
        for entry in Path(folder, "applications").glob("*.desktop"):
            try:
                main = entry.read_text(errors="replace").split("[Desktop Entry]", 1)[1].split("\n[", 1)[0]
            except (OSError, IndexError):
                continue
            keys = dict(line.split("=", 1) for line in main.splitlines() if "=" in line)
            if name := keys.get("Name", "").strip():
                for known in (entry.stem, keys.get("StartupWMClass", "").strip()):
                    if known:
                        names[known.lower()] = name
    return names


def summary(days=None) -> dict:
    """One JSON-ready dict for a dashboard. days counts back from today,
    today included. Cached until the store changes or the day turns."""
    con = connect()
    try:
        today = date.today()
        version = (con.execute("SELECT v FROM meta WHERE k = 'version'").fetchone() or ["0"])[0]
        sig = f"{version}|{today.isoformat()}"
        ck = f"summary:{days}"
        row = con.execute("SELECT v FROM meta WHERE k = ?", (ck,)).fetchone()
        if row:
            cached = json.loads(row[0])
            if cached.get("sig") == sig:
                return cached["summary"]
        result = _finish(_load_days(con), today, days)
        try:
            con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                        (ck, json.dumps({"sig": sig, "summary": result})))
        except sqlite3.Error:
            pass
        return result
    finally:
        con.close()


def _finish(all_days: dict, today: date, days) -> dict:
    start = today - timedelta(days=int(days) - 1) if days else None
    inside = {d: b for d, b in all_days.items() if start is None or d >= start}
    blobs = list(inside.values())
    ordered = sorted(inside)
    s = lambda key: sum(b[key] for b in blobs)  # noqa: E731
    cat = lambda key: [v for b in blobs for v in b[key]]  # noqa: E731

    def best(key):
        top = None
        for d, b in inside.items():
            if b[key] and (top is None or b[key][0] > top[0]):
                top = (b[key][0], b[key][1], d)
        return top

    series = []
    if ordered:
        d = start if start is not None and start < ordered[0] else ordered[0]
        while d <= today:
            b = inside.get(d)
            series.append({
                "date": d.isoformat(),
                "dictations": b["n"] if b else 0,
                "words": (b["words"] if b["text"] else None) if b else 0,
                "dictations_without_text": (b["n"] - b["text"] - b["cjk"]) if b else 0,
                "audio_minutes": round(b["audio_s"] / 60, 1) if b else 0,
            })
            d += timedelta(days=1)

    active = set(all_days)
    longest = run = 0
    prev = None
    for d in sorted(active):
        run = run + 1 if prev and d - prev == timedelta(days=1) else 1
        longest = max(longest, run)
        prev = d
    current = 0
    d = today if today in active else today - timedelta(days=1)
    while d in active:
        current += 1
        d -= timedelta(days=1)

    heat = [[0] * 24 for _ in range(7)]
    weekly = defaultdict(lambda: Counter())
    for d, b in inside.items():
        row = heat[d.weekday()]
        for h, n in enumerate(b["hours"]):
            row[h] += n
        w = weekly[_week(d)]
        w["words"] += b["words"]
        w["fillers"] += sum(b["fill"].values())
        w["pace_words"] += b["pace_words"]
        w["pace_speech"] += b["pace_speech"]
        w["pace_n"] += len(b["pace"])

    wc = _merge(blobs, "wc")
    words_total = s("words")
    text_rows = s("text")
    fillers = _merge(blobs, "fill")
    pace = cat("pace")
    pz = cat("pz")
    sent = cat("sent")
    secs = cat("secs")
    wpd = cat("wpd")
    pw = _merge(blobs, "pw")
    apps, names = Counter(), app_names()
    for window, count in _merge(blobs, "apps").items():
        apps[names.get(window.lower(), window)] += count
    speech_total = s("speech_s")
    corr = s("corr")

    cut = today - timedelta(days=DISTINCTIVE_DAYS - 1)
    recent = _merge([b for d, b in all_days.items() if d >= cut], "wc")
    older = _merge([b for d, b in all_days.items() if d < cut], "wc")

    lsent, lpause = best("longest_sent"), best("longest_pause")
    typing_minutes = words_total / TYPING_WPM
    speaking_minutes = s("audio_text_s") / 60
    pw_n = sum(pw.values())

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "days": days,
        "range": {"first": ordered[0].isoformat() if ordered else None,
                  "last": ordered[-1].isoformat() if ordered else None},
        "notes": {
            "word_metrics": "dictations with a transcript (raw text, after vocabulary fixes); "
                            "Japanese and other unspaced text left out",
            "clip_only_rows": "dictations older than the journal have no text; they count for "
                              "dictations, hours, streaks, heatmap and pauses only",
            "fillers": "Whisper drops most um and uh, so those counts are a floor",
            "pause_position": "estimated: words spread evenly over speech time, snapped to "
                              f"punctuation within 2 words; only dictations up to "
                              f"{PAUSE_WORDS_MAX_WORDS} words",
            "sentences": "split on Whisper's . ! ? punctuation",
            "distinctive": f"last {DISTINCTIVE_DAYS} days against all days before, "
                           "whatever the days window",
        },
        "totals": {
            "dictations": s("n"),
            "dictations_with_text": text_rows,
            "dictations_unspaced_language": s("cjk"),
            "words": words_total,
            "hours_spoken": round(s("audio_s") / 3600, 2),
            "time_saved_hours_vs_typing_40wpm": (
                round((typing_minutes - speaking_minutes) / 60, 2) if text_rows else None),
            "time_saved_assumption": f"typing the same words at {TYPING_WPM} words per minute, "
                                     f"minus the audio length, over the {text_rows} dictations "
                                     "with text",
        },
        "streak_days": {"current": current, "longest": longest,
                        "today_counted": today in active},
        "per_day": series,
        "heatmap": {"rows": "weekday, Monday first", "cols": "hour of day, local",
                    "counts": heat},
        "pace_wpm": {
            "median": _median(pace), "n": len(pace),
            "basis": "words over speech time (pauses removed), dictations with at least "
                     f"{PACE_MIN_SPEECH_SECONDS:g}s of speech",
            "weekly": [{"week": w, "wpm": round(v["pace_words"] / v["pace_speech"] * 60, 1),
                        "n": v["pace_n"]}
                       for w, v in sorted(weekly.items()) if v["pace_speech"] > 0],
        },
        "top_words": [{"word": w, "count": c} for w, c in
                      Counter({w: c for w, c in wc.items() if w not in STOPWORDS}).most_common(40)],
        "top_phrases": _top_phrases(_merge(blobs, "ng")),
        "fillers": {
            "counts": dict(fillers.most_common()),
            "per_100_words": round(sum(fillers.values()) / words_total * 100, 2) if words_total else None,
            "words": words_total,
            "weekly": [{"week": w, "per_100_words": round(v["fillers"] / v["words"] * 100, 2),
                        "words": v["words"]}
                       for w, v in sorted(weekly.items()) if v["words"] >= 200],
        },
        "distinctive_last_30_days": _distinctive(recent, older),
        "vocabulary_size": len(wc),
        "sentences": {
            "median_words": _median(sent), "n": len(sent),
            "distribution": _buckets(sent, [1, 3, 6, 10, 15, 20, 30, 50]),
            "longest": ({"words": lsent[0], "id": lsent[1], "date": lsent[2].isoformat()}
                        if lsent else None),
        },
        "pauses": {
            "min_seconds": PAUSE_MIN_SECONDS, "n": len(pz), "dictations": s("pz_rows"),
            "median_seconds": _median(pz), "p90_seconds": _pct(pz, 0.9),
            "per_minute_of_speech": round(len(pz) / speech_total * 60, 2) if speech_total else None,
            "longest": ({"seconds": lpause[0], "id": lpause[1], "date": lpause[2].isoformat()}
                        if lpause else None),
            "distribution": _buckets(pz, [0.3, 0.5, 1, 1.5, 2, 3, 5, 10]),
            "long_pause_seconds": LONG_PAUSE_SECONDS,
            "long_n": sum(1 for p in pz if p >= LONG_PAUSE_SECONDS),
            "words_before_long_pauses": ([{"word": w, "count": c} for w, c in pw.most_common(25)]
                                         if pw_n >= 30 else None),
            "words_before_long_pauses_n": pw_n,
            "words_before_long_pauses_dictations": s("pw_rows"),
        },
        "dictation_length": {
            "median_seconds": _median(secs), "n": len(secs),
            "seconds": _buckets(secs, [0, 5, 15, 30, 60, 120, 300]),
            "median_words": _median(wpd), "words_n": len(wpd),
            "words": _buckets(wpd, [0, 5, 10, 25, 50, 100, 250, 500]),
        },
        "apps": ({"n": sum(apps.values()),
                  "share": [{"app": a, "count": c, "share": round(c / sum(apps.values()), 3)}
                            for a, c in apps.most_common(15)]} if apps else None),
        "openings": [{"word": "I" if w == "i" else w, "count": c} for w, c in _merge(blobs, "open").most_common(15)],
        "corrections": {
            "patterns": CORRECTIONS, "total": corr, "dictations_with_one": s("corr_rows"),
            "per_100_dictations": round(corr / text_rows * 100, 2) if text_rows else None,
            "n": text_rows,
        },
    }


# ---------------------------------------------------------------- CLI

def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="speechstats")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("summary")
    s.add_argument("--days", type=int)
    b = sub.add_parser("backfill")
    b.add_argument("--no-vad", action="store_true")
    f = sub.add_parser("forget")
    f.add_argument("id", nargs="?", type=int)
    f.add_argument("--all", action="store_true")
    sub.add_parser("_vad")
    args = ap.parse_args(argv)
    if args.cmd == "summary":
        print(json.dumps(summary(args.days), indent=1, ensure_ascii=False))
    elif args.cmd == "backfill":
        print(json.dumps(backfill(vad=not args.no_vad), indent=1))
    elif args.cmd == "forget":
        if args.all:
            answer = input('Type "forget everything" to delete every stored dictation: ')
            if answer.strip() != "forget everything":
                print("Nothing deleted.")
                return 1
            print(f"Forgot {forget(everything=True)} dictations.")
        elif args.id is not None:
            n = forget(args.id)
            print(f"Forgot {n} dictation." if n else "No such dictation.")
            return 0 if n else 1
        else:
            ap.error("forget needs an id or --all")
    elif args.cmd == "_vad":
        _vad_worker()
    return 0


if __name__ == "__main__":
    sys.exit(main())
