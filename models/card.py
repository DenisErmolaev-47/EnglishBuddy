import re
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, field_validator

LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")


def key(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().replace("’", "'").split())


class Card(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    en: str = Field(min_length=1, max_length=100)
    ru: str = Field(min_length=1, max_length=150)
    example: str = Field(default="", max_length=350)
    example_ru: str = Field(default="", max_length=350)
    synonyms: list[str] = Field(default_factory=list, max_length=3)

    @field_validator("en")
    @classmethod
    def english(cls, value):
        if not re.search("[a-zA-Z]", value) or re.search("[а-яА-ЯёЁ]", value):
            raise ValueError("Нужно английское слово")
        return " ".join(value.split())

    @field_validator("ru")
    @classmethod
    def russian(cls, value):
        if not re.search("[а-яА-ЯёЁ]", value):
            raise ValueError("Нужен русский перевод")
        return value

    @field_validator("synonyms")
    @classmethod
    def short_notes(cls, values):
        if any(not s or len(s) > 250 for s in values):
            raise ValueError("Некорректное пояснение")
        return values

    def display(self):
        lines = [f"{self.en} — {self.ru}"]
        if self.example:
            lines.extend(["", self.example, self.example_ru])
        if self.synonyms:
            lines.extend(["", "Близкие по смыслу слова"])
            for note in self.synonyms:
                parts = re.split(r"[,;\n]\s*(?=(?:[•*]\s*)?[A-Za-z][A-Za-z’' -]*\s+[—–-]\s+)", note)
                lines.extend("• " + part.strip().lstrip("•* ") for part in parts if part.strip())
        return "\n".join(lines)
