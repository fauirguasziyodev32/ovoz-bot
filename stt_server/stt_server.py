"""Ovoz STT API — uydagi kompyuterda ishlaydi, bot (Render) ovozni shu yerga yuboradi.

    POST /transcribe   (Authorization: Bearer <STT_API_KEY>)
        tana: audio fayl baytlari (ogg, mp3, wav, m4a, mp4 …) yoki multipart "file"
        ixtiyoriy: ?max_seconds=600
    javob: {"text": "...", "seconds": 12.3, "took": 4.1}
    POST /transcribe/stream   — xuddi shunday, lekin javob NDJSON oqimi (har qator bitta JSON):
        {"type": "start", "seconds": 61.2}
        {"type": "segment", "text": "..."}        ← har bir gap tayyor bo'lishi bilan
        {"type": "done", "text": "...", "seconds": 61.2, "took": 38.0}
        {"type": "error", "error": "..."}
    GET  /health       → {"ok": true, "busy": 0}

Sozlamalar (muhit o'zgaruvchilari): STT_API_KEY (majburiy), STT_DEVICE=cpu|cuda, STT_THREADS=6,
STT_MAX_MB=25, STT_MAX_SECONDS=900.
"""

import asyncio
import hmac
import json
import threading
import logging
import os
import tempfile
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

API_KEY = os.environ.get("STT_API_KEY", "")
DEVICE = os.environ.get("STT_DEVICE", "cpu")
THREADS = int(os.environ.get("STT_THREADS", "6"))
MAX_MB = int(os.environ.get("STT_MAX_MB", "25"))
MAX_SECONDS = int(os.environ.get("STT_MAX_SECONDS", "900"))
BEAM = int(os.environ.get("STT_BEAM", "5"))  # 1 tezroq, lekin uzun audioda aylanib qolishi mumkin

if len(API_KEY) < 32:
    raise SystemExit("STT_API_KEY kamida 32 belgi bo'lishi kerak")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ovoz-stt")

from ovoz import STT, decode_audio  # noqa: E402  (kalit tekshirilgandan keyin yuklaymiz)
from ovoz.stt import _is_hallucination  # noqa: E402
from ovoz.translit import to_script  # noqa: E402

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


async def _read_audio(request: Request, max_seconds: int):
    """So'rovdan audioni o'qiydi. → (audio, soniya) yoki JSONResponse (juda uzun bo'lsa)."""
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
        return None, JSONResponse({"error": "too_long", "seconds": seconds}, status_code=413)
    return (audio, seconds), None


@app.post("/transcribe")
async def transcribe(request: Request, max_seconds: int = MAX_SECONDS):
    global busy
    got, err = await _read_audio(request, max_seconds)
    if err:
        return err
    audio, seconds = got
    busy += 1
    try:
        async with lock:
            t = time.time()
            text = await asyncio.to_thread(stt.transcribe, audio, beam_size=BEAM)
            took = time.time() - t
    finally:
        busy -= 1
    log.info("%.1f s audio → %.1f s, %d belgi", seconds, took, len(text))
    return {"text": text, "seconds": round(seconds, 2), "took": round(took, 2)}


@app.post("/transcribe/stream")
async def transcribe_stream(request: Request, max_seconds: int = MAX_SECONDS):
    """Gaplarni tayyor bo'lishi bilan yuboradi — bot xabarni bo'lak-bo'lak to'ldirib boradi."""
    got, err = await _read_audio(request, max_seconds)
    if err:
        return err
    audio, seconds = got

    def line(obj: dict) -> bytes:
        return (json.dumps(obj, ensure_ascii=False) + "\n").encode()

    async def gen():
        global busy
        busy += 1
        stop = threading.Event()
        try:
            async with lock:
                yield line({"type": "start", "seconds": round(seconds, 2)})
                loop = asyncio.get_running_loop()
                queue: asyncio.Queue = asyncio.Queue()

                def work() -> None:
                    # stt.segments() oxirgi bo'lakni tekshirish uchun bittasini ushlab turadi — oqimda kechikish
                    # bo'lmasin deb bo'laklarni darhol yuboramiz; oxirgisi gallyutsinatsiya bo'lsa, "done" matnidan
                    # olib tashlanadi (bot yakunda xabarni shu matn bilan almashtiradi).
                    try:
                        segs, _ = stt._model.transcribe(
                            audio, language="uz", task="transcribe", beam_size=BEAM, vad_filter=True,
                            word_timestamps=True, condition_on_previous_text=False)
                        emitted, last = 0, None
                        for seg in segs:
                            if stop.is_set():  # mijoz uzildi — qolganini hisoblab o'tirmaymiz
                                break
                            if _is_hallucination(seg, seconds, first=emitted == 0, last=False):
                                continue
                            emitted += 1
                            last = seg
                            loop.call_soon_threadsafe(queue.put_nowait, ("segment", to_script(seg.text.strip(), "lat")))
                        drop_last = last is not None and emitted > 1 and _is_hallucination(
                            last, seconds, first=False, last=True)
                        loop.call_soon_threadsafe(queue.put_nowait, ("end", drop_last))
                    except Exception as e:  # noqa: BLE001
                        loop.call_soon_threadsafe(queue.put_nowait, ("error", str(e)))

                t = time.time()
                worker = loop.run_in_executor(None, work)
                parts: list[str] = []
                while True:
                    kind, value = await queue.get()
                    if kind == "segment":
                        if value:
                            parts.append(value)
                            yield line({"type": "segment", "text": value})
                    elif kind == "error":
                        log.error("STT xatosi: %s", value)
                        yield line({"type": "error", "error": value})
                        break
                    else:
                        if value and parts:  # oxirgi bo'lak to'qib chiqarilgan ekan
                            parts.pop()
                        break
                await worker
                took = time.time() - t
                text = " ".join(parts)
                log.info("%.1f s audio → %.1f s, %d belgi (oqim, %d bo'lak)", seconds, took, len(text), len(parts))
                yield line({"type": "done", "text": text, "seconds": round(seconds, 2), "took": round(took, 2)})
        finally:
            stop.set()
            busy -= 1

    return StreamingResponse(gen(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
