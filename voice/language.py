"""Language labels shared by transcription, conversation and speech output."""

from enum import StrEnum


class ConversationLanguage(StrEnum):
    ENGLISH = "en"
    HINDI = "hi"

    @classmethod
    def from_code(cls, code: str | None) -> "ConversationLanguage":
        normalized = (code or "").casefold().replace("_", "-")
        if normalized == "hi" or normalized.startswith("hi-"):
            return cls.HINDI
        return cls.ENGLISH

    @classmethod
    def from_text(cls, text: str) -> "ConversationLanguage":
        if any("\u0900" <= character <= "\u097f" for character in text):
            return cls.HINDI
        return cls.ENGLISH
