"""Handler registration: every command and message handler from the legacy bot.

Command names mirror ``timerbot31.bot_timer.__init__`` exactly (plus the new
``/repeat`` and ``/hapus`` timer commands), including the message-handler
group numbers (1-8) so the order of effects is unchanged.
Legacy disabled commands (``/cm``, ``/cyt``, ``/usmedia``, ``/umedia``,
``/itungin``) are registered only when ``ENABLE_LEGACY_COMMANDS=true``.
"""
from __future__ import annotations

import logging

from telegram import MessageEntity
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from timerbot.config import Settings
from timerbot.infrastructure.telegram.cooldown import (
    GATE_KEY,
    MessageCooldown,
    MessageGate,
)
from timerbot.infrastructure.telegram.handlers import (
    admin,
    afk,
    asl,
    bantuan,
    berita,
    example,
    kawal_corona,
    langdetect,
    legacy,
    me,
    media,
    nsfw,
    qotd,
    rekam,
    reputasi,
    setting,
    spam,
    status,
    timer,
)

logger = logging.getLogger(__name__)


def register_handlers(application: Application, settings: Settings) -> None:
    """Attach every handler to ``application``."""
    # --- Per-user message gate: cooldown + FIFO queue --------------------
    # Enforced by QueueApplication.process_update (wraps every handler group):
    # one message per user per MESSAGE_COOLDOWN_SECONDS, and a message that
    # passes the cooldown while the user's earlier update is still running
    # waits on the user's lock and is processed after it finishes.
    application.bot_data[GATE_KEY] = MessageGate(
        MessageCooldown(settings.message_cooldown_seconds)
    )

    # --- Command handlers (group 0) -------------------------------------
    commands = [
        ("log", admin.get_log),
        ("eval", admin.handle_eval),
        ("bash", admin.handle_bash),
        ("restart_pull", admin.restart_pull),
        ("restart", admin.restart),
        ("start", timer.start),
        ("afk", afk.set_afk),
        ("setbio", me.set_bio),
        ("bio", me.bio),
        ("setme", me.set_me),
        ("me", me.me),
        ("qotd", qotd.qotd),
        ("dqotd", qotd.dqotd),
        ("xqotd", qotd.xqotd),
        ("rqotd", qotd.rqotd),
        ("sqotd", qotd.sqotd),
        ("setting", setting.setting),
        ("berita", berita.berita),
        ("baca", rekam.baca),
        ("tulis", rekam.tulis),
        ("judul", rekam.judul),
        ("help", bantuan.help),
        ("help_qotd", bantuan.help_qotd),
        ("help_timer", bantuan.help_timer),
        ("help_jadwal_sholat", bantuan.help_jadwal_sholat),
        ("agenda", timer.agenda),
        ("hapus", timer.hapus),
        ("media", media.media),
        ("smedia", media.smedia),
        ("xmedia", media.xmedia),
        ("rmedia", media.rmedia),
        ("set", timer.set_timer),
        ("repeat", timer.repeat),
        ("hitung", timer.hitung),
        ("rg", reputasi.reputasi_good),
        ("rb", reputasi.reputasi_bad),
        ("sertifikat", reputasi.sertifikat),
        ("cor", kawal_corona.cor),
        ("corstat", kawal_corona.corstat),
        ("lupaumur", asl.lupaUmur),
        ("setumur", asl.setUmur),
        ("spam", spam.spam),
        ("status", status.status),
        ("ping", status.ping),
        ("ex_rich_text", example.rich_text),
        ("ex_rich_html", example.rich_html),
        ("ex_html", example.rich_html_legacy),
        ("ex_button", example.button),
        ("ex_markup", example.markup),
        ("ex_poll", example.poll),
        ("ex_dice", example.dice),
        ("ex_location", example.location),
    ]
    for command, callback in commands:
        application.add_handler(CommandHandler(command, callback))
    application.add_handler(CallbackQueryHandler(example.button_callback, pattern=r"^ex:"))
    application.add_handler(
        CallbackQueryHandler(setting.setting_callback, pattern=r"^set:")
    )

    # --- Message handlers with the legacy group numbers ------------------
    application.add_handler(
        MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, asl.asl)
    )
    application.add_handler(
        MessageHandler(
            filters.Entity(MessageEntity.MENTION)
            | filters.Entity(MessageEntity.TEXT_MENTION)
            | filters.REPLY,
            afk.reply_afk,
        ),
        group=1,
    )
    application.add_handler(MessageHandler(filters.ALL, langdetect.echo), group=2)
    application.add_handler(
        MessageHandler(
            filters.TEXT
            | filters.VIDEO
            | filters.PHOTO
            | filters.Document.ALL
            | filters.FORWARDED
            | filters.Sticker.ALL,
            rekam.isi,
        ),
        group=3,
    )
    application.add_handler(MessageHandler(~filters.COMMAND, afk.sudah_nongol), group=4)
    application.add_handler(MessageHandler(filters.TEXT, asl.check_age), group=5)
    application.add_handler(MessageHandler(filters.TEXT, spam.cekspam), group=7)
    application.add_handler(
        MessageHandler(
            filters.TEXT | filters.VIDEO | filters.PHOTO | filters.Document.ALL | filters.FORWARDED,
            nsfw.cek,
        ),
        group=8,
    )

    # --- Optional legacy commands ----------------------------------------
    if settings.enable_legacy_commands:
        logger.info("Registering legacy commands: /cm /cyt /usmedia /umedia [/itungin]")
        application.add_handler(CommandHandler("cm", legacy.cm))
        application.add_handler(CommandHandler("cyt", legacy.cyt))
        application.add_handler(CommandHandler("usmedia", legacy.usmedia))
        application.add_handler(CommandHandler("umedia", legacy.umedia))
        application.add_handler(CommandHandler("itungin", legacy.itungin))
        application.add_handler(
            CallbackQueryHandler(legacy.yt_callback, pattern=r"^yt\|")
        )
        # Whitelisted chats: plain links are downloaded automatically (no /cm, /cyt).
        application.add_handler(
            MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, legacy.autodl),
            group=6,
        )
