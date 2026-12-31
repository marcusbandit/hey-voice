"""Drop the YouTube sign-offs Whisper invents at the edges of a dictation.

Whisper learned from YouTube subtitles, so when it hears the silence or the
breath after the last word, it writes what usually ends a video: "Thank you
for watching.", "See you in the next video.", "Subtitles by the Amara.org
community". The confidence log has over a thousand "Thank you for watching."
segments, none of them said.

Only whole sentences at the start or the end are dropped, and only a run that
contains an unmistakable outro. A plain "Thank you." or "Bye." on its own is
kept, because the user does say those. A question ("Thank you for watching?")
is kept too: that is the user talking about this bug, not Whisper.
"""

import re

# Things that end a video and that nobody says to their computer.
STRONG = [
    r"(?:thank you|thanks)(?: (?:so|very) much)?(?: guys| all| everyone)?"
    r" for (?:watching|listening|tuning in|viewing)(?: to me)?"
    r"(?: (?:this|the|my) (?:video|channel))?",
    r"i hope you (?:guys )?enjoyed (?:this|the) video",
    r"(?:i'll |i will |we'll )?(?:see|catch) you (?:guys )?in the next (?:video|one|episode)",
    r"(?:if you did, )?(?:please )?(?:don't forget to )?(?:like,? (?:share,? )?(?:and )?)?"
    r"subscribe(?: to (?:me|my channel|the channel))?",
    r"subtitles by the amara\.org community",
    r"¡?gracias por ver el video",
    r"tak fordi (?:du|i) (?:så|kiggede) med",
    r"undertekster af .+",
    r"ご視聴ありがとうございました",
]
# Fine on their own, dropped only when they come with an outro.
WEAK = [
    r"thank you(?: (?:so|very) much)?", r"thanks(?: a lot| so much)?",
    r"(?:good)?bye(?:[ -]bye)?", r"(?:i'll )?see you(?: guys| next time| soon)?",
    r"have a (?:great|nice|good) (?:day|one)", r"(?:you guys )?take care",
]

CLAUSE = "(?:" + "|".join(STRONG + WEAK) + ")"
SIGN_OFF = re.compile(rf"(?:and )?{CLAUSE}(?:,? (?:and )?{CLAUSE})*[.!。！]*", re.IGNORECASE)
OUTRO = re.compile("|".join(STRONG), re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])")


def _sentences(text):
    """(start, end) of each sentence, so the text between them survives as is."""
    spans, start = [], 0
    for m in SENTENCE_END.finditer(text):
        if m.start() > start:
            spans.append((start, m.start()))
        start = m.end()
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def _trailing_run(text, spans):
    """How many sentences at the end of spans to drop: a sign-off run with an outro in it."""
    n = 0
    while n < len(spans) and SIGN_OFF.fullmatch(text[slice(*spans[-1 - n])].strip()):
        n += 1
    return n if n and any(OUTRO.search(text[slice(*sp)]) for sp in spans[len(spans) - n:]) else 0


def rewrite(text, ctx):
    if not OUTRO.search(text):
        return text
    spans = _sentences(text)
    spans = spans[:len(spans) - _trailing_run(text, spans)]
    head = _trailing_run(text, spans[::-1])
    spans = spans[head:]
    if not spans:
        return ""
    # type_text puts a space in front of a continuation; keep it.
    lead = text[:len(text) - len(text.lstrip())]
    return lead + text[spans[0][0]:spans[-1][1]].strip()
