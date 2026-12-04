"""So'z bilan aytilgan sonlarni raqamga o'giradi (STT natijasi uchun).

    "ikki ming uchinchi yilda"      → "2003-yilda"
    "ikki yuz o'ttiz ming yurgan"   → "230000 yurgan"
    "o'n beshta kitob"              → "15 ta kitob"

Bir so'zli kichik sonlar ("bir kun", "uch kishi") va "yuz" (chehra ma'nosida ham ishlatiladi) o'zgarmaydi —
aks holda oddiy gaplar buzilib ketadi.
"""

import re

_APOS = "'ʻʼ‘’`´"
UNITS = {"bir": 1, "ikki": 2, "uch": 3, "to'rt": 4, "besh": 5, "olti": 6, "yetti": 7, "sakkiz": 8, "to'qqiz": 9}
TENS = {"o'n": 10, "yigirma": 20, "o'ttiz": 30, "qirq": 40, "ellik": 50, "oltmish": 60, "yetmish": 70,
        "sakson": 80, "to'qson": 90}
SCALES = {"ming": 1_000, "million": 1_000_000, "milliard": 1_000_000_000}
ZERO = {"nol": 0}
BASES = {**UNITS, **TENS, "yuz": 100, **SCALES, **ZERO}

# Son so'ziga qo'shiladigan qo'shimchalar (uzunlari oldin tekshiriladi)
ORDINAL = ("inchi", "nchi")
SUFFIXES = ("tagacha", "tadan", "taga", "tasi", "ta", "gacha", "dan", "ning", "ga", "ka", "qa", "da", "ni")
# Raqamdan keyin chiziqcha bilan yoziladigan so'zlar: "2003-yil", "5-sinf"
_W = r"\w" + _APOS
_WORD_RE = re.compile(rf"^([^{_W}]*)([{_W}]+)([^{_W}]*)$")


def _norm(word: str) -> str:
    for ch in _APOS:
        word = word.replace(ch, "'")
    return word.lower()


def _split(word: str) -> tuple[int, str, str] | None:
    """'uchinchi' → (3, 'ord', ''), 'beshta' → (5, 'suf', 'ta'), 'ming' → (1000, '', '')."""
    w = _norm(word)
    if w in BASES:
        return BASES[w], "", ""
    for suf in ORDINAL:
        if w.endswith(suf):
            stem = w[: -len(suf)]
            if stem.endswith("g") and stem[:-1] + "k" == "ellik":  # elliginchi
                stem = "ellik"
            if stem in BASES:
                return BASES[stem], "ord", ""
    for suf in SUFFIXES:
        if w.endswith(suf):
            stem = w[: -len(suf)]
            if stem.endswith("g") and stem[:-1] + "k" in BASES:  # ellikka/elligi kabi holatlar
                stem = stem[:-1] + "k"
            if stem in BASES:
                return BASES[stem], "suf", suf
    return None


def _parse(vals: list[int]) -> tuple[int, int]:
    """Ketma-ket qiymatlardan bitta son yig'adi. → (son, nechta so'z ishlatildi)."""
    total, i, last_scale = 0, 0, None
    while i < len(vals):
        start = i
        part = 0
        # [birlik] yuz
        if i + 1 < len(vals) and vals[i] in UNITS.values() and vals[i + 1] == 100:
            part, i = vals[i] * 100, i + 2
        elif vals[i] == 100:
            part, i = 100, i + 1
        # o'nliklar
        if i < len(vals) and vals[i] in TENS.values():
            part, i = part + vals[i], i + 1
        # birliklar
        if i < len(vals) and vals[i] in UNITS.values() and not (i + 1 < len(vals) and vals[i + 1] == 100):
            part, i = part + vals[i], i + 1
        # ming / million / milliard
        if i < len(vals) and vals[i] in SCALES.values() and (last_scale is None or vals[i] < last_scale):
            total += (part or 1) * vals[i]
            last_scale, i = vals[i], i + 1
            continue
        if i == start:  # hech narsa olinmadi
            break
        total += part
        break
    return total, i


def numbers_to_digits(text: str) -> str:
    if not text:
        return text
    words = text.split(" ")
    out: list[str] = []
    i = 0
    while i < len(words):
        # son bo'lishi mumkin bo'lgan ketma-ket so'zlarni yig'amiz (qo'shimchali so'z guruhni yopadi)
        vals, parsed = [], []
        j = i
        while j < len(words):
            m = _WORD_RE.match(words[j])
            if not m or (parsed and m.group(1)):
                break
            p = _split(m.group(2))
            if p is None:
                break
            vals.append(p[0])
            parsed.append((m, p))
            j += 1
            if p[1] or m.group(3):  # qo'shimcha yoki tinish belgisi — son shu yerda tugaydi
                break
        if not vals:
            out.append(words[i])
            i += 1
            continue
        value, used = _parse(vals)
        if used == 0:
            out.append(words[i])
            i += 1
            continue
        first_m, _ = parsed[0]
        last_m, (_, kind, suf) = parsed[used - 1]
        if used < len(parsed):  # oxirgi so'z songa kirmadi — uning qo'shimchasi ham hisobga olinmaydi
            kind, suf = "", ""
        single = used == 1
        small = value < 10 or _norm(last_m.group(2)).startswith("yuz") and single
        if single and small:  # "bir kun", "uch kishi", "yuzi" — so'zligicha qoladi
            out.append(words[i])
            i += 1
            continue
        num = str(value)
        lead, trail = first_m.group(1), last_m.group(3)
        if kind == "ord":
            nxt = words[i + used] if i + used < len(words) else ""
            if not trail and nxt and _WORD_RE.match(nxt) and not _WORD_RE.match(nxt).group(1):
                out.append(f"{lead}{num}-{nxt}")  # "2003-yilda"
                i += used + 1
                continue
            out.append(f"{lead}{num}-{trail}")
        elif kind == "suf":
            out.append(f"{lead}{num} {suf}{trail}")
        else:
            out.append(f"{lead}{num}{trail}")
        i += used
    return " ".join(out)
