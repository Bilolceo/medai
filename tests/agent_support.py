"""What the agent's tests share: a model that answers from a script, the
clock and the appointment book, and the 2026-12-09 med.uz.ai conversation."""

import json
from datetime import datetime
from typing import Any

from app.rag.llm import ChatMessage, LLMProvider
from app.services import agent
from app.services.appointment import CLINIC_TIMEZONE

NOW = datetime(2026, 11, 21, 14, 0, tzinfo=CLINIC_TIMEZONE)


SLOTS = [datetime(2026, 11, 23, h, 0, tzinfo=CLINIC_TIMEZONE) for h in (9, 10, 11)]


IMAGES = [
    {"topic": "day", "url": "https://x/day.jpg", "title": "Kunduzgi konsultatsiya: narx va tartib"},
    {"topic": "op:falloprotez", "url": "https://x/fp.jpg", "title": "Falloprotez: narx va paket"},
    {"topic": "op:falloprotez-uch", "url": "https://x/fp3.jpg", "title": "3 komponentli implant"},
    {
        "topic": "op:gidrotsele",
        "url": "https://x/gt.jpg",
        "title": "Gidrotsele (vodyanka) operatsiyasi: narx va paket",
    },
    {
        "topic": "op:denervatsiya",
        "url": "https://x/dn.jpg",
        "title": "Selektiv denervatsiya: narx va paket",
    },
]


class Scripted(LLMProvider):
    """Answers in turn; records what it was asked."""

    def __init__(self, *answers: dict[str, Any] | str) -> None:
        self.answers = list(answers)
        self.systems: list[str] = []
        self.seen: list[list[ChatMessage]] = []

    async def generate(self, system_prompt: str, messages: list[ChatMessage]) -> str:
        self.systems.append(system_prompt)
        self.seen.append(messages)
        answer = self.answers.pop(0)
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)


async def answer_to(
    provider: LLMProvider,
    message: str,
    history: list[Any] | None = None,
    script: str = "uz-latn",
    first: bool = False,
) -> Any:
    # A test about a later reply starts after the introduction; first=True
    # is a conversation's first reply.
    if history is None and not first:
        history = [
            {"role": "user", "content": "salom"},
            {"role": "assistant", "content": "Va alaykum assalom. Men administratorman."},
        ]
    return await agent.decide(
        provider,
        profile="sultonbek",
        user_message=message,
        history=history,
        now_local=NOW,
        slots=SLOTS,
        images=IMAGES,
        script=script,
    )


# 2026-12-09, med.uz.ai: a boy of ten, then his cousin brought in.
REX = [
    {"role": "user", "content": "Паски кисмим огрияпти\nМоякларда\nОгрик бор"},
    {"role": "assistant", "content": "Тушунарли. Ёшингиз нечада?"},
    {"role": "user", "content": "7"},
    {"role": "assistant", "content": "Доктор болаларни фақат 10 ёшдан бошлаб қабул қилади."},
    {"role": "user", "content": "10 ешдаман"},
    {"role": "assistant", "content": "Тушунарли. Бу ҳолат қачондан бери бор?"},
    {"role": "user", "content": "2 йил"},
    {
        "role": "assistant",
        "content": "Тушунарли. Олдин бошқа докторларга кўрсатганмисиз ёки бирор дори ичганмисиз?",
    },
    {"role": "user", "content": "Йок хечнарса килмадим\nОхирги пайт огрик кучайган"},
    {"role": "assistant", "content": "Исмингиз нима, сизга қандай мурожаат қилсам бўлади?"},
    {"role": "user", "content": "Рекс"},
    {"role": "assistant", "content": "Рекс, қаердансиз?"},
    {"role": "user", "content": "Сырдаре"},
]


# The clinic's card, as the rules give it.
CARD = "9860 1501 1048 3446"

KNOWN = {"name": "Рекс", "place": "Сирдарё", "visit": "clinic"}
