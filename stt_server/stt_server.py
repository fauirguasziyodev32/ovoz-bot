"""Ovoz STT API — uydagi kompyuterda ishlaydi, bot (Render) ovozni shu yerga yuboradi.

    POST /transcribe   (Authorization: Bearer <STT_API_KEY>)
        tana: audio fayl baytlari (ogg, mp3, wav, m4a, mp4 …) yoki multipart "file"
        ixtiyoriy: ?max_seconds=600
    javob: {"text": "...", "seconds": 12.3, "took": 4.1}
    GET  /health       → {"ok": true, "busy": 0}

Sozlamalar (muhit o'zgaruvchilari): STT_API_KEY (majburiy), STT_DEVICE=cpu|cuda, STT_THREADS=6,
STT_MAX_MB=25, STT_MAX_SECONDS=900.
"""

import asyncio
import hmac
import logging
import os
import tempfile
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

API_KEY = os.environ.get("STT_API_KEY", "")
DEVICE = os.environ.get("STT_DEVICE", "cpu")
THREADS = int(os.environ.get("STT_THREADS", "6"))
MAX_MB = int(os.environ.get("STT_MAX_MB", "25"))
MAX_SECONDS = int(os.environ.get("STT_MAX_SECONDS", "900"))

if len(API_KEY) < 32:
    raise SystemExit("STT_API_KEY kamida 32 belgi bo'lishi kerak")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ovoz-stt")

from ovoz import STT, decode_audio  # noqa: E402  (kalit tekshirilgandan keyin yuklaymiz)

log.info("STT modeli yuklanmoqda (%s, %s oqim)…", DEVICE, THREADS)
stt = STT(device=DEVICE, compute_type="int8" if DEVICE == "cpu" else "int8_float16", threads=THREADS)
log.info("STT tayyor")

app = FastAPI(title="ovoz-stt", docs_url=None, redoc_url=None, openapi_url=None)
lock = asyncio.Semaphore(1)  # bir vaqtda bitta audio — protsessorni to'liq shunga beramiz
busy = 0


def _check_auth(request: Request) -> None:
    got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not got or not hmac.compare_digest(got, API_KEY):
        raise HTTPException(401, "auth")


@app.get("/health")
async def health(request: Request):
    _check_auth(request)
    return {"ok": True, "busy": busy}


@app.post("/transcribe")
async def transcribe(request: Request, max_seconds: int = MAX_SECONDS):
    global busy
    _check_auth(request)
    ctype = request.headers.get("content-type", "")
    if ctype.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None:
            raise HTTPException(400, "file maydoni yo'q")
        data = await upload.read()
    else:
        data = await request.body()
    if not data:
        raise HTTPException(400, "audio bo'sh")
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"fayl {MAX_MB} MB dan katta")

    with tempfile.NamedTemporaryFile(suffix=".bin") as tmp:
        tmp.write(data)
        tmp.flush()
        try:
            audio = decode_audio(tmp.name)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(415, f"audio o'qilmadi: {e}") from e
    seconds = len(audio) / 16000
    if seconds > min(max_seconds, MAX_SECONDS) + 1:
        return JSONResponse({"error": "too_long", "seconds": seconds}, status_code=413)

    busy += 1
    try:
        async with lock:
            t = time.time()
            text = await asyncio.to_thread(stt.transcribe, audio)
            took = time.time() - t
    finally:
        busy -= 1
    log.info("%.1f s audio → %.1f s, %d belgi", seconds, took, len(text))
    return {"text": text, "seconds": round(seconds, 2), "took": round(took, 2)}
