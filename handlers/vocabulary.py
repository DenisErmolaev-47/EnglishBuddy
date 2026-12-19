import secrets

from aiogram import F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database.repository import Dictionary, DuplicateWord
from handlers.navigation import ADD, CANCEL, LEVEL, LIST, TOPIC, buttons, menu, private_router
from models.card import LEVELS, Card
from services.language import GenerationError, generate
from services.progress import progress_text
from services.vocabulary import read_items, resolve

router = private_router()


class Mode(StatesGroup):
    topic = State()
    choosing = State()
    editing = State()


def summary(saved, skipped):
    lines = [f"Добавлено слов и выражений — {len(saved)}."]

    if saved:
        lines.append(", ".join(saved))

    if skipped:
        lines.append("Уже в словаре — " + ", ".join(skipped))

    return "\n".join(lines)


@router.message(Command("start", "help", "cancel"))
@router.message(F.text == CANCEL)
async def home(m: Message, db: Dictionary):
    level = db.level(m.from_user.id)
    await m.answer(
        f"English Buddy · {level}\n\nПришлите слово или выберите «По теме».\n"
        "Пары вида book = книга сохраняются локально. Для перевода и обучения "
        "модели могут передаваться уровень, слова, задания и ответы.",
        reply_markup=menu,
    )


@router.message(F.text == LEVEL)
async def levels(m: Message, db: Dictionary):
    choices = [(level, f"level:{level}") for level in LEVELS]
    await m.answer(
        f"Ваш уровень — {db.level(m.from_user.id)}. Выберите новый.",
        reply_markup=buttons(choices[:3], choices[3:]),
    )


@router.callback_query(F.data.startswith("level:"))
async def set_level(q: CallbackQuery, db: Dictionary):
    level = db.level(q.from_user.id, q.data.split(":")[1])
    await q.answer()
    await q.message.edit_text("Теперь ваш уровень — " + level)


def vocabulary(cards):
    return "\n".join(f"{n}. {card.en} — {card.ru}" for n, card in enumerate(cards, 1))


async def show_page(m, db, uid, offset):
    rows = db.page(uid, offset)
    if not rows and offset:
        return await show_page(m, db, uid, 0)
    if not rows:
        return await m.answer("Словарь пока пуст. Пришлите первое слово.", reply_markup=menu)
    options, cards = [], []
    for n, row in enumerate(rows[:8], 1):
        card = Card.model_validate_json(row["card"])
        cards.append(card)
        options.append([(f"{n}. {card.en}", f"view:{row['id']}:{offset}")])
    nav = []

    if offset:
        nav.append(("← Назад", f"page:{offset - 8}"))

    if len(rows) > 8:
        nav.append(("Далее →", f"page:{offset + 8}"))

    if nav:
        options.append(nav)
    await m.answer(
        f"Мой словарь · страница {offset // 8 + 1}\n\n{vocabulary(cards)}", reply_markup=buttons(*options)
    )


@router.message(F.text == LIST)
async def listing(m: Message, db: Dictionary):
    await show_page(m, db, m.from_user.id, 0)


@router.callback_query(F.data.regexp(r"^page:\d+$"))
async def page(q: CallbackQuery, state: FSMContext, db: Dictionary):
    await state.clear()
    await q.answer()
    await show_page(q.message, db, q.from_user.id, int(q.data.split(":")[1]))


async def show_card(m, row, offset):
    card = Card.model_validate_json(row["card"])
    ref = f"{row['id']}:{offset}"
    await m.answer(
        card.display() + "\n\n" + progress_text(row) + f"\n\n{row['topic']} · {row['added_at'][:10]}",
        reply_markup=buttons(
            [("Пример и синонимы ↻", "more:" + ref)],
            [("Изменить", "edit:" + ref), ("Удалить", "ask:" + ref)],
            [("← К словарю", f"page:{offset}")],
        ),
    )


async def start_edit(m, state, card, wid, offset):
    await state.set_state(Mode.editing)
    await state.update_data(wid=wid, offset=offset)

    await m.answer(
        "Пришлите исправленную пару или одно слово "
        "для нового перевода.\n"
        f"{card.en} = {card.ru}\n"
        "Ручная правка удалит пример и синонимы. Замена английского слова также обнулит прогресс."
    )


async def confirm_delete(m, state, card, row, offset):
    wid = row["id"]
    await state.update_data(pending_delete=(wid, row["card"]))
    await m.answer(
        f"Удалить «{card.en}»?",
        reply_markup=buttons([("Удалить", f"delete:{wid}:{offset}"), ("Оставить", f"view:{wid}:{offset}")]),
    )


