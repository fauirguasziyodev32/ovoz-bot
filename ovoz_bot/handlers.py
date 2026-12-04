"""Foydalanuvchi handlerlari: matn → ovoz, ovoz → matn, sozlamalar, statistika."""

import asyncio
import contextlib
import html
import io
import logging
import re
import secrets
import tempfile
import traceback
from collections import OrderedDict
from pathlib import Path

from telegram import InputFile, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter
from telegram.ext import (Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, TypeHandler, filters)

from . import keyboards as kb
from . import limits
from .config import config
from .db import Database
from .engines import (FORMATS, PACES, STYLE_BY_KEY, VOICES, Engines, RemoteDown, StreamUnsupported, TooLong,
                      stream_remote)
from .numbers import numbers_to_digits
from .translit import SCRIPTS, to_script

log = logging.getLogger(__name__)

PRIVATE_MSG = filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE  # tahrirlangan xabarlar kirmaydi
AUDIO_FILTER = filters.VOICE | filters.AUDIO | filters.VIDEO_NOTE | filters.VIDEO | \
    filters.Document.AUDIO | filters.Document.VIDEO
TXT_FILTER = filters.Document.TXT | filters.Document.FileExtension("txt")
SAMPLE_TEXT = "Assalomu alaykum! Men sizning ovozli yordamchingizman. Bugun sizga qanday yordam bera olaman?"
TG_LIMIT = 4000


# ---------- yordamchilar ----------
def db(ctx: ContextTypes.DEFAULT_TYPE) -> Database:
    return ctx.application.bot_data["db"]


def eng(ctx: ContextTypes.DEFAULT_TYPE) -> Engines:
    return ctx.application.bot_data["engines"]


def remember(ctx: ContextTypes.DEFAULT_TYPE, text: str) -> str:
    """Matnni keyingi tugmalar uchun qisqa kalit bilan saqlaydi."""
    cache: OrderedDict = ctx.application.bot_data.setdefault("cache", OrderedDict())
    key = secrets.token_urlsafe(6)
    cache[key] = text
    while len(cache) > 2000:
        cache.popitem(last=False)
    return key


def recall(ctx: ContextTypes.DEFAULT_TYPE, key: str) -> str | None:
    return ctx.application.bot_data.get("cache", {}).get(key)


@contextlib.asynccontextmanager
async def chat_action(chat, action: str):
    """Uzoq ish davomida "yozmoqda…/ovoz yozmoqda…" holatini ko'rsatib turadi."""
    async def loop():
        while True:
            with contextlib.suppress(Exception):
                await chat.send_action(action)
            await asyncio.sleep(4.5)

    task = asyncio.create_task(loop())
    try:
        yield
    finally:
        task.cancel()


async def queue_notice(msg, ctx) -> object | None:
    waiting = eng(ctx).waiting
    if waiting:
        return await msg.reply_text(f"⏳ Navbatdasiz: oldingizda {waiting} ta so'rov bor…")
    return None


async def deny(update: Update, reason: str) -> None:
    """Limit sababini ko'rsatadi: tugma bosilgan bo'lsa — oynachada, aks holda xabar bilan."""
    q = update.callback_query
    if q:
        with contextlib.suppress(Exception):
            await q.answer(re.sub(r"<[^>]+>", "", reason)[:200], show_alert=True)
        return
    await update.effective_message.reply_text(reason, parse_mode=ParseMode.HTML)


def fmt_duration(sec: float) -> str:
    m, s = divmod(int(round(sec)), 60)
    return f"{m}:{s:02d}"


