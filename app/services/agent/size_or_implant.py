"""A patient who asks about the size or an implant has no "holat" to time:
"Bu holat qachondan beri bor?" is not asked (the owner, 2026-12-18 -- 22
such conversations since 2026-11-15 got it). The doctor's third anamnesis
question is put the way that fits instead: about the size, whether the
erection is fine or only the size is the question (it tells the doctor an
enlargement from an implant); about an implant, whether the erection was
treated before."""

import re
from collections.abc import Sequence

from app.rag.llm import ChatMessage
from app.services import complaints

# Their own size told or asked: "15 sm", "размери кичкина", "uzunligi qancha".
_SIZE = re.compile(
    r"(?i)\b\d{1,2}(?:[.,]\d)?\s*(?:sm|см|cm)\b|razmer|размер|o.lcham|ўлчам|улчам"
    r"|uzunlig|uzinlig|узунлиг|узинлиг|длин"
)

# Somebody's child, or an age under 18: the children's rules ask it their own way.
_CHILD = re.compile(
    r"(?i)\b(?:o.g.l|ўғл|угл|огл)\w*|\bbola\w*|\bбола\w*|\bсын\w*|\bребен\w*|\bребён\w*"
    r"|\bmaktab|\bмактаб|\bшкол"
)
_AGE = re.compile(r"(?i)\b(\d{1,2})\s*(?:yosh|ёш|йош|лет|год)|(?:yosh|ёш|йош)\w*\s+(\d{1,2})\b")

# Complaints that are the same topic: the erection belongs to the implant and
# to the size question. Any other complaint has its own "qachondan beri".
_SAME_TOPIC = {"implant", "enlargement", "erectile"}

# The erection told as fine or not, unasked: the size question's third step done.
_ERECTION_TOLD = re.compile(
    r"(?i)yaxshi\s+tur|яхши\s+тур|hammasi\s+(?:yaxshi|joyida)|[ҳх]аммаси\s+(?:яхши|жойида)"
    r"|muammo\s+yo.?q|муаммо\s+й[ўуо][қк]"
)

SINCE = re.compile(
    r"(?i)qachondan beri|qancha vaqtdan beri|қачондан бери|қанча вақтдан бери|как давно"
)

# The third question, in the patient's alphabet.
QUESTION = {
    "size": {
        "uz-latn": (
            "Erektsiya bilan muammo yo'qmi yoki faqat o'lcham bo'yicha murojaat qilyapsizmi?"
        ),
        "uz-cyrl": "Эрекция билан муаммо йўқми ёки фақат ўлчам бўйича мурожаат қиляпсизми?",
        "ru": "Есть ли проблемы с эрекцией или вопрос только о размере?",
    },
    "implant": {
        "uz-latn": "Oldin erektsiya bo'yicha davolanganmisiz yoki dori ichganmisiz?",
        "uz-cyrl": "Олдин эрекция бўйича даволанганмисиз ёки дори ичганмисиз?",
        "ru": "Вы раньше лечили эрекцию или принимали лекарства?",
    },
}

ASKED = {
    "size": "whether they have an erection problem or ask only about the size (step 3c for a"
    ' size question -- never "qachondan beri")',
    "implant": "whether the erection was treated before or they took medicines (step 3c for an"
    ' implant question -- never "qachondan beri")',
}


def _said(history: Sequence[ChatMessage] | None, user_message: str) -> list[str]:
    said = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    return [*said, user_message]


def topic(history: Sequence[ChatMessage] | None, user_message: str) -> str | None:
    """ "size" or "implant" when that is all the patient writes about (both:
    the size), else None -- another complaint, a child, or neither."""
    said = _said(history, user_message)
    cats = {c.key for c in complaints.CATEGORIES for s in said if c.pattern.search(s)}
    size = "enlargement" in cats or any(_SIZE.search(s) for s in said)
    if not (size or "implant" in cats) or cats - _SAME_TOPIC:
        return None
    if any(_CHILD.search(s) for s in said):
        return None
    ages = [int(a) for s in said for m in _AGE.finditer(s) for a in m.groups() if a]
    if any(a < 18 for a in ages):
        return None
    return "size" if size else "implant"


def erection_told(history: Sequence[ChatMessage] | None, user_message: str) -> bool:
    """The size question's third step told unasked: "hammasi yaxshi turadi",
    "erektsiya sust"."""
    erectile = next(c for c in complaints.CATEGORIES if c.key == "erectile")
    return any(
        erectile.pattern.search(s) or _ERECTION_TOLD.search(s) for s in _said(history, user_message)
    )


def asks_since(messages: Sequence[str]) -> bool:
    return any(SINCE.search(m) for m in messages)


def note(history: Sequence[ChatMessage] | None, user_message: str, second: bool) -> str:
    """The turn's note to the model."""
    found = None if second else topic(history, user_message)
    if found is None:
        return ""
    about = "the size" if found == "size" else "an implant (falloprotez)"
    return (
        f'\n## THE PATIENT ASKS ABOUT {about.upper()}\nNever ask "Bu holat qachondan beri'
        ' bor?" (or how long in any words). The anamnesis here: the age, then '
        f'"{QUESTION[found]["uz-latn"]}" (in the patient\'s alphabet), then the name and the place.'
        " No possible causes.\n"
    )