@router.callback_query(F.data.regexp(r"^(view|edit|more|ask|delete):\d+:\d+$"))
async def action(q: CallbackQuery, state: FSMContext, db: Dictionary):
    op, word_id, page_offset = q.data.split(":")
    wid, offset = int(word_id), int(page_offset)
    uid, m = q.from_user.id, q.message
    row = db.get(uid, wid)

    if not row:
        return await q.answer("Карточка недоступна", show_alert=True)
    if op == "delete":
        pending = (await state.get_data()).get("pending_delete")
        if pending != (wid, row["card"]):
            return await q.answer("Подтверждение устарело. Откройте карточку заново.", show_alert=True)
    await q.answer()
    await state.clear()
    card = Card.model_validate_json(row["card"])

    if op == "edit":
        return await start_edit(m, state, card, wid, offset)
    if op == "ask":
        return await confirm_delete(m, state, card, row, offset)
    if op == "delete":
        db.delete(uid, wid)
        await m.edit_text(f"Удалено — {card.en}")

        return await show_page(m, db, uid, offset)

    if op == "more":
        await m.answer("Подбираю пример и синонимы…")

        try:
            new = (await generate(db.level(uid), items=[{"en": card.en, "ru": card.ru}]))[0]
        except GenerationError as exc:
            return await m.answer(str(exc))
        db.edit(uid, wid, new)
        row = db.get(uid, wid)
    await show_card(m, row, offset)


@router.message(F.text == TOPIC)
async def ask_topic(m: Message, state: FSMContext):
    await state.set_state(Mode.topic)
    await m.answer("Введите тему, например «В аэропорту» или «Разработка игр».")


def selection(data):
    rows = []

    for i, card in enumerate(data["cards"]):
        mark = "✅ " if i in data["chosen"] else "▫️ "
        rows.append([(f"{mark}{i + 1}. {card.en}", f"pick:{data['token']}:{i}")])
    rows.append([("Сохранить выбранные", f"pick:{data['token']}:save")])

    return buttons(*rows)


@router.message(Mode.topic, F.text)
async def propose(m: Message, state: FSMContext, db: Dictionary):
    topic = m.text.strip()

    if not 1 <= len(topic) <= 80:
        return await m.answer("Введите тему длиной до 80 символов.")
    await m.answer("Составляю подборку…")

    try:
        cards = await generate(db.level(m.from_user.id), topic=topic)
    except GenerationError as exc:
        return await m.answer(str(exc))
    data = {"cards": cards, "chosen": [], "topic": topic, "token": secrets.token_hex(4)}
    await state.set_state(Mode.choosing)
    await state.set_data(data)
    await m.answer(
        f"{topic}\n\n{vocabulary(cards)}\n\nОтметьте слова и сохраните выбор.", reply_markup=selection(data)
    )


@router.callback_query(F.data.regexp(r"^pick:[0-9a-f]{8}:(save|[0-7])$"))
async def pick(q: CallbackQuery, state: FSMContext, db: Dictionary):
    _, token, choice = q.data.split(":")
    data = await state.get_data()

    if token != data.get("token") or "chosen" not in data:
        return await q.answer("Подборка устарела. Создайте новую.", show_alert=True)
    chosen = data["chosen"]

    if choice == "save":
        if not chosen:
            return await q.answer("Сначала отметьте слова")
        result = db.add(q.from_user.id, [data["cards"][i] for i in sorted(chosen)], data["topic"])
        await state.clear()
        await q.answer()

        return await q.message.edit_text(summary(*result))
    index = int(choice)
    if index >= len(data["cards"]):
        return await q.answer("Слово недоступно.")
    if index in chosen:
        chosen.remove(index)
    else:
        chosen.append(index)
    await state.set_data(data)
    await q.answer()
    await q.message.edit_reply_markup(reply_markup=selection(data))


@router.message(F.text == ADD)
async def adding(m: Message):
    await m.answer(
        "До 10 слов, каждое с новой строки или через точку с запятой.\n"
        "Например\ntake off\nпутешествие\nbook = книга"
    )


@router.message(Mode.choosing)
async def waiting(m: Message):
    await m.answer("Отметьте слова кнопками выше или нажмите «Отмена».")


@router.message(F.text)
async def save(m: Message, state: FSMContext, db: Dictionary):
    uid = m.from_user.id
    editing = await state.get_state() == Mode.editing.state

    try:
        items = read_items(m.text)

        if editing and len(items) != 1:
            raise ValueError
    except ValueError:
        return await m.answer("Нужно до 10 слов или пар вида book = книга. При правке нужна одна запись.")

    if not editing and len(items) == 1 and isinstance(items[0], dict) and "en" in items[0]:
        existing = db.get_by_word(uid, items[0]["en"])
        if existing:
            await state.clear()
            await m.answer("Уже в словаре", reply_markup=menu)
            return await show_card(m, existing, 0)
    if any(isinstance(i, dict) for i in items):
        await m.answer("Готовлю перевод и примеры…")

    try:
        cards = await resolve(db.level(uid), items)
    except GenerationError as exc:
        return await m.answer(str(exc))

    if editing:
        data = await state.get_data()
        wid = data["wid"]

        try:
            changed = db.edit(uid, wid, cards[0])
        except DuplicateWord:
            return await m.answer("Такое слово уже есть. Пришлите другую пару или нажмите «Отмена».")
        await state.clear()

        if changed:
            return await show_card(m, db.get(uid, wid), data["offset"])

        return await m.answer("Карточка уже удалена.")
    saved, skipped = db.add(uid, cards)
    await state.clear()
    await m.answer(summary(saved, skipped), reply_markup=menu)

    if len(cards) == 1 and saved:
        await show_card(m, db.get_by_word(uid, cards[0].en), 0)
