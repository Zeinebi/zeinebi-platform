"""Latin login names derived from a member's Arabic name.

Same style as the bureau accounts: first name + second name, lowercase,
Mauritanian spelling (محمد سالم -> medsalem, محمد فال -> medfall).
"""
import re

# compound names written in one or two words -> one token
COMPOUNDS = [
    ("سيد محمد", "سيدمحمد"),
    ("عبد الرزاق", "عبدالرزاق"),
    ("عبد الله", "عبدالله"),
    ("عبد الرحمن", "عبدالرحمن"),
    ("محمد فال", "محمدفال"),
]

WORDS = {
    "محمد": "med", "محمدلمين": "medlemine", "محمدفال": "medfall", "سيدمحمد": "sidmed",
    "سيدي": "sidi", "سيد": "sid", "سيدن": "siden", "سيدين": "sidine", "سيدات": "sidat",
    "سيدعالي": "sidaly", "الحسين": "elhoussein", "عبدالرزاق": "abderrazak",
    "عبدالله": "abdallahi", "عبدالرحمن": "abderrahmane", "مولود": "mouloud",
    "ادوم": "edoum", "عثمان": "othmane", "الشيخ": "cheikh", "عالي": "aly",
    "الطيب": "ettayeb", "جاو": "jaou", "كيطان": "kitane", "اطفل": "etfil",
    "باب": "babe", "احميد": "hmeid", "احمد": "ahmed", "اسلام": "eslam",
    "امحمد": "amhamed", "محمود": "mahmoud", "سالم": "salem", "يكبر": "yekber",
    "عباس": "abbas", "يد": "yedd", "يده": "yeddah", "الدي": "eddey", "اسيدو": "esseydou",
    "اسماعيل": "ismail", "يسلم": "yeslem", "لمين": "lemine", "خالد": "khaled",
    "اسلامه": "eslama", "فال": "fall", "علي": "ali", "مصطفى": "moustapha",
    "ابراهيم": "ibrahim", "يحيى": "yahya", "عمر": "omar", "حمود": "hamoud",
}

LETTERS = {
    "ا": "a", "ب": "b", "ت": "t", "ث": "th", "ج": "j", "ح": "h", "خ": "kh", "د": "d",
    "ذ": "dh", "ر": "r", "ز": "z", "س": "s", "ش": "ch", "ص": "s", "ض": "d", "ط": "t",
    "ظ": "dh", "ع": "a", "غ": "gh", "ف": "f", "ق": "g", "ك": "k", "ل": "l", "م": "m",
    "ن": "n", "ه": "h", "و": "ou", "ي": "i", "ة": "a", "ى": "a", "ء": "", "ئ": "i", "ؤ": "ou",
}


def _norm(s):
    s = re.sub(r"[ً-ْـ]", "", s.strip())  # harakat, tatweel
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا")):
        s = s.replace(a, b)
    s = re.sub(r"\s+", " ", s)
    for a, b in COMPOUNDS:
        s = re.sub(rf"(^| ){a}( |$)", rf"\1{b}\2", s)
    return s


def word(w):
    if w in WORDS:
        return WORDS[w]
    out = "".join(LETTERS.get(ch, ch if ch.isascii() and ch.isalnum() else "") for ch in w)
    return out.lower()


def tokens(name):
    return [t for t in _norm(name).split(" ") if t and t not in ("ولد", "بن", "بنت")]


def candidates(name):
    """Usernames to try, best first."""
    parts = [word(t) for t in tokens(name)] or ["membre"]
    base = "".join(parts[:2]) or "membre"
    yield base
    if len(parts) > 2:
        yield base + parts[2]
    for n in range(2, 100):
        yield f"{base}{n}"


def username_for(name, taken):
    """First candidate not in `taken` (a callable or a set)."""
    is_taken = taken if callable(taken) else taken.__contains__
    for c in candidates(name):
        c = c[:150]
        if not is_taken(c):
            return c
    raise ValueError(f"no free username for {name!r}")
