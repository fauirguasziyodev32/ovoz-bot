"""O'zbekcha ovozli Telegram bot — ishga tushirish nuqtasi.

    python main.py

WEBHOOK_URL (yoki Render avtomatik beradigan RENDER_EXTERNAL_URL) bo'lsa — webhook rejimi, aks holda polling.
"""

import asyncio
import hashlib
import logging
import sys
from urllib.parse import urlsplit
from logging.handlers import RotatingFileHandler

from telegram import BotCommand, BotCommandScopeChat, Update
from telegram.ext import Application

from ovoz_bot import admin, handlers
from ovoz_bot.config import config
from ovoz_bot.db import Database


def setup_logging() -> None:
    config.log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file = RotatingFileHandler(config.log_path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    file.setFormatter(fmt)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=[file, console])
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "huggingface_hub", "telegram.ext.Updater"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands([
        BotCommand("start", "Boshlash"),
        BotCommand("settings", "Ovoz, uslub, tezlik"),
        BotCommand("stats", "Mening statistikam"),
        BotCommand("help", "Yordam"),
    ])
    for admin_id in config.admin_ids:
        try:
            await app.bot.set_my_commands([
                BotCommand("start", "Boshlash"), BotCommand("settings", "Sozlamalar"),
                BotCommand("stats", "Statistikam"), BotCommand("admin", "Admin panel"),
                BotCommand("user", "Foydalanuvchi ma'lumoti"), BotCommand("ban", "Cheklash"),
                BotCommand("unban", "Cheklovni olish"), BotCommand("vip", "Limitsiz qilish"),
                BotCommand("unvip", "VIP ni olish"), BotCommand("help", "Yordam"),
            ], scope=BotCommandScopeChat(admin_id))
        except Exception:  # noqa: BLE001 — admin botga hali /start bosmagan bo'lishi mumkin
            logging.getLogger(__name__).warning("Admin %s uchun buyruqlar o'rnatilmadi", admin_id)
    app.bot_data["engines"].start_stt()  # STT orqa fonda yuklanadi, bot shu vaqtda TTS bilan ishlayveradi
    me = await app.bot.get_me()
    logging.getLogger(__name__).info("Bot ishga tushdi: @%s", me.username)


async def run_webhook(app: Application) -> None:
    """Webhook rejimi: Telegram xabarlarni o'zi yuboradi (Render'ning bepul Web Service'i uxlab qolsa, kelgan xabar
    uni uyg'otadi). Yo'l va maxfiy kalit tokendan olinadi — begonalar soxta xabar yubora olmaydi.
    Qo'shimcha: GET /healthz (va /) — xizmat tirikligini tekshirish uchun."""
    import uvicorn
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response
    from starlette.routing import Route

    log = logging.getLogger("main")
    parts = urlsplit(config.webhook_url if "://" in config.webhook_url else "https://" + config.webhook_url)
    base = f"{parts.scheme}://{parts.netloc}"  # WEBHOOK_URL da qo'shimcha yo'l bo'lsa ham faqat domen olinadi
    secret = hashlib.sha256(config.bot_token.encode()).hexdigest()[:40]
    path = f"/tg/{secret}"

    async def telegram(request: Request) -> Response:
        if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != secret:
            return Response(status_code=403)
        await app.update_queue.put(Update.de_json(await request.json(), app.bot))
        return Response()

    async def healthz(_: Request) -> JSONResponse:
        engines = app.bot_data["engines"]
        return JSONResponse({"ok": True, "db": app.bot_data["db"].kind,
                             "stt": "remote" if config.stt_api_url else ("on" if config.stt_enabled else "off"),
                             "queue": engines.waiting})

    web = Starlette(routes=[Route(path, telegram, methods=["POST"]),
                            Route("/healthz", healthz, methods=["GET", "HEAD"]),
                            Route("/", healthz, methods=["GET", "HEAD"])])
    server = uvicorn.Server(uvicorn.Config(web, host="0.0.0.0", port=config.port, log_level="warning"))

    # Ishga tushishda Telegram'ga ulanish ba'zan uziladi (Render tarmog'i) — darrov yiqilmay, qayta urinamiz
    from telegram.error import NetworkError, TimedOut
    for attempt in range(1, 9):
        try:
            await app.initialize()
            break
        except (NetworkError, TimedOut) as e:
            if attempt == 8:
                raise
            log.warning("Telegram'ga ulanib bo'lmadi (%s), %s-urinish %s s dan keyin", e, attempt + 1, 2 * attempt)
            await asyncio.sleep(2 * attempt)

    async with app:  # initialize (allaqachon bajarilgan bo'lsa o'tkazib yuboriladi) + shutdown
        await post_init(app)
        # drop_pending_updates=False: server uxlab yotganda kelgan xabarlar yo'qolmasin
        await app.bot.set_webhook(f"{base}{path}", secret_token=secret, allowed_updates=Update.ALL_TYPES,
                                  drop_pending_updates=False)
        log.info("Webhook rejimi: port %s, %s/tg/…  (/healthz ham bor)", config.port, base)
        await app.start()
        await server.serve()
        await app.stop()


def main() -> None:
    setup_logging()
    log = logging.getLogger("main")
    if not config.bot_token:
        sys.exit("BOT_TOKEN topilmadi. .env.example faylidan nusxa olib, .env yarating.")
    if not config.admin_ids:
        log.warning("ADMIN_IDS bo'sh — admin panel ishlamaydi")

    from ovoz_bot.engines import Engines

    # concurrent_updates: bir foydalanuvchining uzun so'rovi boshqalarni kuttirib qo'ymaydi
    app = Application.builder().token(config.bot_token).concurrent_updates(True).post_init(post_init).build()
    app.bot_data["db"] = Database(config.db_path, config.database_url)
    log.info("Baza: %s", app.bot_data["db"].kind)
    app.bot_data["engines"] = Engines()

    admin.register(app)
    handlers.register(app)

    if config.webhook_url:
        asyncio.run(run_webhook(app))
    else:
        log.info("Polling boshlandi. To'xtatish: Ctrl+C")
        # drop_pending_updates: bot o'chiq paytda yig'ilgan eski xabarlarga javob bermaydi
        app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)


if __name__ == "__main__":
    main()
