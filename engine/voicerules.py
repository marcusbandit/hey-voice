"""Everything that changes gvoice's text after Whisper hears it.

Two stages, both reread whenever their files change, so an edit works on the
next sentence without restarting anything:

  vocabulary   Fixed corrections, one per line. Applied as soon as a
               transcript comes back. Also fed to Whisper's prompt.
  rules/*.py   Custom rules: Python that sees the text AND the context (which
               window is focused, which language). Applied right before typing,
               because only then is the window known. Run in filename order.

Both are the user's own and live in ~/.config/gvoice, or in the directory
GVOICE_RULES_HOME names. The rules/ beside this file are the ones everybody
gets, and run first.

voice-daemon imports this file; ./check runs the same code to test it.
"""

import importlib.util
import os
import re
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path

HOME = Path(os.environ.get("GVOICE_RULES_HOME") or os.environ.get("GVOICE_CONFIG") or
            Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "gvoice")
VOCAB_FILE = HOME / "vocabulary"
RULES_DIR = HOME / "rules"
SHARED_RULES_DIR = Path(__file__).resolve().parent / "rules"


def log(*a):
    """Replaced by the daemon with its own logger."""
    print("[voicerules]", *a, file=sys.stderr, flush=True)


@dataclass
class Context:
    """What a rule knows about the moment the text is typed."""
    app: str = ""        # window class, lowercase: "firefox", "discord", "kitty"
    title: str = ""      # window title: "Feed | LinkedIn — Mozilla Firefox"
    lang: str = "en"     # gvoice language setting, like "en-DK"
    window: dict = field(default_factory=dict)  # see desktop.py

    @classmethod
    def from_window(cls, window: dict, lang: str = "en"):
        window = window or {}
        return cls(app=str(window.get("class") or window.get("initialClass") or "").lower(),
                   title=str(window.get("title") or ""), lang=lang or "en", window=window)

    def matches(self, pattern: str) -> bool:
        """Does the app or the title match this regex, case-insensitively?"""
        return bool(re.search(pattern, f"{self.app}\n{self.title}", re.IGNORECASE))


# ---- vocabulary ------------------------------------------------------------

def parse_vocabulary(lines):
    """The vocabulary format. Returns (terms for the prompt, [(regex, replacement)]).

        Wayland                         prompt only: Whisper leans toward this
                                        spelling, nothing is rewritten
        Kubernetes = Cooper Netties     prompt, AND those exact words are always
                                        rewritten (word-bounded, any case)
        you@example.com =~ <regex>        prompt, AND whatever the regex matches
                                        is rewritten (any case)

    Rules run top to bottom, so a later line sees the earlier lines' output.
    """
    terms, rules = [], []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        canonical, sep, rest = line.partition("=")
        canonical = canonical.strip()
        if not canonical:
            continue
        terms.append(canonical)
        if not sep:
            continue
        if rest.startswith("~"):
            try:
                rules.append((re.compile(rest[1:].strip(), re.IGNORECASE), canonical))
            except re.error as e:
                log(f"vocabulary: bad pattern for {canonical!r}: {e}")
            continue
        # The canonical form is rewritten to itself, which is not a no-op: it is
        # case-insensitive, so it also fixes "kubernetes" -> "Kubernetes".
        for alias in (*(a.strip() for a in rest.split(",")), canonical):
            if alias:
                rules.append((re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE), canonical))
    return terms, rules


def always_hinted(lines):
    """The terms under a comment that says "always hinted", down to the next comment or gap."""
    found, on, commenting = [], False, False
    for line in map(str.strip, lines):
        if line.startswith("#"):
            on = "always hinted" in line.lower() or (on and commenting)
        elif not line:
            on = False
        elif on:
            found.append(line.partition("=")[0].strip())
        commenting = line.startswith("#")
    return found


_vocab = {"stamp": None, "terms": [], "rules": [], "first": []}


def vocabulary():
    """(terms, rules), reread if the file changed."""
    try:
        stamp = VOCAB_FILE.stat().st_mtime_ns
    except OSError:
        stamp = None
    if stamp != _vocab["stamp"]:
        lines = VOCAB_FILE.read_text().splitlines() if stamp else []
        _vocab["terms"], _vocab["rules"] = parse_vocabulary(lines)
        _vocab["first"] = always_hinted(lines)
        if _vocab["stamp"] is not None:
            log(f"vocabulary reloaded ({len(_vocab['rules'])} rewrite rules)")
        _vocab["stamp"] = stamp
    return _vocab["terms"], _vocab["rules"]


