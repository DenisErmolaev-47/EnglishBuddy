import json
import os
import tempfile
import unittest
from unittest.mock import patch

from aiogram import Bot
from aiogram.types import Update
from aiohttp import web

from bot import create_dispatcher
from database.repository import Dictionary
from handlers import navigation
from handlers import vocabulary as bot
from models.card import Card
from services.language import GenerationError, generate


class FakeBot(Bot):
    async def __call__(self, method, **kwargs):
        self.calls.append(method)
        return True


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = folder.name + "/test.db"
        self.db = Dictionary(self.path)

    def test_display(self):
        card = Card(
            en="travels",
            ru="путешествия",
            synonyms=[
                "journeys — поездки; trips — поездки, чаще короткие; travelings — странствия",
                "voyages — путешествия; обычно морские",
            ],
        )
        self.assertEqual(
            card.display().splitlines()[-4:],
            [
                "• journeys — поездки",
                "• trips — поездки, чаще короткие",
                "• travelings — странствия",
                "• voyages — путешествия; обычно морские",
            ],
        )
        long = Card(en="dropout", ru="человек, который прекратил учёбу до окончания учебного заведения")
        self.assertEqual(bot.vocabulary([long]), "1. dropout — " + long.ru)
        keyboard = bot.selection({"cards": [long], "chosen": [0], "token": "abc"})
        self.assertEqual(keyboard.inline_keyboard[0][0].text, "✅ 1. dropout")

    def test_storage(self):
        a = Card(en="Take off", ru="взлететь")
        b = Card(en="take   OFF", ru="снять")
        self.assertEqual(self.db.add(1, [a, b]), (["Take off"], ["take OFF"]))
        self.db.add(2, [b])
        self.db.level(1, "B2")
        db = Dictionary(self.path)
        self.assertEqual(db.level(1), "B2")
        wid = db.page(1)[0]["id"]
        self.assertIsNone(db.get(2, wid))
        self.assertFalse(db.edit(2, wid, b))
        self.assertFalse(db.delete(2, wid))
        self.assertTrue(db.get(1, wid))
        self.assertEqual(len(db.page(2)), 1)

    async def test_api(self):
        async def handler(request):
            payload = await request.json()
            self.assertIn("A1", payload["messages"][1]["content"])
            return web.json_response({"choices": [{"message": {"content": content}}]})

        app = web.Application()
        app.router.add_post("/chat/completions", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{runner.addresses[0][1]}"
        with patch.dict(
            os.environ, GIGACHAT_CREDENTIALS="", LLM_BASE_URL=url, LLM_MODEL="fake", LLM_API_KEY="test"
        ):
            content = '{"cards":[{"en":"cat","ru":"кот","example":"A cat sleeps.","example_ru":"Кот спит."}]}'
            self.assertEqual((await generate("A1", items=[{"en": "cat"}]))[0].ru, "кот")
            with self.assertRaises(GenerationError):
                await generate("A1", items=[{"en": "dog"}])
            content = "broken"
            with self.assertRaises(GenerationError):
                await generate("A1", topic="Еда")

    async def test_telegram(self):
        client = FakeBot("123456:fake")
        client.calls = []
        dp = create_dispatcher()
        self.addAsyncCleanup(dp.storage.close)
        self.addAsyncCleanup(client.session.close)
        user = {"id": 5, "first_name": "Test", "is_bot": False}

        async def send(value, click=False):
            msg = {"chat": {"id": 5, "type": "private"}, "from": user, "date": 100, "message_id": 1, "text": value}
            event = {"message": msg}
            if click:
                event = {
                    "callback_query": {
                        "from": user,
                        "data": value,
                        "id": "1",
                        "chat_instance": "a",
                        "message": msg,
                    }
                }
            await dp.feed_update(client, Update(update_id=1, **event), db=self.db)
            return client.calls[-1]

        await self.check_learning(send)
        self.db = Dictionary(self.path + ".second")
        await self.check_vocabulary(send)

    async def check_learning(self, send):
        await send("/start")
        await send(navigation.TRAINING)
        self.assertIn("пуст", (await send("learn:en_ru", True)).text)
        await send("apple = яблоко")
        for direction, answer in [("en_ru", "яблоко"), ("ru_en", "apple")]:
            await send(navigation.TRAINING)
            await send("learn:" + direction, True)
            self.assertIn("100%", (await send(answer)).text)

        for kind in ("translation", "gap", "synonym", "choice"):
            task = {
                "word_id": 1,
                "exercise_type": kind,
                "question": "An ___" if kind == "gap" else "Тест",
                "answer": "apple",
                "explanation": "Пример",
                "options": ["apple", "book", "cat", "pear"] if kind == "choice" else [],
            }
            await send(navigation.EXERCISES)
            with patch("services.exercises.request_llm", return_value=json.dumps(task)):
                reply = await send("learn:" + kind, True)
            if kind == "choice":
                choice = reply.reply_markup.inline_keyboard[0][0].callback_data
                await send(choice, True)
                self.assertIn("устарело", (await send(choice, True)).text)
            else:
                await send("apple")
        row = self.db.get(5, 1)
        self.assertEqual((row["correct"], row["streak"]), (6, 1))

    async def check_vocabulary(self, send):
        await send("/start")
        await send(navigation.LEVEL)
        await send("level:B1", True)
        self.assertEqual(self.db.level(5), "B1")
        await send(navigation.ADD)
        await send("book = книга; cat = кот")
        self.assertIn("1. cat — кот", (await send(navigation.LIST)).text)
        await send("view:1:0", True)
        await send("edit:1:0", True)
        self.assertIn("уже есть", (await send("CAT = кошка")).text)
        await send("book = издание")
        self.assertIn("издание", self.db.get(5, 1)["card"])
        await send("ask:2:0", True)
        await send("delete:2:0", True)
        self.assertIsNone(self.db.get(5, 2))
        await send(navigation.TOPIC)
        with patch(
            "handlers.vocabulary.generate",
            return_value=[Card(en="bus", ru="автобус"), Card(en="car", ru="машина")],
        ) as llm:
            reply = await send("Транспорт")
            llm.assert_awaited_once_with("B1", topic="Транспорт")
        self.assertIn("2. car — машина", reply.text)
        rows = reply.reply_markup.inline_keyboard
        await send(rows[1][0].callback_data, True)
        await send(rows[-1][0].callback_data, True)
        self.assertEqual(len(self.db.page(5)), 2)
        self.assertEqual(self.db.get(5, 3)["topic"], "Транспорт")
        self.assertEqual(self.db.get(5, 3)["normalized"], "car")
        self.assertIn("устарела", (await send(rows[0][0].callback_data, True)).text)

        single = await send("apple = яблоко")
        self.assertIn("apple — яблоко", single.text)
        self.assertIn("Мои слова", single.text)
        with patch("services.vocabulary.generate") as model:
            self.assertIn("apple — яблоко", (await send("APPLE")).text)
            model.assert_not_awaited()
        await send("ask:4:0", True)
        await send("edit:4:0", True)
        await send("pear = груша")
        self.assertIn("устарело", (await send("delete:4:0", True)).text)
        self.assertEqual(self.db.get(5, 4)["normalized"], "pear")
        for button in (navigation.TRAINING, navigation.EXERCISES):
            await send(button)
            self.assertIn("кнопкой", (await send("bird = птица")).text)
            self.assertEqual(len(self.db.page(5)), 3)

        await send(navigation.REMINDERS)
        await send("reminders:on", True)
        self.assertTrue(self.db.reminders_enabled(5))
        await send("reminders:off", True)
        self.assertFalse(self.db.reminders_enabled(5))

    async def test_topic_size(self):

        from services.language import generate_once

        card = {"en": "cat", "ru": "кот", "example": "A cat", "example_ru": "Кот"}
        for count in (1, 8):
            response = json.dumps({"cards": [card] * count})
            with patch("services.language.request_llm", return_value=response), self.assertRaises(ValueError):
                await generate_once("A2", topic="Животные")

    async def test_gigachat(self):
        import time
        from unittest.mock import MagicMock

        from services import language

        auth = MagicMock()
        auth.status = 200
        auth.json = unittest.mock.AsyncMock(
            return_value={"access_token": "temporary", "expires_at": (time.time() + 1800) * 1000}
        )
        reply = MagicMock()
        reply.status = 200
        content = '{"cards":[{"en":"equipment","ru":"оборудование","example":"New equipment.","example_ru":"Новое оборудование."}]}'
        reply.json = unittest.mock.AsyncMock(return_value={"choices": [{"message": {"content": content}}]})
        with (
            patch.dict(os.environ, GIGACHAT_CREDENTIALS="test"),
            patch.object(language, "_access", None),
            patch.object(language, "giga_ssl"),
            patch("services.language.aiohttp.ClientSession") as client,
        ):
            post = client.return_value.__aenter__.return_value.post = MagicMock()

            def context(response):
                cm = MagicMock()
                cm.__aenter__.return_value = response
                return cm

            post.side_effect = [context(auth), context(reply), context(reply)]
            for _ in range(2):
                cards = await generate("A2", items=[{"en": "equipment"}])
                self.assertEqual(cards[0].ru, "оборудование")
            self.assertEqual(post.call_count, 3)
            self.assertEqual(post.call_args_list[0].kwargs["headers"]["Authorization"], "Basic test")
            self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer temporary")
            self.assertEqual(post.call_args.args[0], language.GIGA_URL + "/chat/completions")
