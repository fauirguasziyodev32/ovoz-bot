"""O'zbek tili: lotin ↔ kirill o'girish va lotin imlosini to'g'rilash.

Rasmiy lotin alifbosi (1995, 2021-yil o'zgartirishlari bilan) bo'yicha:
  oʻ, gʻ  — U+02BB (ʻ, «turned comma»)
  ʼ       — tutuq belgisi U+02BC (maʼlumot, taʼlim)
"""

import re

OKINA = "ʻ"  # ʻ — oʻ, gʻ uchun
TUTUQ = "ʼ"  # ʼ — tutuq belgisi
_APOS = "'`‘’ʻʼ´"

SCRIPTS = {
    "lat": "🔤 Lotin (oʻ, gʻ)",
    "new": "🆕 Yangi alifbo (ö, ğ, ş, ç)",
    "lat_ascii": "🔡 Lotin (o', g')",
    "cyrl": "🇺🇿 Кирилл",
}

# Yangi lotin alifbosi (2027-yil 22-apreldan): oʻ→ö, gʻ→ğ, sh→ş, ch→ç; tutuq belgisi (ʼ) saqlanadi
_NEW = [(f"o{OKINA}", "ö"), (f"g{OKINA}", "ğ"), ("sh", "ş"), ("ch", "ç")]


def to_new_alphabet(text: str) -> str:
    text = fix_latin(text)
    for old, new in _NEW:
        text = re.sub(re.escape(old), lambda m, n=new: n.upper() if m.group(0)[0].isupper() else n,
                      text, flags=re.IGNORECASE)
    return text


def from_new_alphabet(text: str) -> str:
    """Yangi alifbodagi matnni amaldagi lotinga qaytaradi (TTS va kirillga o'girish uchun)."""
    if not re.search("[öğşçÖĞŞÇ]", text):
        return text
    out = []
    for i, ch in enumerate(text):
        old = next((o for o, n in _NEW if n == ch.lower()), None)
        if old is None:
            out.append(ch)
            continue
        if ch.isupper():
            nxt = text[i + 1] if i + 1 < len(text) else ""
            prv = text[i - 1] if i else ""
            whole_upper = nxt.isupper() or (prv.isalpha() and prv.isupper())
            old = old.upper().replace(OKINA.upper(), OKINA) if whole_upper else old[0].upper() + old[1:]
        out.append(old)
    return "".join(out)

_VOWELS_LAT = set("aeiouAEIOU")
_VOWELS_CYR = set("аэиоуўеёюяАЭИОУЎЕЁЮЯ")


def fix_latin(text: str, ascii_apostrophe: bool = False) -> str:
    """Lotin imlosini to'g'rilaydi: o'/g' → oʻ/gʻ, so'z ichidagi apostrof → ʼ."""
    okina, tutuq = ("'", "'") if ascii_apostrophe else (OKINA, TUTUQ)
    text = re.sub(f"([oOgG])[{_APOS}]", lambda m: m.group(1) + okina, text)
    text = re.sub(f"(?<=[A-Za-z])[{re.escape(_APOS.replace(OKINA, ''))}](?=[A-Za-z])", tutuq, text)
    return text


# ---------- lotin → kirill ----------
_L2C_DI = {"sh": "ш", "ch": "ч", f"o{OKINA}": "ў", f"g{OKINA}": "ғ", "yo": "ё", "yu": "ю", "ya": "я", "ye": "е"}
_L2C = {
    "a": "а", "b": "б", "d": "д", "f": "ф", "g": "г", "h": "ҳ", "i": "и", "j": "ж", "k": "к", "l": "л",
    "m": "м", "n": "н", "o": "о", "p": "п", "q": "қ", "r": "р", "s": "с", "t": "т", "u": "у", "v": "в",
    "x": "х", "y": "й", "z": "з", "c": "с", "w": "в", TUTUQ: "ъ",
}


def _case(src: str, out: str) -> str:
    return out.upper() if src.isupper() else out


def latin_to_cyrillic(text: str) -> str:
    text = fix_latin(from_new_alphabet(text))
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        low = ch.lower()
        prev = text[i - 1] if i else ""
        word_start = not prev.isalpha() and prev not in (OKINA, TUTUQ)
        pair = text[i:i + 2]
        lp = pair.lower()
        # "yoʻ" — bu y + oʻ (yoʻl → йўл), "yo" emas
        if lp == "yo" and text[i + 2:i + 3] == OKINA:
            out.append(_case(ch, "й"))
            i += 1
            continue
        if lp in _L2C_DI:
            cyr = _L2C_DI[lp]  # sh→ш, oʻ→ў, ye→е … — kirillda bitta harf
            out.append(cyr.upper() if pair[0].isupper() else cyr)
            i += 2
            continue
        if low == "e":
            cyr = "э" if word_start or prev in _VOWELS_LAT else "е"
            out.append(cyr.upper() if ch.isupper() else cyr)
        elif low in _L2C:
            cyr = _L2C[low]
            out.append(cyr.upper() if ch.isupper() else cyr)
        else:
            out.append(ch)
        i += 1
    return "".join(out)


# ---------- kirill → lotin ----------
_C2L = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k",
    "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
    "х": "x", "ҳ": "h", "қ": "q", "ғ": f"g{OKINA}", "ў": f"o{OKINA}", "ш": "sh", "ч": "ch", "ё": "yo",
    "ю": "yu", "я": "ya", "э": "e", "ц": "ts", "щ": "sh", "ы": "i", "ъ": TUTUQ, "ь": "",
}


def cyrillic_to_latin(text: str) -> str:
    out = []
    for i, ch in enumerate(text):
        low = ch.lower()
        prev = text[i - 1] if i else ""
        if low == "е":
            lat = "ye" if (not prev.isalpha() or prev in _VOWELS_CYR or prev.lower() in "ъь") else "e"
        elif low in _C2L:
            lat = _C2L[low]
        else:
            out.append(ch)
            continue
        if ch.isupper() and lat:
            nxt = text[i + 1] if i + 1 < len(text) else ""
            lat = lat.upper() if (len(lat) == 1 or nxt.isupper() or (prev.isupper() and prev.isalpha())) \
                else lat[0].upper() + lat[1:]
            lat = lat.replace(OKINA.upper(), OKINA)
        out.append(lat)
    return "".join(out)


def is_cyrillic(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum("Ѐ" <= c <= "ӿ" for c in letters) > len(letters) / 2


def to_script(text: str, script: str) -> str:
    """Istalgan (lotin/kirill) matnni tanlangan alifboga o'giradi."""
    latin = cyrillic_to_latin(text) if is_cyrillic(text) else from_new_alphabet(text)
    if script == "cyrl":
        return latin_to_cyrillic(latin)
    if script == "new":
        return to_new_alphabet(latin)
    return fix_latin(latin, ascii_apostrophe=(script == "lat_ascii"))
