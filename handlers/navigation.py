from aiogram import BaseMiddleware, F, Router
from aiogram.enums import ChatType
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

ADD = "➕ Добавить"
TOPIC = "🌍 По теме"
LIST = "📚 Мой словарь"
LEVEL = "🎯 Уровень"
TRAINING = "🎓 Проверка знаний"
EXERCISES = "📝 Упражнения"
STATISTICS = "📊 Моя статистика"
REMINDERS = "🔔 Напоминания"
CANCEL = "Отмена"

MENU_ROWS = ((ADD, TOPIC), (LIST, LEVEL), (TRAINING, EXERCISES), (STATISTICS, REMINDERS), (CANCEL,))
MENU_BUTTONS = {label for row in MENU_ROWS for label in row}
menu = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=label) for label in row] for row in MENU_ROWS], resize_keyboard=True
)


def private_router():
    router = Router()
    router.message.filter(F.chat.type == ChatType.PRIVATE)
    router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
    return router


def buttons(*rows):
    keyboard = []
    for row in rows:
        keyboard.append([InlineKeyboardButton(text=label, callback_data=value) for label, value in row])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


class NavigationMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        text = event.text or ""
        command = text.partition(" ")[0].partition("@")[0]
        if text in MENU_BUTTONS or command in {"/start", "/help", "/cancel"}:
            await data["state"].clear()
            data["raw_state"] = None
        return await handler(event, data)
