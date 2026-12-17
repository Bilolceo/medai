"""After an operation's price: the price, its picture, and one closing line --
nothing else. The doctor's side, 2026-12-15 and 12-16, on the line "Operatsiya
kerakligi va usulini doktor ko'rikda aniqlaydi -- avval konsultatsiya" and the
"Konsultatsiyaga yozib qo'yaymi?" under a price: "bu keremas ... praysni tashlab
qo'ygandan keyin, savollaringiz bo'lsa yozib qoldirishingiz mumkin deb yozsa
bo'ldi"."""

import re
from collections.abc import Sequence

from app.services import price_guard
from app.services.agent.model import Answer
from app.services.agent.patterns import A_TIME, CARD_NUMBER
from app.services.agent.payment import card_prices

CLOSING = {
    "uz-latn": "Savollaringiz bo'lsa, yozib qoldirishingiz mumkin.",
    "uz-cyrl": "Саволларингиз бўлса, ёзиб қолдиришингиз мумкин.",
    "ru": "Если есть вопросы, можете написать их здесь.",
}

_SAID_CLOSING = re.compile(
    r"(?i)savol\w* bo.lsa[^.!?]{0,40}yoz|савол\w* бўлса[^.!?]{0,40}ёз"
    r"|если (?:есть|будут|остались) вопрос"
)

# Whether the operation is needed, which one fits, the consultation first --
# never an answer to the patient's own question ("necha sm bo'ladi" keeps
# "buni doktor ko'rikda aytadi").
_CONSULTATION_FIRST = re.compile(
    r"(?i)kerak(?:ligi|-kerakmas)|mosligi|to.g.ri kelishi"
    r"|qaysi (?:biri|usul|turi?)\b|avval\w*[^.!?]{0,30}konsultatsiya"
    r"|кераклиги|керак-керакмас|мослиги|тўғри келиши"
    r"|қайси (?:бири|усул|тури?)\b|аввал[^.!?]{0,30}консультация"
    r"|нужна ли операция|операция нужна|какой (?:способ|метод|вариант)"
    r"|сначала[^.!?]{0,30}консультац"
    r"|(?:qabul|konsultatsiya|kon.?sultatsiya)\w* (?:yoz|uchun ism)|(?:қабул|консультация)\w* ёз"
    r"|ismingizni yoz|исмингизни ёз"
)

_ONLY_ACKNOWLEDGES = re.compile(r"(?i)\W*(?:tushunarli|тушунарли|понятно|yaxshi|яхши)?\W*")


def _price_only(message: str) -> str:
    lines = []
    for line in message.split("\n"):
        kept = [
            x
            for x in re.split(r"(?<=[.!?])\s+", line)
            if price_guard.amounts(x)
            or not (
                x.rstrip().endswith("?") or _CONSULTATION_FIRST.search(x) or _SAID_CLOSING.search(x)
            )
        ]
        lines.append(" ".join(kept))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def close_after_price(
    answer: Answer,
    profile: str,
    own: Sequence[str],
    script: str | None,
    price_asked: bool,
) -> None:
    """Read once the cards of the reply are settled. Not while a visit is
    being agreed (a time, the payment card, a lead)."""
    text = " ".join(answer.messages)
    priced = card_prices(profile)
    if not any(
        priced.get(int(value), "").startswith("op:") for _, value in price_guard.amounts(text)
    ):
        return
    if not (price_asked or any(c.startswith("op:") for c in answer.cards)):
        return
    if answer.lead is not None or CARD_NUMBER.search(text) or A_TIME.search(text):
        return
    kept = [m for m in map(_price_only, answer.messages) if not _ONLY_ACKNOWLEDGES.fullmatch(m)]
    if not kept:
        return
    answer.messages = kept
    if own and _SAID_CLOSING.search(own[-1]):
        return  # said under the price before this one: not twice running
    answer.closing = CLOSING.get(script or "uz-latn", CLOSING["uz-latn"])


# "Ikki tomonlama operatsiya nechchi pul bo'ladi" got the one price again (live,
# 2026-12-17): the doctor gave none for both sides, and the patient is told so.
_BOTH_SIDES = re.compile(
    r"(?i)\b(?:ikki|ikkala|2)\s*(?:ta\s+)?(?:tomon|taraf)|\b(?:икки|иккала|2)\s*(?:та\s+)?(?:томон|тараф)"
    r"|двусторон|двухсторон|с (?:двух|обеих) сторон"
)
_BOTH_SIDES_WORD = re.compile(
    r"(?i)\b(?:ikki|ikkala|2)\s*(?:ta\s+)?(?:tomon|taraf)\w*\s*"
    r"|\b(?:икки|иккала|2)\s*(?:та\s+)?(?:томон|тараф)\w*\s*"
    r"|\b(?:двусторон|двухсторон)\w*\s*|\s*с (?:двух|обеих) сторон"
)
_BOTH_SIDES_PRICE = {
    "uz-latn": "Ikki tomonlama bo'lsa, narxini doktor ko'rikda aniq aytadi.",
    "uz-cyrl": "Икки томонлама бўлса, нархини доктор кўрикда аниқ айтади.",
    "ru": "Если с двух сторон, цену врач точно скажет на осмотре.",
}


def _without_both_sides(sentence: str) -> str:
    left = _BOTH_SIDES_WORD.sub("", sentence)
    return left[:1].upper() + left[1:]


def both_sides_price(
    answer: Answer, user_message: str, script: str | None, price_asked: bool
) -> None:
    if not price_asked or not _BOTH_SIDES.search(user_message):
        return
    # "2 томонлама 4 500 000 сўм": the one price given as the price of both.
    answer.messages = [
        (
            " ".join(
                _without_both_sides(x) if price_guard.amounts(x) else x
                for x in re.split(r"(?<=[.!?])\s+", m)
            )
            if price_guard.amounts(m)
            else m
        )
        for m in answer.messages
    ]
    if any(_BOTH_SIDES.search(m) for m in answer.messages):
        return
    line = _BOTH_SIDES_PRICE.get(script or "uz-latn", _BOTH_SIDES_PRICE["uz-latn"])
    at = next((i for i, m in enumerate(answer.messages) if price_guard.amounts(m)), None)
    if at is None:
        answer.messages.insert(0, line)
    else:
        answer.messages[at] = f"{answer.messages[at]} {line}"
