"""Japanese said in the middle of English, in its own writing.

With the language pinned to English, Whisper spells Japanese in Latin letters: "Domo arigato",
"Nande desu ka". find() spots those words in the English transcript, and splice() has just their
piece of the audio heard again as Japanese, which gives どうもありがとう and なんでですか. The audio
decides the spelling, so a misheard "Nihongo animasen" still comes out as 日本語ありません.

Only a word nobody says in English (STRONG) starts it. Loanwords, names and romaji titles stay
as they are: anime, sushi, Itadaki, Oshi no Ko.
"""

import re

# Words that are Japanese and nothing else. One of these has to be there.
STRONG = re.compile(
    r"d(?:o+|ou)moariga\w+|ariga(?:to+|tou)|nan[dt]e|nani|desu(?:ka|ne|yo)?|deshi?ta|desho+u?|kudasai|"
    r"s(?:u|i)[mi]+masen|gomen(?:n?asai)?|kon+ichi?wa|konban+wa|oha?yo+u?|oyasumi(?:nasai)?|itadakimasu|"
    r"goch?iso+u?sama|onegai(?:shimasu)?|yoroshiku|hajimemashite|wakara?nai|wakat+a|sugoi|daijo+u?bu|"
    r"tadaima|okaeri(?:nasai)?|ganbat+e|omedeto+u?|"
    # Any polite verb: arimasen, wakarimashita, ikimasu.
    r"[a-z]{2,}(?:masen|mashita|masho+u?|masu)", re.I)

# Japanese beside a STRONG word, but also a name, a loanword or too short to start on its own.
WEAK = set("""
    domo doomo doumo nihongo nihon nihonjin eigo watashi watashitachi boku ore anata kimi kare kanojo
    wa ga wo ka yo ne ni mo kara made demo dake kore sore are dore kono sono ano dono koko soko asoko
    doko dare itsu ikura ikutsu doushite dooshite naze sou soo so hai iie honto hontou hontoni totemo
    chotto matte mou moo mada ima kyou kyoo ashita kinou kinoo mainichi asa yoru namae tomodachi sensei
    gakusei hito mono koto suki kirai daisuki ii yoi warui oishii tanoshii muzukashii kantan kawaii
    genki mata jaa ja sayonara sayounara moshi baka yamete dozo douzo doozo gozai shite shimasu nai
    nasai minna minasan hanasu hanashi benkyou benkyoo benkyo taberu nomu iku kuru miru kaeru sukoshi
    takusan zenzen zembu zenbu ichi san shi go roku nana hachi kyuu juu
""".split())

# English words that are Japanese particles too: only between two Japanese words.
BETWEEN = {"no", "to", "de", "na", "o", "a", "e", "i", "are", "made", "so", "go", "san", "ja", "mono"}

# Titles, which are said and written in romaji.
TITLES = re.compile(r"\b(?:kore wa zombie desu ka|go(?:ch|t)u+mon wa usagi desu ka|"
                    r"kumo desu ga,? nani ka|nande koko ni sensei ga)\b", re.I)

SYLLABLE = r"(?:(?:[kgsztdnhbpmr]y|sh|ch|ts|[kgsztdnhbpfmrjwy])?[aiueo]|n(?![aiueo]))"
ROMAJI = re.compile(rf"(?:([kstpcgdb])?(?=\1){SYLLABLE}|[kstpcgdb](?=[kstpcgdbh]){SYLLABLE}|{SYLLABLE})+", re.I)
WRITTEN = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
# What Whisper invents over near silence.
INVENTED = re.compile(r"ご視聴|チャンネル登録|字幕")
ENDS = ".?!。？！"
ROOM = 0.4          # seconds of quiet to take along on each side, if there are any


def bare(word: str) -> str:
    return re.sub(r"[^a-z]", "", word.lower())


def _sentences(words: list[str]):
    start = 0
    for i, word in enumerate(words):
        if word.rstrip("\"')")[-1:] in tuple(ENDS) or i == len(words) - 1:
            yield start, i + 1
            start = i + 1