# ---------- har bir yangilanishdan oldin ----------
async def gate(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or user.is_bot:
        return
    row = await db(ctx).touch_user(user.id, user.username, user.full_name)
    if row["is_banned"] and user.id not in config.admin_ids:
        if update.effective_message and update.effective_chat and update.effective_chat.type == "private":
            with contextlib.suppress(Exception):
                await update.effective_message.reply_text("⛔ Siz botdan foydalanishdan cheklangansiz.")
        raise ApplicationHandlerStop


# ---------- buyruqlar ----------
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    name = html.escape(update.effective_user.first_name or "do'stim")
    await update.effective_message.reply_text(
        f"Assalomu alaykum, <b>{name}</b>! 👋\n\n"
        "Men o'zbek tilidagi ovozli yordamchiman:\n"
        "🔊 <b>Matn yozing</b> — uni ovoz bilan o'qib beraman\n"
        "📝 <b>Ovozli xabar, audio yoki video</b> yuboring — matnini yozib beraman\n"
        "📄 <b>.txt fayl</b> yuboring — audiokitob qilib beraman\n\n"
        "Ovoz, uslub va tezlikni ⚙️ <b>Sozlamalar</b>dan tanlang.",
        parse_mode=ParseMode.HTML, reply_markup=kb.main_menu(),
    )


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "<b>Qanday foydalaniladi</b>\n\n"
        f"🔊 <b>Matn → Ovoz</b>: istalgan matnni yozing (≤ {config.max_text_chars} belgi).\n"
        "   Sonlar, sanalar, pul miqdorlari so'z bilan o'qiladi. Lotin va kirill ishlaydi.\n"
        "   Maxsus belgilar: <code>[pause]</code> <code>[laugh]</code> <code>[breath]</code> <code>[sigh]</code>\n\n"
        "📝 <b>Ovoz → Matn</b>: ovozli xabar, audio, video yoki dumaloq video yuboring "
        f"(≤ {config.max_audio_mb} MB). Boshqa chatdan forward qilsangiz ham bo'ladi.\n\n"
        f"📄 <b>Audiokitob</b>: .txt fayl yuboring (≤ {config.max_file_chars} belgi) — MP3 qilib beraman.\n\n"
        "⚙️ /settings — ovoz, uslub, tezlik, format\n"
        "📊 /stats — sizning statistikangiz",
        parse_mode=ParseMode.HTML,
    )


