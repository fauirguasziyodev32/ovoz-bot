"""TTS (Gapiring) va STT (rubaiSTT) modellari: yuklash, navbat va audio o'girish."""

import asyncio
import logging
import subprocess
import tempfile
import threading
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import config
from .translit import from_new_alphabet

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Style:
    key: str
    label: str
    role: str
    manner: str


# Foydalanuvchi tanlaydigan uslublar (Gapiring rol + ohang)
STYLES: list[Style] = [
    Style("warm", "😊 Iliq", "assistant", "warm"),
    Style("neutral", "😐 Neytral", "assistant", "neutral"),
    Style("cheerful", "😄 Quvnoq", "assistant", "cheerful"),
    Style("calm", "😌 Xotirjam", "assistant", "calm"),
    Style("empathetic", "🤗 Hamdard", "assistant", "empathetic"),
    Style("serious", "🧐 Jiddiy", "assistant", "serious"),
    Style("dictation", "🔢 Donalab", "assistant", "dictation"),
    Style("operator", "📞 Operator", "operator", "warm"),
    Style("persuasive", "💼 Sotuvchi", "operator", "persuasive"),
    Style("book", "📖 Kitob", "narrator", "book"),
    Style("news", "📰 Yangilik", "narrator", "news"),
    Style("tale", "🧚 Ertak", "narrator", "tale"),
    Style("joking", "😂 Hazilkash", "emotional", "joking"),
    Style("angry", "😠 Jahldor", "emotional", "angry"),
    Style("upset", "😢 Xafa", "emotional", "upset"),
    Style("elderly", "👴 Keksa", "emotional", "elderly"),
]
STYLE_BY_KEY = {s.key: s for s in STYLES}
VOICES = {"f1": "👩 Ayol", "m1": "👨 Erkak"}
PACES = {"slow": "🐢 Sekin", "normal": "🚶 Odatiy", "fast": "🐇 Tez"}
FORMATS = {"voice": "🎙 Ovozli xabar", "audio": "🎵 MP3 fayl"}


def _ffmpeg(args: list[str], data: bytes | None = None) -> bytes:
    return subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], input=data,
                          check=True, capture_output=True).stdout


class TTSEngine:
    def __init__(self):
        from gapiring import Gapiring
        from gapiring.engine import PACE_MANNERS

        log.info("TTS modeli yuklanmoqda: %s", config.tts_model)
        self._tts = Gapiring(config.tts_model, threads=config.tts_threads)
        self._pace_ok = PACE_MANNERS
        self._lock = threading.Lock()
        self.sample_rate = self._tts.sample_rate
        log.info("TTS tayyor")

    def _pace(self, style: Style, pace: str) -> str | None:
        if pace not in ("slow", "fast"):
            return None
        allowed = self._pace_ok.get(style.role, {}).get(pace, ())
        return pace if style.manner in allowed else None  # mos kelmasa — odatiy tezlik

    def synth(self, text: str, voice: str, style_key: str, pace: str, fmt: str) -> tuple[bytes, float]:
        """Matn → (ogg/mp3 baytlari, davomiyligi soniyada)."""
        style = STYLE_BY_KEY.get(style_key, STYLES[0])
        text = from_new_alphabet(text)  # model ö/ğ/ş/ç ni bilmaydi — amaldagi lotinga qaytaramiz
        with self._lock:
            audio = self._tts.speak(text, voice=voice, role=style.role, manner=style.manner,
                                    pace=self._pace(style, pace))
        seconds = len(audio) / self.sample_rate
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "a.wav"
            with wave.open(str(wav), "wb") as f:
                f.setnchannels(1)
                f.setsampwidth(2)
                f.setframerate(self.sample_rate)
                f.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
            if fmt == "audio":
                data = _ffmpeg(["-i", str(wav), "-c:a", "libmp3lame", "-b:a", "96k", "-f", "mp3", "-"])
            else:
                data = _ffmpeg(["-i", str(wav), "-c:a", "libopus", "-b:a", "48k", "-f", "ogg", "-"])
        return data, seconds


class TooLong(Exception):
    """Audio ruxsat etilganidan uzun."""

    def __init__(self, seconds: float):
        super().__init__(seconds)
        self.seconds = seconds


class RemoteDown(Exception):
    """Uzoqdagi STT serveri (uy kompyuteri) javob bermadi."""


