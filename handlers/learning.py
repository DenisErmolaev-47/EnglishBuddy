import secrets

from aiogram import F
from aiogram.fsm.state import State, StatesGroup

from handlers.navigation import CANCEL, EXERCISES, STATISTICS, TRAINING, buttons, private_router
from services.assessment import AssessmentError, assess_answer
from services.exercises import ExerciseError, build_exercise, translation_questions
from services.progress import get_statistics, progress_text, record_answer

router = private_router()
DIRECTIONS = {"en_ru": "🇬🇧 Английский → Русский", "ru_en": "🇷🇺 Русский → Английский"}
INSTRUCTIONS = {
    "translation": "Переведите на английский",
    "gap": "Вставьте пропущенное слово",
    "synonym": "Подберите английский синоним",
    "choice": "Выберите правильный ответ",
}


MENUS = {TRAINING: DIRECTIONS, EXERCISES: INSTRUCTIONS}


class Learning(StatesGroup):
    choosing = State()
    answering = State()


@router.message(F.text == STATISTICS)
async def show_statistics(message, db):
    stats = get_statistics(db, message.from_user.id)
    await message.answer(
        f"📊 Ваш прогресс\n\nВсего слов — {stats['total']}\n"
        f"Новых — {stats['new']}\nИзучается — {stats['learning']}\nВыучено — {stats['learned']}\n\n"
        f"Правильных ответов — {stats['correct']}\nОшибок — {stats['incorrect']}\n"
        f"Точность — {stats['accuracy']:g}%\nПора повторить — {stats['due']}"
    )


async def show_menu(message, state, mode, text, previous=None):
    options = MENUS[mode]
    rows = [[(label, f"learn:{kind}")] for kind, label in options.items()]
    await state.set_state(Learning.choosing)
    await state.set_data({"mode": mode, "previous": previous})
    await message.answer(text, reply_markup=buttons(*rows, [(CANCEL, "learn:cancel")]))


@router.message(F.text.in_({TRAINING, EXERCISES}))
async def start_learning(message, state):
    text = "Выберите вид упражнения."
    if message.text == TRAINING:
        text = "Выберите направление. Досрочные верные ответы учитываются в точности, но не увеличивают серию."
    await show_menu(message, state, message.text, text)


@router.message(Learning.choosing)
async def wait_for_selection(message):
    await message.answer("Выберите вариант кнопкой выше или нажмите «Отмена».")


@router.callback_query(F.data.startswith("learn:"))
async def choose(callback, state, db):
    data = await state.get_data()
    mode = data.get("mode")
    kind = callback.data.split(":")[1]
    options = MENUS.get(mode, {})
    if not options or (kind != "cancel" and kind not in options):
        return await callback.answer("Меню устарело.", show_alert=True)
    await callback.answer()
    message = callback.message
    if kind == "cancel":
        await state.clear()
        return await message.edit_text("Занятие отменено.")

    uid = callback.from_user.id
    if mode == TRAINING:
        questions = translation_questions(db, uid, kind)
    else:
        await message.edit_text("Составляю упражнение…")
        try:
            exercise = await build_exercise(db, uid, kind, data["previous"])
        except ExerciseError as exc:
            return await show_menu(message, state, mode, str(exc), data["previous"])
        questions = [exercise] if exercise else []

    if not questions:
        await state.clear()
        return await message.edit_text("Ваш словарь пуст. Сначала добавьте слова.")
    if mode == TRAINING:
        await message.edit_text(options[kind])
    else:
        await message.edit_text("Упражнение готово")
    await state.set_data({"questions": questions, "index": 0, "correct": 0})
    await state.set_state(Learning.answering)
    await send_question(message, state)


async def send_question(message, state):
    data = await state.get_data()
    index, questions = data["index"], data["questions"]
    task = questions[index]
    if task.exercise_type in DIRECTIONS:
        language = "русский" if task.exercise_type == "en_ru" else "английский"
        text = f"Вопрос {index + 1} из {len(questions)}\nПереведите на {language}\n\n{task.question}"
    else:
        text = f"{INSTRUCTIONS[task.exercise_type]}\n\n{task.question}"
    keyboard = None
    if task.options:
        token = secrets.token_hex(4)
        await state.update_data(token=token)
        rows = [[(option, f"answer:{token}:{i}")] for i, option in enumerate(task.options)]
        keyboard = buttons(*rows)
    await message.answer(text, reply_markup=keyboard)


@router.message(Learning.answering, F.text, ~F.text.startswith("/"))
async def text_answer(message, state, db):
    data = await state.get_data()
    task = data["questions"][data["index"]]
    if task.options:
        return await message.answer("Выберите ответ кнопкой под вопросом.")
    await finish(message, state, db, message.from_user.id, task, message.text)


@router.callback_query(F.data.startswith("answer:"))
async def choice_answer(callback, state, db):
    data = await state.get_data()
    parts = callback.data.split(":")
    if len(parts) != 3 or parts[1] != data.get("token"):
        return await callback.answer("Упражнение устарело.", show_alert=True)
    task = data["questions"][data["index"]]
    if parts[2] not in {"0", "1", "2", "3"} or not task.options:
        return await callback.answer("Некорректный вариант.")
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await finish(callback.message, state, db, callback.from_user.id, task, task.options[int(parts[2])])


async def finish(message, state, db, uid, task, answer):
    try:
        result = await assess_answer(task.question, task.answer, answer, task.exercise_type, task.explanation)
    except AssessmentError:
        return await message.answer("Не удалось проверить ответ. Пришлите его ещё раз.")

    word = record_answer(db, uid, task.word_id, result.correct)
    if not word:
        await state.clear()
        return await message.answer("Карточка удалена. Начните заново.")
    verdict = "✅ Правильно!" if result.correct else f"❌ Правильный ответ — {task.answer}"
    await message.answer(f"{verdict}\n{result.explanation}\n\n{progress_text(word)}")
    if task.exercise_type not in DIRECTIONS:
        return await show_menu(message, state, EXERCISES, "Выберите следующее упражнение.", task.word_id)
    await advance_training(message, state, result.correct)


async def advance_training(message, state, is_correct):
    data = await state.get_data()
    answered = data["index"] + 1
    correct = data["correct"] + int(is_correct)
    total = len(data["questions"])
    if answered < total:
        await state.update_data(index=answered, correct=correct)
        return await send_question(message, state)
    await state.clear()
    await message.answer(
        f"Тренировка завершена!\nВерно — {correct} из {total}\n"
        f"Ошибок — {total - correct}\nРезультат — {correct / total:.0%}"
    )
