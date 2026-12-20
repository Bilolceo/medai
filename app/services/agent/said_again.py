"""A line of the bot's last reply, said again when the patient only answered
it. Live, 2026-12-18 00:31: the patient wrote "36" (the age it asked for) and
got "15 см бўйича аниқ хулосани доктор кўрикда айтади." once more -- the
third time in a row he read that the doctor will tell at the examination,
and he wrote no more.

Only when the patient asked nothing: a question, even the same one, is the
model's to answer as it sees fit. Prices, the card and the receipt, times
and links are never cut -- the stages after this one say them on purpose.
A reply is cut only if a next step is left in it."""

import re
from collections.abc import Sequence

from app.services import price_guard, promo_images
from app.services.agent.model import Answer
from app.services.agent.patterns import A_TIME, CARD_NUMBER

_SENTENCE = re.compile(r"(?<=[.!?])[ \t]+")
_WORD = re.compile(r"\w+")

# Something asked: a question mark, a question word, the "-mi" of a question.
_ASKS = re.compile(
    r"\?"
    r"|(?i:\b(?:qancha|nech\w*|nima\w*|nega|qanday|qanaqa|qayer\w*|qachon|qaysi|kim)\b"
    r"|\b\w{2,}(?:mi|mikan)\b"
    r"|\b(?:қанча|неч\w*|нима\w*|нега|қандай|қанақа|қаер\w*|қачон|қайси|ким)\b"
    r"|\b\w{2,}(?:ми|микан)\b"
    r"|\b(?:сколько|что|почему|зачем|как|где|когда|какой|какая|кто|ли)\b)"
)

# Said again on purpose: the payment stage's lines, and the promise that
# somebody will write or call once the patient left a number.
_ON_PURPOSE = re.compile(
    r"(?i)\bchek|\bчек|to.lov|тўлов|тулов|оплат|karta|карт[аеу]"
    r"|administrator|администратор|qo.ng.iroq|қўнғироқ|bog.lan|боғлан|звон|свяж"
)
# A time or the hours ("09:00–16:00"): the choices offered, said again.
_CLOCK = re.compile(r"\b\d{1,2}[:.]\d\d\b")
# A telephone number in the patient's message: what they get back is a promise.
_NUMBER = re.compile(r"(?:\d[\s()-]*){7,}")

# A sentence that leans on the one before it ("Lekin ...", "Qolgan ...")
# keeps that one: cut, it would read wrong.
_LEANS = re.compile(
    r"(?i)\W*(?:lekin|ammo|biroq|qolgan|shuning|shu sababli|bunda|shunda"
    r"|лекин|аммо|бироқ|қолган|шунинг|шу сабабли|бунда|шунда"
    r"|но|однако|остальн|поэтому)\b"
)

_MIN_WORDS = 5
_SAME = 0.85


def _words(text: str) -> set[str]:
    """Word stems: "Operatsiya kunini ... belgilaydi" and "Operatsiya kuni
    ... belgilanadi" are the same line (live replay, 2026-12-18)."""
    return {w[:4] for w in _WORD.findall(text.lower())}


def _sentences(text: str) -> list[str]:
    text = promo_images.MARKER.sub("", text)
    return [
        s.strip()
        for line in re.split(r"\n+|\s*\|\|\|\s*", text)
        if "📎" not in line
        for s in _SENTENCE.split(line)
        if s.strip()
    ]


def _keep(sentence: str) -> bool:
    return bool(
        sentence.rstrip().endswith("?")
        or A_TIME.search(sentence)
        or CARD_NUMBER.search(sentence)
        or price_guard.amounts(sentence)
        or _ON_PURPOSE.search(sentence)
        or _CLOCK.search(sentence)
        or "http" in sentence
    )


def _repeats(sentence: str, earlier: Sequence[set[str]], crossed: bool = False) -> bool:
    words = _words(sentence)
    if len(words) < _MIN_WORDS and not (crossed and sentence.rstrip().endswith("?")):
        return False
    if _keep(sentence) and not (crossed and _only_asks(sentence)):
        return False
    return any(len(words & e) >= _SAME * len(words) for e in earlier)


def _only_asks(sentence: str) -> bool:
    """A plain question: no time, price, card, number or link to keep."""
    return sentence.rstrip().endswith("?") and not (
        A_TIME.search(sentence)
        or CARD_NUMBER.search(sentence)
        or price_guard.amounts(sentence)
        or _CLOCK.search(sentence)
        or "http" in sentence
    )


def _next_step(answer: Answer, messages: Sequence[str]) -> bool:
    text = " ".join(messages)
    return bool(
        "?" in text
        or A_TIME.search(text)
        or CARD_NUMBER.search(text)
        or answer.lead is not None
        or answer.handoff
    )


def not_said_again(
    answer: Answer,
    own: Sequence[str],
    user_message: str,
    asked_again: bool = False,
    crossed: bool = False,
) -> None:
    """`crossed`: the patient wrote before the last reply reached them, so
    its question still stands unread -- asked again, it is cut too
    (moment.CROSSED; live, 2026-12-19: "Исмингиз нима…?" twice in 18 s)."""
    if not own or asked_again:
        return
    if not crossed and (_ASKS.search(user_message) or _NUMBER.search(user_message)):
        return
    earlier = [_words(s) for s in _sentences(own[-1])]
    if not earlier:
        return
    kept: list[str] = []
    for message in answer.messages:
        lines = []
        for line in message.split("\n"):
            parts = _SENTENCE.split(line)
            lines.append(
                " ".join(
                    s
                    for i, s in enumerate(parts)
                    if not _repeats(s, earlier, crossed)
                    or (i + 1 < len(parts) and _LEANS.match(parts[i + 1]))
                )
            )
        left = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        if left:
            kept.append(left)
    if not kept or [" ".join(m.split()) for m in kept] == [
        " ".join(m.split()) for m in answer.messages
    ]:
        return
    if crossed or _next_step(answer, kept):
        answer.messages = kept
