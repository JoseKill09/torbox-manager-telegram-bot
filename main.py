"""Punto de entrada: python main.py"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand, BotCommandScopeChat

from app import __version__, config, screens, tracker
from app.context import Ctx
from app.db import Database
from app.handlers import account, admin, downloads, feedback, guest, guest_admin, inline, menu, search, settings, text
from app.http import Http
from app.middlewares import KeyGate, UserMiddleware, on_error
from app.search.engine import SearchEngine
from app.state import State
from app.torbox import TorBoxClient
from app.ui.blocks import Btn, H, KV, P, Screen, code
from app.ui.render import Renderer

COMMANDS = [
    BotCommand(command="start", description="Menú principal"),
    BotCommand(command="buscar", description="Buscar un torrent"),
    BotCommand(command="descargas", description="Mis descargas en TorBox"),
    BotCommand(command="link", description="Enviar un enlace web a TorBox"),
    BotCommand(command="cuenta", description="Mi cuenta de TorBox"),
    BotCommand(command="ajustes", description="Ajustes y filtros"),
    BotCommand(command="ayuda", description="Cómo se usa"),
    BotCommand(command="contacto", description="Escribir al administrador del bot"),
    BotCommand(command="acerca", description="Acerca de este bot (no oficial)"),
    BotCommand(command="simple", description="Desactivar los Rich Messages (si no los ves)"),
    BotCommand(command="rich", description="Volver a activar los Rich Messages"),
]
ADMIN_COMMANDS = COMMANDS + [
    BotCommand(command="admin", description="Panel de administración"),
    BotCommand(command="post", description="Difundir un mensaje a todos"),
    BotCommand(command="addsource", description="Añadir un buscador: nombre url?q={q}"),
]


SHORT_DESC = "Bot NO oficial de TorBox: cubre lo que el oficial no tiene. Oficial: @torboxapp_command_bot"
LONG_DESC = (
    "Busca torrents y envíalos a tu cuenta de TorBox con un toque, con avisos cuando terminen y búsqueda inline.\n\n"
    "⚠️ Bot NO oficial: lo ha hecho un usuario de TorBox para cubrir las funciones que el bot oficial (@torboxapp_command_bot) no tiene. "
    "No tiene relación con TorBox. Necesitas tu propia API Key de TorBox para usarlo."
)


def setup_logging() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


def build_ctx(bot: Bot, db: Database, http: Http) -> Ctx:
    return Ctx(
        bot=bot,
        db=db,
        http=http,
        tb=TorBoxClient(http),
        engine=SearchEngine(http, db),
        render=Renderer(bot, db),
        state=State(),
        owner_id=config.OWNER_ID,
    )


def build_dispatcher(ctx: Ctx) -> Dispatcher:
    dp = Dispatcher(ctx=ctx)
    dp.message.outer_middleware(UserMiddleware(ctx))
    dp.callback_query.outer_middleware(UserMiddleware(ctx))
    dp.inline_query.outer_middleware(UserMiddleware(ctx))
    dp.message.outer_middleware(KeyGate(ctx))
    dp.callback_query.outer_middleware(KeyGate(ctx))
    # El orden importa: el router de texto libre va el último.
    for r in (admin.router, guest_admin.router, feedback.admin_router, inline.router, guest.router, menu.router, search.router, downloads.router, account.router, settings.router, feedback.router, text.router):
        dp.include_router(r)
    dp.errors.register(on_error)
    return dp


async def setup_profile(bot: Bot) -> None:
    """Comandos y descripción del perfil (la descripción avisa de que el bot no es oficial)."""
    log = logging.getLogger("main")
    for call, label in (
        (lambda: bot.set_my_commands(COMMANDS), "comandos"),
        (lambda: bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=config.OWNER_ID)) if config.OWNER_ID else asyncio.sleep(0), "comandos del admin"),
        (lambda: bot.set_my_short_description(short_description=SHORT_DESC), "descripción corta"),
        (lambda: bot.set_my_description(description=LONG_DESC), "descripción"),
    ):
        try:
            await call()
        except Exception as exc:
            log.warning("No se pudo actualizar %s: %s", label, exc)


async def announce_start(ctx: Ctx) -> None:
    if not config.OWNER_ID:
        return
    c = ctx.db.user_counts()
    rows = [
        ("Versión", __version__),
        ("Usuarios", f"{c['total']} · con TorBox {c['with_key']}"),
        ("Rich Messages", "activados" if ctx.render.rich_enabled() else "apagados"),
        ("Buscadores", ", ".join(ctx.engine.label(n) for n in ctx.engine.available()) or "ninguno"),
    ]
    blocks = [H("🟢 Bot iniciado"), KV(rows)]
    try:
        me = await ctx.bot.get_me()
        if not getattr(me, "supports_inline_queries", False):
            blocks.append(P(["⚠️ La búsqueda inline está desactivada. Actívala en @BotFather: ", code("/setinline"), " → elige este bot → escribe un texto de ejemplo (p. ej. «buscar en mis archivos»). Opcional: ", code("/setinlinefeedback"), " → Enabled, para que el enlace se cree solo al elegir el resultado."]))
    except Exception:
        pass
    try:
        await ctx.render.send(config.OWNER_ID, Screen(blocks, [[Btn("🛠 Administración", cb="x:home", style="primary")]]))
    except Exception as exc:
        logging.getLogger("main").warning("No pude avisar al administrador: %s", exc)


async def main() -> None:
    setup_logging()
    log = logging.getLogger("main")
    if not config.TELEGRAM_TOKEN:
        log.error("Falta TELEGRAM_BOT_TOKEN en el archivo .env")
        sys.exit(1)

    db = Database().open()
    http = Http()
    bot = Bot(token=config.TELEGRAM_TOKEN)
    ctx = build_ctx(bot, db, http)
    dp = build_dispatcher(ctx)

    me = await bot.get_me()
    screens.BOT_USERNAME = me.username or screens.BOT_USERNAME
    log.info("TorBox Bot %s · @%s · Rich=%s", __version__, me.username, ctx.render.rich_enabled())
    await setup_profile(bot)

    track_task = asyncio.create_task(tracker.run(ctx), name="tracker")
    await announce_start(ctx)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types(), handle_signals=True)
    finally:
        track_task.cancel()
        await asyncio.gather(track_task, return_exceptions=True)
        await http.close()
        await bot.session.close()
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
