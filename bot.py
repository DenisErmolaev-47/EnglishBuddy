import asyncio
import logging
import os
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import SimpleEventIsolation
from dotenv import load_dotenv

from database.repository import Dictionary
from handlers import learning, reminders, vocabulary
from handlers.navigation import NavigationMiddleware

ROOT = Path(__file__).resolve().parent


def create_dispatcher():
    dp = Dispatcher(events_isolation=SimpleEventIsolation())
    dp.message.outer_middleware(NavigationMiddleware())
    dp.include_routers(learning.router, reminders.router, vocabulary.router)
    return dp


async def main():
    load_dotenv(ROOT / ".env")
    if not os.getenv("BOT_TOKEN"):
        raise SystemExit("Укажите BOT_TOKEN в .env")

    db = Dictionary(ROOT / "buddy.sqlite3")
    dp = create_dispatcher()
    async with Bot(os.environ["BOT_TOKEN"]) as bot:
        scheduler = reminders.start_scheduler(bot, db)
        try:
            await dp.start_polling(bot, db=db, close_bot_session=False)
        finally:
            scheduler.shutdown(wait=False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
