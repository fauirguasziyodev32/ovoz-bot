"""Foydalanuvchi limitlari: kunlik TTS belgilari, kunlik STT daqiqalari, audio uzunligi, tanaffus.

Adminlar va VIP foydalanuvchilarga limitlar qo'llanilmaydi. Har bir qiymat .env da 0 qilinsa — o'chadi.
"""

import time

from .config import config


def fmt_minutes(sec: float) -> str:
    sec = max(0, int(round(sec)))
    m, s = divmod(sec, 60)
    return f"{m} daq {s:02d} s" if m else f"{s} s"


RESET = "Limit har kuni soat 00:00 da yangilanadi."


async def is_exempt(db, uid: int) -> bool:
    if uid in config.admin_ids:
        return True
    user = await db.get_user(uid)
    return bool(user and user["is_vip"])


def _cooldown_left(user_data: dict) -> float:
    if not config.cooldown_seconds:
        return 0
    return config.cooldown_seconds - (time.monotonic() - user_data.get("last_req", 0))


def _mark(user_data: dict) -> None:
    user_data["last_req"] = time.monotonic()


async def _common(db, uid: int, user_data: dict) -> str | None:
    """Tanaffus va kunlik so'rovlar soni."""
    left = _cooldown_left(user_data)
    if left > 0:
        return f"⏳ Biroz kuting: {left:.0f} soniyadan keyin yuboring."
    if config.daily_limit:
        today = await db.today_usage(uid)
        if today["tts"][0] + today["stt"][0] >= config.daily_limit:
            return f"Bugungi so'rovlar limiti tugadi ({config.daily_limit} ta). {RESET}"
    return None


async def check_tts(db, uid: int, user_data: dict, chars: int) -> str | None:
    """None — ruxsat; aks holda foydalanuvchiga ko'rsatiladigan sabab."""
    if await is_exempt(db, uid):
        _mark(user_data)
        return None
    if err := await _common(db, uid, user_data):
        return err
    if config.tts_daily_chars:
        used = (await db.today_usage(uid))["tts"][1]
        left = config.tts_daily_chars - used
        if left <= 0:
            return f"🔊 Bugungi ovoz limiti tugadi ({config.tts_daily_chars} belgi). {RESET}"
        if chars > left:
            return (f"🔊 Bugun yana <b>{left}</b> belgi ovozga aylantira olasiz, matningiz esa {chars} belgi.\n"
                    f"Qisqaroq yuboring. {RESET}")
    _mark(user_data)
    return None


async def tts_chars_left(db, uid: int) -> int | None:
    """Bugun qolgan belgilar (None — cheksiz)."""
    if not config.tts_daily_chars or await is_exempt(db, uid):
        return None
    return max(0, config.tts_daily_chars - (await db.today_usage(uid))["tts"][1])


async def stt_allowed_seconds(db, uid: int) -> float | None:
    """Hozir qabul qilinadigan eng uzun audio, soniyada (None — cheksiz)."""
    if await is_exempt(db, uid):
        return None
    limits = []
    if config.stt_max_seconds:
        limits.append(config.stt_max_seconds)
    if config.stt_daily_seconds:
        limits.append(config.stt_daily_seconds - (await db.today_usage(uid))["stt"][2])
    return max(0.0, min(limits)) if limits else None


async def check_stt(db, uid: int, user_data: dict, duration: float | None) -> str | None:
    """duration — Telegram aytgan audio uzunligi (noma'lum bo'lsa None; keyin dekodlashda tekshiriladi)."""
    if await is_exempt(db, uid):
        _mark(user_data)
        return None
    if err := await _common(db, uid, user_data):
        return err
    if err := await stt_too_long(db, uid, duration):
        return err
    _mark(user_data)
    return None


async def stt_too_long(db, uid: int, duration: float | None) -> str | None:
    if duration is None or await is_exempt(db, uid):
        return None
    if config.stt_daily_seconds:
        left = config.stt_daily_seconds - (await db.today_usage(uid))["stt"][2]
        if left <= 1:
            return f"📝 Bugungi audio limiti tugadi ({fmt_minutes(config.stt_daily_seconds)}). {RESET}"
        if duration > left:
            return (f"📝 Bugun yana <b>{fmt_minutes(left)}</b> audio yubora olasiz, bu audio esa "
                    f"{fmt_minutes(duration)}. {RESET}")
    if config.stt_max_seconds and duration > config.stt_max_seconds:
        return (f"📝 Audio juda uzun ({fmt_minutes(duration)}). Bitta audio "
                f"{fmt_minutes(config.stt_max_seconds)} gacha bo'lishi kerak — bo'lib yuboring.")
    return None


async def quota_text(db, uid: int) -> str:
    """/stats uchun: bugungi sarf va qolgan limit."""
    if await is_exempt(db, uid):
        return "⭐ Sizda limit yo'q."
    today = await db.today_usage(uid)
    lines = ["<b>Bugungi limit</b>"]
    if config.tts_daily_chars:
        lines.append(f"🔊 Ovoz: {today['tts'][1]} / {config.tts_daily_chars} belgi")
    if config.stt_daily_seconds:
        lines.append(f"📝 Audio: {fmt_minutes(today['stt'][2])} / {fmt_minutes(config.stt_daily_seconds)}")
    if config.daily_limit:
        lines.append(f"🔢 So'rovlar: {today['tts'][0] + today['stt'][0]} / {config.daily_limit}")
    if config.stt_max_seconds:
        lines.append(f"Bitta audio: {fmt_minutes(config.stt_max_seconds)} gacha")
    if len(lines) == 1:
        return "Limit yo'q."
    return "\n".join(lines) + f"\n<i>{RESET}</i>"
