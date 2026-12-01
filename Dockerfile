# Ovoz bot — faqat TTS rejimi (Render, VPS va boshqa Docker muhitlari uchun).
# Image ichida Gapiring Edge modeli ham bor: konteyner ishga tushganda hech narsa yuklab olinmaydi.
# Render Web Service'da webhook rejimida ishlaydi (RENDER_EXTERNAL_URL avtomatik), boshqa joyda — polling.
#
#   docker build -t ovoz-bot .
#   docker run --rm -e BOT_TOKEN=... -e ADMIN_IDS=... ovoz-bot

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/app/.cache/huggingface \
    HF_HUB_DISABLE_XET=1 \
    STT_ENABLED=false \
    TTS_MODEL=edge \
    TTS_THREADS=2

# ffmpeg — ovozni Telegram uchun OGG/Opus va MP3 ga o'girishga kerak
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Faqat TTS uchun paketlar (torch/transformers o'rnatilmaydi — image yengil qoladi)
RUN pip install "python-telegram-bot==22.8" "python-dotenv>=1.0" "gapiring==0.2.0" "starlette>=0.40" "uvicorn>=0.30" "psycopg[binary]>=3.2"

# Modelni image yig'ilayotganda yuklab qo'yamiz (~117 MB)
RUN python -c "from gapiring import Gapiring; Gapiring('edge')"

COPY ovoz_bot ./ovoz_bot
COPY main.py ./

# Root bo'lmagan foydalanuvchi; baza va loglar /app/data da
RUN useradd --create-home --uid 10001 bot \
    && mkdir -p /app/data \
    && chown -R bot:bot /app/data /app/.cache
USER bot

EXPOSE 10000
CMD ["python", "main.py"]