def extra_terms():
    """Replaced by the daemon: spellings learned from the user's own corrections."""
    return []


def term_uses():
    """Replaced by the daemon: how often each term was dictated lately, {term: times}."""
    return {}


def count_tokens(text):
    """Replaced by the daemon with Whisper's own tokenizer. This guesses high."""
    return (len(text) + 1) // 2


# Whisper reads the last 223 tokens of its prompt and drops the start of a
# longer one without a word, the sentences that teach it punctuation first.
PROMPT_TOKENS = 220
_GLUE = {"a", "and", "at", "get", "in", "is", "my", "on", "or", "our", "ours", "the", "to", "with"}


def hint_terms():
    """The terms worth Whisper's attention, the most useful first.

    Learned spellings, then the always hinted, then by how often they are said;
    a tie goes to the newest line. Ordinary words stay out: Whisper knows those,
    and they are listed for their rewrite. So does "or Milim" beside "Milim".
    """
    import learn
    terms, _ = vocabulary()
    uses = term_uses()
    listed = {t.lower() for t in terms}

    def worth(term):
        words = term.split()
        if "@" in term:
            return False
        if words[0].islower() and learn.all_real(term):
            return False
        rest = [w for w in words if w.lower() not in _GLUE]
        return len(rest) == len(words) or " ".join(rest).lower() not in listed

    newest = {t: n for n, t in enumerate(terms)}
    ranked = sorted((t for t in newest if worth(t)), key=lambda t: (-uses.get(t, 0), -newest[t]))
    out = {}
    for term in [*(t for t in extra_terms() if "@" not in t), *_vocab["first"], *ranked]:
        out.setdefault(term.lower(), term)
    return list(out.values())


_prompt = {"key": None, "text": None}


def whisper_prompt(initial: str):
    """The text Whisper reads before it hears anything, no longer than it will read.

    Email addresses stay out. Whisper copies a prompt word when it hears
    nothing it recognises, and an address is the easiest thing in the list to
    copy: pieces that opened on a quiet stretch came back as
    "youatexample.com" three times in a row, over speech about something else
    entirely. The vocabulary's rewrite rules still spell
    an address right whenever it was actually said.
    """
    initial = initial.strip()
    terms = hint_terms()
    # Asked for at every decode, and counting tokens takes 60 ms.
    key = (initial, tuple(terms), count_tokens)
    if _prompt["key"] == key:
        return _prompt["text"]
    left = PROMPT_TOKENS - count_tokens(f" {initial} Terms that come up: .")
    chosen = []
    for term in terms:
        left -= count_tokens(f" {term},")
        if left < 0:
            break
        chosen.append(term)
    text = " ".join(part for part in (
        initial, f"Terms that come up: {', '.join(chosen)}." if chosen else "") if part) or None
    _prompt.update(key=key, text=text)
    return text


def apply_vocabulary(text: str) -> str:
    for pattern, replacement in vocabulary()[1]:
        text = pattern.sub(replacement, text)
    return text


# ---- custom rules ----------------------------------------------------------

_rules = {}  # path -> (mtime, module or None)


def load_rules():
    """Every rules/*.py, in filename order, reloaded when edited. The shared ones first.

    A rule of the user's with the same filename replaces the shared one.

    A rule file that fails to import is logged and skipped. A broken rule must
    never cost the user their dictation.
    """
    modules = []
    own = sorted(p for p in RULES_DIR.glob("*.py") if not p.name.startswith("_"))
    names = {p.name for p in own}
    shared = sorted(p for p in SHARED_RULES_DIR.glob("*.py") if not p.name.startswith("_") and p.name not in names)
    paths = [*shared, *own]
    for path in paths:
        mtime = path.stat().st_mtime_ns
        cached = _rules.get(path)
        if not cached or cached[0] != mtime:
            try:
                spec = importlib.util.spec_from_file_location(f"voicerule_{path.stem}", path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if not callable(getattr(module, "rewrite", None)):
                    raise TypeError("no rewrite(text, ctx) function")
                if cached:
                    log(f"rule reloaded: {path.name}")
            except Exception:
                log(f"rule {path.name} failed to load:\n{traceback.format_exc()}")
                module = None
            _rules[path] = cached = (mtime, module)
        if cached[1]:
            modules.append((path.name, cached[1]))
    return modules


def apply_rules(text: str, ctx: Context) -> str:
    for name, module in load_rules():
        try:
            out = module.rewrite(text, ctx)
            if isinstance(out, str):
                text = out
        except Exception:
            log(f"rule {name} crashed, skipped:\n{traceback.format_exc()}")
    return text
