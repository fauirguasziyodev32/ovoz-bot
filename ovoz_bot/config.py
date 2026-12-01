"""Sozlamalar: hammasi .env faylidan (yoki muhit o'zgaruvchilaridan) olinadi."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# Hugging Face'dan xet orqali yuklash ba'zan qotib qoladi — oddiy HTTP ishonchliroq
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "ha", "on")


def _ids(name: str) -> set[int]:
    raw = os.getenv(name, "")
    return {int(x) for x in raw.replace(" ", "").split(",") if x.lstrip("-").isdigit()}


@dataclass(frozen=True)
class Config:
    bot_token: str = os.getenv("BOT_TOKEN", "").strip()
    admin_ids: set[int] = field(default_factory=lambda: _ids("ADMIN_IDS"))

    # Webhook rejimi: tashqi manzil berilsa yoqiladi (Render RENDER_EXTERNAL_URL ni o'zi beradi), aks holda polling
    webhook_url: str = (os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip()
    port: int = int(os.getenv("PORT", "10000"))

    tts_model: str = os.getenv("TTS_MODEL", "edge")  # edge | large | nano
    tts_threads: int = int(os.getenv("TTS_THREADS", "4"))
    # Uzoqdagi STT: ovoz shu API'ga yuboriladi (masalan uydagi kompyuter). Berilsa STT avtomatik yoqiladi.
    stt_api_url: str = os.getenv("STT_API_URL", "").strip().rstrip("/")
    stt_api_key: str = os.getenv("STT_API_KEY", "").strip()
    stt_enabled: bool = _bool("STT_ENABLED", True) or bool(os.getenv("STT_API_URL", "").strip())
    stt_model: str = os.getenv("STT_MODEL", "islomov/rubaistt_v2_medium")

    # Postgres (masalan Neon): berilsa baza shu yerda, aks holda SQLite fayl
    database_url: str = os.getenv("DATABASE_URL", "").strip()

    max_text_chars: int = int(os.getenv("MAX_TEXT_CHARS", "3000"))  # bitta xabar uchun
    max_file_chars: int = int(os.getenv("MAX_FILE_CHARS", "20000"))  # .txt fayl uchun
    max_audio_mb: int = int(os.getenv("MAX_AUDIO_MB", "20"))  # Telegram bot API chegarasi 20 MB
    # Foydalanuvchi limitlari (0 = cheksiz). Adminlar va VIP foydalanuvchilarga taalluqli emas
    daily_limit: int = int(os.getenv("DAILY_LIMIT", "0"))  # kunlik so'rovlar soni
    tts_daily_chars: int = int(os.getenv("TTS_DAILY_CHARS", "20000"))  # kuniga ovozga aylantiriladigan belgi
    stt_daily_seconds: int = int(os.getenv("STT_DAILY_SECONDS", "1800"))  # kuniga matnga aylantiriladigan audio
    stt_max_seconds: int = int(os.getenv("STT_MAX_SECONDS", "600"))  # bitta audio uzunligi
    cooldown_seconds: float = float(os.getenv("COOLDOWN_SECONDS", "3"))  # so'rovlar orasidagi tanaffus

    db_path: Path = ROOT / os.getenv("DB_PATH", "data/bot.sqlite3")
    log_path: Path = ROOT / os.getenv("LOG_PATH", "data/bot.log")


config = Config()