async def cmd_settings(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user = await db(ctx).get_user(update.effective_user.id)
    await update.effective_message.reply_text("⚙️ <b>Sozlamalar</b>", parse_mode=ParseMode.HTML,
                                              reply_markup=kb.settings(user))


async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    uid = update.effective_user.id
    s = await db(ctx).user_stats(uid)
    tts, stt = s["tts"], s["stt"]
    await update.effective_message.reply_text(
        "📊 <b>Sizning statistikangiz</b>\n\n"
        f"🔊 Matn → Ovoz: <b>{tts[0]}</b> ta, {tts[1]} belgi, {fmt_duration(tts[2])} ovoz\n"
        f"📝 Ovoz → Matn: <b>{stt[0]}</b> ta, {fmt_duration(stt[2])} audio\n\n"
        + await limits.quota_text(db(ctx), uid),
        parse_mode=ParseMode.HTML,
    )


async def on_menu_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.effective_message.text
    if text == kb.BTN_TTS:
        await update.effective_message.reply_text("✍️ O'qib berishimni istagan matningizni yozing.")
    elif text == kb.BTN_STT:
        await update.effective_message.reply_text(
            "🎙 Ovozli xabar yozing yoki audio/video fayl yuboring — matnini yozib beraman.")
    elif text == kb.BTN_SETTINGS:
        await cmd_settings(update, ctx)
    elif text == kb.BTN_STATS:
        await cmd_stats(update, ctx)
    else:
        await cmd_help(update, ctx)


# ---------- matn → ovoz ----------
async def send_tts(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str, voice: str | None = None,
                   force_fmt: str | None = None, title: str | None = None) -> None:
    msg = update.effective_message
    if reason := await limits.check_tts(db(ctx), update.effective_user.id, ctx.user_data, len(text)):
        await deny(update, reason)
        return
    if update.callback_query:
        with contextlib.suppress(Exception):
            await update.callback_query.answer("Tayyorlanmoqda…")
    user = await db(ctx).get_user(update.effective_user.id)
    voice = voice or user["voice"]
    fmt = force_fmt or user["fmt"]
    notice = await queue_notice(msg, ctx)
    action = ChatAction.RECORD_VOICE if fmt == "voice" else ChatAction.UPLOAD_VOICE
    async with chat_action(msg.chat, action):
        data, seconds = await eng(ctx).run(eng(ctx).tts.synth, text, voice, user["style"], user["pace"], fmt)
    if notice:
        with contextlib.suppress(Exception):
            await notice.delete()
    key = remember(ctx, text)
    markup = kb.after_tts(key, voice)
    if fmt == "audio":
        name = (title or text[:40]).strip().replace("/", "_") or "ovoz"
        await msg.reply_audio(InputFile(io.BytesIO(data), filename=f"{name}.mp3"), title=name,
                              performer=f"Gapiring · {VOICES[voice]}", duration=int(seconds), reply_markup=markup)
    else:
        await msg.reply_voice(InputFile(io.BytesIO(data), filename="ovoz.ogg"), duration=int(seconds),
                              reply_markup=markup)
    await db(ctx).add_usage(update.effective_user.id, "tts", chars=len(text), seconds=seconds)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    text = (update.effective_message.text or "").strip()
    if not text:
        return
    if len(text) > config.max_text_chars:
        await update.effective_message.reply_text(
            f"Matn juda uzun ({len(text)} belgi). {config.max_text_chars} belgigacha yozing "
            "yoki .txt fayl qilib yuboring.")
        return
    await send_tts(update, ctx, text)


async def on_txt_file(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    doc = update.effective_message.document
    if doc.file_size and doc.file_size > 2 * 1024 * 1024:
        await update.effective_message.reply_text("Fayl juda katta. 2 MB gacha .txt fayl yuboring.")
        return
    raw = bytes(await (await doc.get_file()).download_as_bytearray())
    text = ""
    for enc in ("utf-8-sig", "cp1251", "latin-1"):
        try:
            text = raw.decode(enc).strip()
            break
        except UnicodeDecodeError:
            continue
    if not text:
        await update.effective_message.reply_text("Fayl bo'sh ekan.")
        return
    if len(text) > config.max_file_chars:
        await update.effective_message.reply_text(
            f"Faylda {len(text)} belgi bor, men {config.max_file_chars} belgigacha o'qiyman. "
            "Birinchi qismini o'qiyapman…")
        text = text[: config.max_file_chars]
    left = await limits.tts_chars_left(db(ctx), update.effective_user.id)
    if left is not None and 0 < left < len(text):
        await update.effective_message.reply_text(
            f"Bugun yana {left} belgi ovozga aylantira olasiz — faylning shuncha qismini o'qiyman.")
        text = text[:left]
    if left != 0:
        await update.effective_message.reply_text(f"📖 {len(text)} belgilik matn o'qilmoqda, bu biroz vaqt oladi…")
    await send_tts(update, ctx, text, force_fmt="audio", title=Path(doc.file_name or "audiokitob").stem)


# ---------- ovoz → matn ----------
async def on_audio(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    media = msg.voice or msg.audio or msg.video_note or msg.video or msg.document
    if not config.stt_enabled:
        await msg.reply_text("Ovozni matnga aylantirish hozircha o'chirilgan.")
        return
    stt = eng(ctx).stt
    if not stt.ready.is_set():
        await msg.reply_text("⚠️ Ovozni tanish xizmati ishlamayapti." if stt.error else
                             "⏳ Ovozni tanish modeli hali yuklanmoqda, bir daqiqadan so'ng qayta yuboring.")
        return
    if media.file_size and media.file_size > config.max_audio_mb * 1024 * 1024:
        await msg.reply_text(f"Fayl juda katta. {config.max_audio_mb} MB gacha yuboring.")
        return
    uid = update.effective_user.id
    duration = getattr(media, "duration", None)  # hujjat ko'rinishidagi audioda bo'lmaydi
    if reason := await limits.check_stt(db(ctx), uid, ctx.user_data, duration):
        await deny(update, reason)
        return
    allowed = await limits.stt_allowed_seconds(db(ctx), uid)
    script = (await db(ctx).get_user(uid))["script"]
    notice = await queue_notice(msg, ctx)
    live = LiveText(msg, script)  # matn bo'lak-bo'lak tayyor bo'lishi bilan xabar to'ldirib boriladi
    try:
        async with chat_action(msg.chat, ChatAction.TYPING):
            with tempfile.TemporaryDirectory() as tmp:
                path = str(Path(tmp) / "in")
                await (await media.get_file()).download_to_drive(path)
                if config.stt_api_url:  # uzoqdagi STT — mahalliy navbatni (TTS) band qilmaydi
                    try:
                        text, seconds = await live.run(stream_remote(path, allowed))
                    except StreamUnsupported:  # eski STT server — natija bir yo'la keladi
                        text, seconds = await asyncio.to_thread(stt.transcribe, path, allowed)
                else:
                    text, seconds = await eng(ctx).run(stt.transcribe, path, allowed)
    except RemoteDown:
        await live.fail("⚠️ Ovozni tanish serveri hozir ishlamayapti. Birozdan so'ng qayta yuboring.")
        return
    except TooLong as e:  # Telegram uzunlikni aytmagan fayl — dekodlagandan keyin aniqlandi
        await live.fail(None)
        await deny(update, await limits.stt_too_long(db(ctx), uid, e.seconds) or "📝 Audio juda uzun.")
        return
    except Exception:
        await live.fail("⚠️ Ovozni matnga aylantirishda xatolik yuz berdi. Qayta urinib ko'ring.")
        raise
    finally:
        if notice:
            with contextlib.suppress(Exception):
                await notice.delete()
    text = numbers_to_digits(text)  # "ikki ming uchinchi yilda" → "2003-yilda"
    if not text:
        await live.fail("🤷 Hech narsa eshitilmadi.")
        return
    key = remember(ctx, text)  # asl (lotin) natija saqlanadi — boshqa alifboga o'girish uchun
    shown = to_script(text, script)
    if len(shown) <= TG_LIMIT:
        await live.finish(shown, kb.after_stt(key, long=False, script=script))
    else:
        await live.fail(None)
        await msg.reply_document(InputFile(io.BytesIO(shown.encode()), filename="matn.txt"),
                                 caption=f"📝 {fmt_duration(seconds)} audio · {len(shown)} belgi\n\n{shown[:700]}…",
                                 reply_markup=kb.after_stt(key, long=True, script=script))
    await db(ctx).add_usage(uid, "stt", chars=len(text), seconds=seconds)


class LiveText:
    """Ovozdan olingan matnni bitta xabarda bo'lak-bo'lak ko'rsatadi (editMessageText bilan).

    Telegram bitta xabarni tez-tez tahrirlashni cheklaydi, shuning uchun tahrirlar orasida kamida
    EDIT_EVERY soniya o'tadi; shu orada kelgan bo'laklar keyingi tahrirga qo'shiladi."""

    EDIT_EVERY = 1.5

    def __init__(self, msg, script: str):
        self.msg, self.script = msg, script
        self.sent = None  # bot yuborgan xabar
        self.parts: list[str] = []
        self.last_edit = 0.0
        self.last_text = ""

    def _preview(self) -> str:
        shown = to_script(numbers_to_digits(" ".join(self.parts)), self.script)
        if len(shown) > TG_LIMIT - 20:
            shown = "…" + shown[-(TG_LIMIT - 20):]
        return f"{shown} ✍️"

    async def _show(self, force: bool = False) -> None:
        now = asyncio.get_running_loop().time()
        if not force and now - self.last_edit < self.EDIT_EVERY:
            return
        text = self._preview()
        if text == self.last_text:
            return
        try:
            if self.sent is None:
                self.sent = await self.msg.reply_text(text)
            else:
                await self.sent.edit_text(text)
            self.last_text, self.last_edit = text, now
        except RetryAfter as e:  # juda tez tahrirladik — keyingi bo'lakda yana urinamiz
            self.last_edit = now + e.retry_after
        except BadRequest:
            pass

    async def run(self, stream) -> tuple[str, float]:
        async for kind, value in stream:
            if kind == "segment" and value:
                self.parts.append(value)
                await self._show()
            elif kind == "done":
                return value
        raise RemoteDown("oqim tugamadi")

    async def finish(self, text: str, markup) -> None:
        if self.sent is None:
            await self.msg.reply_text(text, reply_markup=markup)
            return
        try:
            await self.sent.edit_text(text, reply_markup=markup)
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 0.5)
            await self.sent.edit_text(text, reply_markup=markup)
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                await self.msg.reply_text(text, reply_markup=markup)

    async def fail(self, text: str | None) -> None:
        """Xatolik yoki boshqa ko'rinishdagi javob: oraliq xabarni o'chiradi (yoki xato matniga almashtiradi)."""
        if self.sent is not None:
            with contextlib.suppress(Exception):
                if text:
                    await self.sent.edit_text(text)
                    return
                await self.sent.delete()
        if text:
            await self.msg.reply_text(text)


# ---------- inline tugmalar ----------
async def on_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    data = q.data or ""
    uid = update.effective_user.id
    database = db(ctx)

    if data == "close":
        await q.answer()
        with contextlib.suppress(BadRequest):
            await q.message.delete()
        return

    if data.startswith("menu:"):
        part = data.split(":", 1)[1]
        user = await database.get_user(uid)
        await q.answer()
        if part == "main":
            await _edit(q, "⚙️ <b>Sozlamalar</b>", kb.settings(user))
        else:
            titles = {"voice": "Ovozni tanlang", "style": "Uslubni tanlang", "pace": "Tezlikni tanlang",
                      "fmt": "Javob formatini tanlang", "script": "Ovozdan olingan matn qaysi alifboda bo'lsin?"}
            await _edit(q, f"⚙️ <b>{titles[part]}</b>", kb.choose(part, user))
        return

    if data.startswith("set:"):
        _, kind, value = data.split(":", 2)
        valid = {"voice": VOICES, "pace": PACES, "fmt": FORMATS, "style": STYLE_BY_KEY, "script": SCRIPTS}.get(kind)
        if valid is None:
            await q.answer("Noma'lum sozlama")
            return
        if value not in valid:
            await q.answer("Noma'lum qiymat")
            return
        await database.set_setting(uid, kind, value)
        user = await database.get_user(uid)
        label = STYLE_BY_KEY[value].label if kind == "style" else valid[value]
        await q.answer(f"Saqlandi: {label}")
        await _edit(q, "⚙️ <b>Sozlamalar</b>", kb.settings(user))
        return

    if data == "sample":
        await send_tts(update, ctx, SAMPLE_TEXT)  # tugma javobini send_tts o'zi beradi
        return

    if data.startswith(("re:", "say:", "txt:", "conv:")):
        parts = data.split(":")
        text = recall(ctx, parts[1])
        if text is None:
            await q.answer("Bu xabar eskirgan, matnni qayta yuboring.", show_alert=True)
            return
        if parts[0] == "txt":
            await q.answer()
            script = parts[2] if len(parts) > 2 and parts[2] in SCRIPTS else "lat"
            await q.message.reply_document(InputFile(io.BytesIO(to_script(text, script).encode()),
                                                     filename="matn.txt"))
            return
        if parts[0] == "conv":
            script = parts[2] if parts[2] in SCRIPTS else "lat"
            shown = to_script(text, script)
            await q.answer(SCRIPTS[script])
            with contextlib.suppress(BadRequest):
                if q.message.document:  # uzun natija: yangi fayl yuboriladi
                    await q.message.reply_document(InputFile(io.BytesIO(shown.encode()), filename="matn.txt"),
                                                   reply_markup=kb.after_stt(parts[1], long=True, script=script))
                else:
                    await q.edit_message_text(shown, reply_markup=kb.after_stt(parts[1], long=False, script=script))
            return
        await send_tts(update, ctx, text[: config.max_file_chars], voice=parts[2] if parts[0] == "re" else None)
        return

    await q.answer()


async def _edit(q, text: str, markup) -> None:
    """Tugma bosilgan xabarni yangilaydi. Ovozli/audio xabarni matnga tahrirlab bo'lmaydi — yangi xabar yuboriladi."""
    if not q.message or q.message.text is None:
        await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
        return
    try:
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    except BadRequest as e:
        if "not modified" not in str(e).lower():  # boshqa xatolarni yashirmaymiz
            raise


async def on_other(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Men matn, ovozli xabar, audio, video va .txt fayllarni tushunaman 🙂", reply_markup=kb.main_menu())


# ---------- xatolar ----------
async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    err = ctx.error
    if isinstance(err, Forbidden):  # foydalanuvchi botni bloklagan
        if isinstance(update, Update) and update.effective_user:
            await db(ctx).set_flag(update.effective_user.id, "is_blocked", True)
        return
    log.error("Xatolik", exc_info=err)
    if isinstance(update, Update) and update.effective_message:
        with contextlib.suppress(Exception):
            await update.effective_message.reply_text("😔 Kechirasiz, xatolik yuz berdi. Qaytadan urinib ko'ring.")
    tb = "".join(traceback.format_exception(type(err), err, err.__traceback__))[-3000:]
    for admin in config.admin_ids:
        with contextlib.suppress(Exception):
            await ctx.bot.send_message(admin, f"⚠️ <b>Xatolik</b>\n<pre>{html.escape(tb)}</pre>",
                                       parse_mode=ParseMode.HTML)


def register(app: Application) -> None:
    app.add_handler(TypeHandler(Update, gate), group=-2)
    app.add_handler(CommandHandler("start", cmd_start, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("help", cmd_help, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("settings", cmd_settings, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("stats", cmd_stats, filters=filters.ChatType.PRIVATE))
    app.add_handler(MessageHandler(PRIVATE_MSG & filters.Text(list(kb.MENU_BUTTONS)), on_menu_button))
    app.add_handler(MessageHandler(PRIVATE_MSG & filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(PRIVATE_MSG & TXT_FILTER, on_txt_file))
    app.add_handler(MessageHandler(PRIVATE_MSG & AUDIO_FILTER, on_audio))
    app.add_handler(CallbackQueryHandler(on_callback, pattern=r"^(menu|set|sample|close|re|say|txt|conv)"))
    app.add_handler(MessageHandler(PRIVATE_MSG & ~filters.COMMAND, on_other))
    app.add_error_handler(on_error)
