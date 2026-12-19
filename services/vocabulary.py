import re

from models.card import Card
from services.language import generate


def read_items(text):
    parts = text.replace(";", "\n").splitlines()
    items = []
    for line in parts:
        part = line.strip()
        if not part:
            continue
        if "=" in part:
            en, ru = part.split("=", 1)
            items.append(Card(en=en, ru=ru))
        elif len(part) > 100 or not re.search("[а-яА-ЯёЁa-zA-Z]", part):
            raise ValueError
        elif re.search("[а-яА-ЯёЁ]", part):
            items.append({"ru": part})
        else:
            items.append({"en": part})
    if not 1 <= len(items) <= 10:
        raise ValueError
    return items


async def resolve(level, items):
    missing = [item for item in items if isinstance(item, dict)]
    if not missing:
        return items
    translations = iter(await generate(level, items=missing))
    return [item if isinstance(item, Card) else next(translations) for item in items]
