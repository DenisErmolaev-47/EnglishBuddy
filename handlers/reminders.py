import logging

from aiogram import Bot, F
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.types import CallbackQuery, Message
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from database.repository import Dictionary
from handlers.navigation import REMINDERS, buttons, private_router

router = private_router()

logger = logging.getLogger(__name__)


async def send_reminders(bot, dictionary):
    for row in dictionary.due_reminders():
        uid = row["user_id"]
        due = row["due"]

        if not dictionary.reminders_enabled(uid):
            continue

        try:
            await bot.send_message(
                uid,
                f"🔔 Время повторить английский!\nКоличество слов для повторения: {due}"
                "\nНажмите «🎓 Проверка знаний».",
            )
            dictionary.mark_sent(uid)
        except TelegramForbiddenError:
            dictionary.set_reminders(uid, False)
        except TelegramAPIError as exc:
            logger.warning("Не удалось отправить напоминание: %s", type(exc).__name__)


def start_scheduler(bot: Bot, dictionary: Dictionary):
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        send_reminders,
        "interval",
        minutes=10,
        args=[bot, dictionary],
        id="review_reminders",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()

    return scheduler


def reminders_keyboard(enabled: bool):
    label = "🔕 Отключить" if enabled else "🔔 Включить"
    action = "reminders:off" if enabled else "reminders:on"
    return buttons([(label, action)], [("Закрыть", "reminders:close")])


def reminders_text(enabled: bool):
    status = "✅ Включены" if enabled else "❌ Отключены"

    return f"🔔 Напоминания · {status}\nПри наличии слов к повторению пишем не чаще раза в сутки."


@router.message(F.text == REMINDERS)
async def show_reminders(message: Message, db: Dictionary):
    enabled = db.reminders_enabled(message.from_user.id)
    await message.answer(reminders_text(enabled), reply_markup=reminders_keyboard(enabled))


@router.callback_query(F.data.in_(["reminders:on", "reminders:off"]))
async def change_reminders(callback: CallbackQuery, db: Dictionary):
    enabled = callback.data == "reminders:on"
    db.set_reminders(callback.from_user.id, enabled)
    await callback.answer("Напоминания включены" if enabled else "Напоминания отключены")
    await callback.message.edit_text(reminders_text(enabled), reply_markup=reminders_keyboard(enabled))


@router.callback_query(F.data == "reminders:close")
async def close_reminders(callback: CallbackQuery):
    await callback.answer()
    await callback.message.delete()
