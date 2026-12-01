"""Admin panel: statistika, foydalanuvchilar, xabar tarqatish, bloklash."""

import asyncio
import contextlib
import csv
import html
import io
import logging

from telegram import InputFile, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, RetryAfter
from telegram.ext import (Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

from . import keyboards as kb
from . import limits
from .config import config
from .handlers import db, eng, fmt_duration

log = logging.getLogger(__name__)
ADMINS = filters.User(user_id=list(config.admin_ids)) if config.admin_ids else filters.User(user_id=[])


async def cmd_admin(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text("🛠 <b>Admin panel</b>", parse_mode=ParseMode.HTML,
                                              reply_markup=kb.admin_panel())


async def stats_text(ctx) -> str:
    s = await db(ctx).global_stats()
    tts = s["usage"].get("tts", (0, 0, 0.0))
    stt = s["usage"].get("stt", (0, 0, 0.0))
    e = eng(ctx)
    return (
        "📊 <b>Bot statistikasi</b>\n\n"
        f"👥 Foydalanuvchilar: <b>{s['total']}</b>\n"
        f"🆕 Bugun yangi: <b>{s['new_today']}</b> · 🟢 bugun faol: <b>{s['active_today']}</b>\n"
        f"⛔ Cheklangan: {s['banned']} · 🚫 botni bloklagan: {s['blocked']}\n\n"
        f"🔊 Matn → Ovoz: <b>{tts[0]}</b> ta (bugun {s['usage_today'].get('tts', 0)}), "
        f"{tts[1]} belgi, {fmt_duration(tts[2])}\n"
        f"📝 Ovoz → Matn: <b>{stt[0]}</b> ta (bugun {s['usage_today'].get('stt', 0)}), {fmt_duration(stt[2])}\n\n"
        f"⚙️ TTS: {config.tts_model} · STT: {'✅ tayyor' if e.stt.ready.is_set() else ('❌ xato' if e.stt.error else '⏳ yuklanmoqda')}"
        f" · navbatda: {e.waiting}"
    )


async def on_admin_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if update.effective_user.id not in config.admin_ids:
        await q.answer("Ruxsat yo'q", show_alert=True)
        return
    action = q.data.split(":", 1)[1]
    await q.answer()

    if action == "stats":
        await _edit(q, await stats_text(ctx))
    elif action == "recent":
        rows = await db(ctx).recent_users(15)
        lines = [
            f"{'⛔' if r['is_banned'] else '🚫' if r['is_blocked'] else '⭐' if r['is_vip'] else '•'} <code>{r['id']}</code> "
            f"{html.escape(r['full_name'] or '')}"
            f"{' @' + html.escape(r['username']) if r['username'] else ''} — {r['last_seen'][5:16].replace('T', ' ')}"
            for r in rows
        ]
        await _edit(q, "👥 <b>Oxirgi faol foydalanuvchilar</b>\n\n" + ("\n".join(lines) or "Hali yo'q"))
    elif action == "csv":
        rows = await db(ctx).export_users()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(list(rows[0].keys()) if rows else ["id"])
        w.writerows([r[k] for k in r.keys()] for r in rows)  # SQLite Row va Postgres dict uchun bir xil
        await q.message.reply_document(InputFile(io.BytesIO(buf.getvalue().encode("utf-8-sig")),
                                                 filename="foydalanuvchilar.csv"))
    elif action == "broadcast":
        ctx.user_data["bc_wait"] = True
        await q.message.reply_text("📣 Hammaga yuboriladigan xabarni yuboring (matn, rasm, video — istalgan).\n"
                                   "Bekor qilish: /cancel")
    elif action == "bc_cancel":
        ctx.user_data.pop("bc_msg", None)
        await _edit(q, "❌ Bekor qilindi.")
    elif action == "bc_go":
        src = ctx.user_data.pop("bc_msg", None)
        if not src:
            await _edit(q, "Xabar topilmadi.")
            return
        await _edit(q, "📣 Yuborish boshlandi…")
        ctx.application.create_task(broadcast(ctx, q.message.chat_id, *src))


async def capture_broadcast(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Admin «Xabar yuborish»ni bosgandan keyingi birinchi xabarni ushlab oladi."""
    if not ctx.user_data.get("bc_wait"):
        return  # oddiy xabar — keyingi handlerlarga o'tadi
    msg = update.effective_message
    ctx.user_data.pop("bc_wait")
    if msg.text and msg.text.startswith("/cancel"):
        await msg.reply_text("❌ Bekor qilindi.")
        raise ApplicationHandlerStop
    ctx.user_data["bc_msg"] = (msg.chat_id, msg.message_id)
    n = len(await db(ctx).all_user_ids())
    await msg.reply_text(f"Shu xabar <b>{n}</b> ta foydalanuvchiga yuborilsinmi?", parse_mode=ParseMode.HTML,
                         reply_markup=kb.confirm_broadcast())
    raise ApplicationHandlerStop


async def broadcast(ctx: ContextTypes.DEFAULT_TYPE, report_chat: int, from_chat: int, msg_id: int) -> None:
    ids = await db(ctx).all_user_ids()
    ok = failed = 0
    for uid in ids:
        try:
            await ctx.bot.copy_message(uid, from_chat, msg_id)
            ok += 1
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            with contextlib.suppress(Exception):
                await ctx.bot.copy_message(uid, from_chat, msg_id)
                ok += 1
        except Forbidden:
            await db(ctx).set_flag(uid, "is_blocked", True)
            failed += 1
        except Exception:  # noqa: BLE001
            failed += 1
        await asyncio.sleep(0.05)  # Telegram chegarasi: ~30 xabar/soniya
    await ctx.bot.send_message(report_chat, f"✅ Tarqatish tugadi: {ok} ta yuborildi, {failed} ta yetmadi.")


FLAG_CMDS = {
    "ban": ("is_banned", True, "⛔ Cheklandi"),
    "unban": ("is_banned", False, "✅ Cheklov olindi"),
    "vip": ("is_vip", True, "⭐ VIP berildi (limitlarsiz)"),
    "unvip": ("is_vip", False, "VIP olib tashlandi"),
}


def flag_cmd(name: str):
    flag, value, done = FLAG_CMDS[name]

    async def handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        if not ctx.args or not ctx.args[0].isdigit():
            await update.effective_message.reply_text(f"Ishlatish: /{name} <user_id>")
            return
        uid = int(ctx.args[0])
        found = await db(ctx).set_flag(uid, flag, value)
        await update.effective_message.reply_text(f"{done}: {uid}" if found else "Foydalanuvchi topilmadi.")

    return handler


async def cmd_user(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not ctx.args or not ctx.args[0].isdigit():
        await update.effective_message.reply_text("Ishlatish: /user <user_id>")
        return
    uid = int(ctx.args[0])
    u = await db(ctx).get_user(uid)
    if not u:
        await update.effective_message.reply_text("Foydalanuvchi topilmadi.")
        return
    s = await db(ctx).user_stats(uid)
    await update.effective_message.reply_text(
        f"👤 <b>{html.escape(u['full_name'] or '')}</b> {('@' + html.escape(u['username'])) if u['username'] else ''}\n"
        f"ID: <code>{uid}</code>\nRo'yxatdan: {u['created_at'][:16]} · oxirgi: {u['last_seen'][:16]}\n"
        f"Sozlama: {u['voice']} / {u['style']} / {u['pace']} / {u['fmt']}\n"
        f"🔊 {s['tts'][0]} ta · 📝 {s['stt'][0]} ta\n"
        f"Holat: {'⛔ cheklangan' if u['is_banned'] else '🚫 bloklagan' if u['is_blocked'] else '✅ faol'}"
        f"{' · ⭐ VIP' if u['is_vip'] else ''}\n\n" + await limits.quota_text(db(ctx), uid),
        parse_mode=ParseMode.HTML)


async def _edit(q, text: str) -> None:
    with contextlib.suppress(BadRequest):
        await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=kb.admin_panel())


def register(app: Application) -> None:
    app.add_handler(MessageHandler(ADMINS & filters.ChatType.PRIVATE & filters.UpdateType.MESSAGE,
                                   capture_broadcast), group=-1)
    app.add_handler(CommandHandler("admin", cmd_admin, filters=ADMINS))
    for name in FLAG_CMDS:
        app.add_handler(CommandHandler(name, flag_cmd(name), filters=ADMINS))
    app.add_handler(CommandHandler("user", cmd_user, filters=ADMINS))
    app.add_handler(CallbackQueryHandler(on_admin_callback, pattern=r"^adm:"))