class STTEngine:
    def __init__(self):
        self._pipe = None
        self._lock = threading.Lock()
        self.ready = threading.Event()
        self.error: str | None = None

    def load(self) -> None:
        if config.stt_api_url:  # uzoqdagi STT: modelni yuklash shart emas, faqat ulanishni tekshiramiz
            self.ready.set()
            try:
                import httpx

                r = httpx.get(f"{config.stt_api_url}/health", timeout=20,
                              headers={"Authorization": f"Bearer {config.stt_api_key}"})
                log.info("Uzoqdagi STT: %s → %s", config.stt_api_url, r.status_code)
            except Exception as e:  # noqa: BLE001 — uy kompyuteri vaqtincha o'chiq bo'lishi mumkin
                log.warning("Uzoqdagi STT hozir javob bermayapti: %s", e)
            return
        try:
            import torch
            from transformers import pipeline

            device = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
            log.info("STT modeli yuklanmoqda: %s (%s)", config.stt_model, device)
            self._pipe = pipeline("automatic-speech-recognition", model=config.stt_model, device=device,
                                  chunk_length_s=30)
            self.ready.set()
            log.info("STT tayyor")
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            log.exception("STT yuklanmadi")

    def transcribe(self, path: str, max_seconds: float | None = None) -> tuple[str, float]:
        """Audio fayl → (matn, davomiyligi soniyada). max_seconds dan uzun bo'lsa TooLong."""
        if config.stt_api_url:
            return self._transcribe_remote(path, max_seconds)
        raw = _ffmpeg(["-i", path, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"])
        audio = np.frombuffer(raw, np.float32)
        seconds = len(audio) / 16000
        if max_seconds is not None and seconds > max_seconds + 1:
            raise TooLong(seconds)
        if seconds < 0.3:
            return "", seconds
        with self._lock:
            out = self._pipe({"raw": audio, "sampling_rate": 16000},
                             generate_kwargs={"language": "uz", "task": "transcribe"})
        return out["text"].strip(), seconds

    def _transcribe_remote(self, path: str, max_seconds: float | None) -> tuple[str, float]:
        """Audioni uzoqdagi STT API'ga (stt_server.py) yuboradi."""
        import httpx

        params = {"max_seconds": int(max_seconds)} if max_seconds is not None else {}
        with open(path, "rb") as f:
            body = f.read()
        timeout = httpx.Timeout(connect=15, write=60, read=300, pool=15)
        for attempt in (1, 2):
            try:
                r = httpx.post(f"{config.stt_api_url}/transcribe", content=body, params=params, timeout=timeout,
                               headers={"Authorization": f"Bearer {config.stt_api_key}",
                                        "Content-Type": "application/octet-stream"})
            except httpx.TransportError as e:
                log.warning("Uzoqdagi STT bilan aloqa yo'q (%s-urinish): %s", attempt, e)
                if attempt == 2:
                    raise RemoteDown(str(e)) from e
                continue
            # 502/503/530 — tunnel yoki kompyuter o'chiq: tez qaytadi, bir marta qayta urinamiz.
            # 524 — server 100 s ichida javob bermadi: qayta yuborish uni yana band qiladi, shuning uchun yo'q.
            if r.status_code in (502, 503, 530) and attempt == 1:
                log.warning("Uzoqdagi STT %s qaytardi, qayta urinilmoqda", r.status_code)
                continue
            break
        if r.status_code == 413 and r.headers.get("content-type", "").startswith("application/json"):
            raise TooLong(float(r.json().get("seconds") or 0))
        if r.status_code in (502, 503, 504, 520, 521, 522, 523, 524, 530):
            log.warning("Uzoqdagi STT ishlamadi: HTTP %s", r.status_code)
            raise RemoteDown(f"HTTP {r.status_code}")
        r.raise_for_status()
        data = r.json()
        return data["text"].strip(), float(data["seconds"])


class StreamUnsupported(Exception):
    """Uzoqdagi STT serverida /transcribe/stream yo'q (eski versiya)."""


async def stream_remote(path: str, max_seconds: float | None):
    """Audioni uzoqdagi STT'ga yuboradi va gaplarni tayyor bo'lishi bilan qaytaradi.

    ("segment", matn) … ("done", (to'liq_matn, soniya)) ko'rinishidagi juftliklar beradi.
    """
    import json

    import httpx

    params = {"max_seconds": int(max_seconds)} if max_seconds is not None else {}
    with open(path, "rb") as f:
        body = f.read()
    timeout = httpx.Timeout(connect=15, write=60, read=300, pool=15)
    headers = {"Authorization": f"Bearer {config.stt_api_key}", "Content-Type": "application/octet-stream"}
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", f"{config.stt_api_url}/transcribe/stream", content=body,
                                     params=params, headers=headers) as r:
                if r.status_code == 404:
                    raise StreamUnsupported
                if r.status_code == 413:
                    data = json.loads(await r.aread() or b"{}")
                    raise TooLong(float(data.get("seconds") or 0))
                if r.status_code in (502, 503, 504, 520, 521, 522, 523, 524, 530):
                    raise RemoteDown(f"HTTP {r.status_code}")
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    kind = msg.get("type")
                    if kind == "segment":
                        yield "segment", msg.get("text", "")
                    elif kind == "done":
                        yield "done", (msg.get("text", "").strip(), float(msg.get("seconds") or 0))
                        return
                    elif kind == "error":
                        raise RuntimeError(f"STT xatosi: {msg.get('error')}")
    except httpx.TransportError as e:
        raise RemoteDown(str(e)) from e
    raise RemoteDown("oqim to'liq kelmadi")


class Engines:
    """Ikkala model va umumiy navbat."""

    def __init__(self):
        self.tts = TTSEngine()
        self.stt = STTEngine()
        self._queue = asyncio.Semaphore(1)  # modellar bir vaqtda bitta ishni bajaradi
        self.waiting = 0

    def start_stt(self) -> None:
        if config.stt_enabled:
            threading.Thread(target=self.stt.load, daemon=True, name="stt-load").start()

    async def run(self, fn, *args):
        """Ishni navbatga qo'yadi va alohida oqimda bajaradi."""
        self.waiting += 1
        acquired = False
        try:
            await self._queue.acquire()
            acquired = True
            self.waiting -= 1
            return await asyncio.to_thread(fn, *args)
        finally:
            if acquired:
                self._queue.release()
            else:
                self.waiting -= 1
