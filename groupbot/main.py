"""Entry point: startup, scheduler, flush of the RAM buffer on shutdown."""
import asyncio
import logging
import time
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeChatAdministrators
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from . import config
from .assist import Assistant
from .handlers import INTRO, post, router, update_and_post
from .storage import Store
from .tips import Brain


async def setup_commands(bot: Bot) -> None:
    everyone = [
        BotCommand(command="savol", description="Savol berish: /savol matn"),
        BotCommand(command="tafsir", description="Xabarni tushuntirish (javob tariqasida)"),
        BotCommand(command="ovoz", description="Xabardan so'rovnoma tuzish"),
        BotCommand(command="about", description="Bot haqida"),
    ]
    try:
        await bot.set_my_commands(everyone, scope=BotCommandScopeChat(chat_id=config.GROUP_ID))
        await bot.set_my_commands(everyone + [
            BotCommand(command="kuzatuv", description="Kuzatuv muddati: /kuzatuv N kun"),
            BotCommand(command="tavsiya", description="Kundalik maslahatni hozir yuborish"),
        ], scope=BotCommandScopeChatAdministrators(chat_id=config.GROUP_ID))
    except Exception:
        logging.exception("Could not set the command menu")


async def daily(bot: Bot, brain: Brain, sched: AsyncIOScheduler) -> None:
    brain.store.decay()
    await basic(bot, brain, sched)


async def basic(bot: Bot, brain: Brain, sched: AsyncIOScheduler, retry: bool = True) -> None:
    """Post the daily tip; if the LLM fails, try once more a bit later instead of skipping the day."""
    text = await brain.basic_tip()
    if text:
        await post(bot, text, "bt")
    elif retry:
        sched.add_job(basic, "date", run_date=datetime.now() + timedelta(minutes=config.BASIC_RETRY_MINUTES),
                      args=[bot, brain, sched, False])


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    if not (config.BOT_TOKEN and config.GROUP_ID and config.SALT):
        raise SystemExit("BOT_TOKEN, GROUP_ID and SALT must be set in .env")

    bot = Bot(config.BOT_TOKEN)
    store = Store(config.DB_PATH, config.SALT)
    brain = Brain(store)
    dp = Dispatcher(brain=brain, assistant=Assistant(store))
    dp.include_router(router)

    me = await bot.get_me()
    logging.info("Bot started: @%s, GROUP_ID=%s", me.username, config.GROUP_ID)
    await setup_commands(bot)
    if store.get("started_at") == 0:
        store.put("started_at", time.time())
        try:
            await bot.send_message(config.GROUP_ID, INTRO)
        except Exception:
            logging.exception("Intro not sent (check GROUP_ID, membership, write rights)")

    sched = AsyncIOScheduler(timezone=config.TIMEZONE)
    sched.add_job(daily, "cron", hour=config.BASIC_TIP_HOUR, minute=config.BASIC_TIP_MINUTE, args=[bot, brain, sched])
    # Retries a failed context update even if the chat goes quiet.
    sched.add_job(update_and_post, "interval", minutes=config.RETRY_MINUTES, args=[bot, brain])
    sched.start()
    try:
        # Pending updates are kept: messages sent while the bot was down (up to 24 h) are processed.
        # close_bot_session=False: the shutdown flush below may still post a tip.
        await dp.start_polling(bot, allowed_updates=["message", "callback_query"], close_bot_session=False)
    finally:
        sched.shutdown(wait=False)
        try:  # let a running update finish, then fold the rest of the RAM buffer before exit
            await asyncio.wait_for(_flush(bot, brain), config.SHUTDOWN_FLUSH_SECONDS)
        except Exception as e:
            logging.warning("Shutdown flush failed (%s)", type(e).__name__)
        await bot.session.close()


async def _flush(bot: Bot, brain: Brain) -> None:
    async with brain.lock:
        pass
    await update_and_post(bot, brain, force=True)


def run() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    run()