def find(words: list[str]) -> list[tuple[int, int]]:
    """The runs of words, [from, to), that are Japanese in Latin letters."""
    names = [bare(w) for w in words]
    title = set()
    joined = " ".join(words)
    for m in TITLES.finditer(joined):
        first = joined[:m.start()].count(" ")
        title.update(range(first, first + m[0].count(" ") + 1))
    strong = [bool(STRONG.fullmatch(n)) and i not in title for i, n in enumerate(names)]
    runs = []
    for a, b in _sentences(words):
        if not any(strong[a:b]):
            continue
        # All of it could be Japanese, but for one name: "Watashi wa Alex desu."
        foreign = [i for i in range(a, b) if not ROMAJI.fullmatch(names[i] or "-")]
        named = len(foreign) == 1 and b - a > 2 and words[foreign[0]][:1].isupper() and foreign[0] > a
        if not title & set(range(a, b)) and (not foreign or named):
            runs.append((a, b))
            continue
        known = [i not in title and (strong[i] or (names[i] in WEAK and names[i] not in BETWEEN))
                 for i in range(a, b)]
        for i in range(1, len(known) - 1):
            if names[a + i] in BETWEEN and known[i - 1] and known[i + 1]:
                known[i] = True
        i = 0
        while i < len(known):
            j = i
            while j < len(known) and known[j]:
                j += 1
            if any(strong[a + i:a + j]):
                runs.append((a + i, a + j))
            i = max(j, i + 1)
    merged = []
    for a, b in runs:
        if merged and merged[-1][1] == a:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def believable(heard: str, romaji: str) -> bool:
    """Is this the same words in Japanese writing, and not something Whisper made up?"""
    if not WRITTEN.search(heard) or INVENTED.search(heard):
        return False
    letters = len(bare(romaji))
    return len(WRITTEN.findall(heard)) <= max(4, letters) and \
        len(WRITTEN.findall(heard)) * 8 >= letters


def fit(heard: str, said: str, whole: bool) -> str:
    """heard, with the punctuation its place asks for. whole: it is sentences of its own."""
    heard = re.sub(r"\s+", "", heard) if not re.search(r"[A-Za-z]", heard) else heard.strip()
    heard = heard.replace("?", "？").replace("!", "！")
    end = re.search(r"[^\w\s]*$", said)[0]
    if not whole:
        return heard.rstrip("。、？！.,") + end
    if heard[-1:] not in tuple(ENDS):
        heard = heard.rstrip("、,") + {"?": "？", "!": "！", ".": "。"}.get(end[-1:], end)
    return heard


def marks(text: str) -> str:
    """Japanese marks after a Japanese sentence: the cleanup model likes to write Latin ones."""
    def sentence(m):
        if not WRITTEN.search(m[1]) or re.search(r"[A-Za-zÆØÅæøå]", m[1]):
            return m[0]
        return m[1] + {".": "。", "?": "？", "!": "！"}[m[2]] + ("" if WRITTEN.match(text[m.end():]) else m[3])
    return re.sub(r"([^.?!。？！\n]+)([.?!])(?![.?!\w])([ ]*)", sentence, text)


def splice(words: list, hear) -> str:
    """The transcript with its Japanese written as Japanese.

    words are (text, start, end) in seconds, hear(start, end) decodes that part of the audio
    as Japanese. A part that does not come back believable keeps its Latin letters.
    """
    # Whisper times the halves of "check-in" apart: no space in front means the same word.
    joined = []
    for text, start, end in words:
        if joined and not text.startswith(" "):
            joined[-1] = (joined[-1][0] + text, joined[-1][1], end)
        else:
            joined.append((text, start, end))
    words = joined
    texts = [w[0].strip() for w in words]
    out, at = [], 0
    for a, b in find(texts):
        start = max(words[a - 1][2] if a else 0.0, words[a][1] - ROOM)
        end = words[b - 1][2] + ROOM
        if b < len(words):
            end = max(words[b - 1][2], min(end, words[b][1]))
        said = " ".join(texts[a:b])
        heard = hear(start, end).strip()
        whole = (a == 0 or texts[a - 1][-1:] in tuple(ENDS)) and texts[b - 1][-1:] in tuple(ENDS)
        out += texts[at:a] + [fit(heard, said, whole) if believable(heard, said) else said]
        at = b
    return " ".join(t for t in out + texts[at:] if t)
