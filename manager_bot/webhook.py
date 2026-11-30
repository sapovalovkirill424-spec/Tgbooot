import logging
import os
import secrets

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

from manager_bot import handlers
from manager_bot.config import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

WEBHOOK_PATH = "/webhook"


def build_bot() -> Bot:
    return Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(handlers.router)
    return dp


async def on_startup(bot: Bot, base_url: str):
    await handlers.set_commands(bot)
    secret = config.webhook_secret or secrets.token_urlsafe(32)
    url = base_url.rstrip("/") + WEBHOOK_PATH
    await bot.set_webhook(url, secret_token=secret, drop_pending_updates=True)
    logger.info("Webhook установлен: %s", url)


def create_app() -> web.Application:
    if not config.bot_token:
        raise SystemExit("BOT_TOKEN не задан (переменные окружения или .env)")
    if not config.webhook_url:
        raise SystemExit(
            "WEBHOOK_URL не задан. На Render он подставляется автоматически "
            "(RENDER_EXTERNAL_URL). Локально используйте режим polling: python -m manager_bot.main"
        )

    bot = build_bot()
    dp = build_dispatcher()

    app = web.Application()
    SimpleRequestHandler(
        dispatcher=dp,
        bot=bot,
        secret_token=config.webhook_secret or None,
    ).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)

    async def on_webhook_ready(app: web.Application):
        await on_startup(bot, config.webhook_url)

    app.on_startup.append(on_webhook_ready)
    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    web.run_app(create_app(), host="0.0.0.0", port=port)
