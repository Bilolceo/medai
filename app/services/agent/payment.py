"""The card and the prices: a sum no service names is never sent, the card
number goes only with a booking, never to a complaint or with an
operation's price."""

import re
from collections.abc import Sequence
from functools import lru_cache

from app.rag.llm import ChatMessage
from app.services import phone_check, price_guard
from app.services.agent.model import Answer, load_profile
from app.services.agent.patterns import (
    A_TIME,
    CARD_NUMBER,
    INVITE,
    PROMISES_BOOKING,
    times_in,
)
from app.services.agent.safety import COMPLAINT_ABOUT_US

# "o'ttiz million so'm", "тўрт миллион беш юз минг": a sum in words, which the
# digit check cannot read -- written out by the model to get past it.
_SUM_IN_WORDS = re.compile(
    r"\b(?:bir|ikki|uch|to['‘ʻ’`]?rt|besh|olti|yetti|sakkiz|to['‘ʻ’`]?qqiz|o['‘ʻ’`]?n|yigirma|o['‘ʻ’`]?ttiz|"
    r"qirq|ellik|oltmish|yetmish|sakson|to['‘ʻ’`]?qson|yuz|бир|икки|уч|тўрт|беш|олти|етти|саккиз|тўққиз|ўн|"
    r"йигирма|ўттиз|қирқ|эллик|олтмиш|етмиш|саксон|тўқсон|юз|один|два|три|четыре|пять|шесть|семь|восемь|"
    r"девять|десять|двадцать|тридцать)\w*\s+(?:million|миллион|mln|млн|ming|минг|тысяч)",
    re.IGNORECASE,
)

CORRECT_PRICE = (
    "Your last answer wrote a sum no service gives: {sums}. Write the answer again, same JSON, "
    "using only the prices in SERVICES, in digits (or no sum at all). Keep the cards and the lead."
)

_ASKS_RECEIPT = re.compile(r"(?i)\bchek(?!l)|\bчек(?!л)")

CARD_LINE = {
    "uz-latn": "To'lov uchun karta: {card}",
    "uz-cyrl": "Тўлов учун карта: {card}",
    "ru": "Карта для оплаты: {card}",
}

# A booking with the time and the price but no word of how to pay (2026-12-09,
# T7: "20:00 ga yozib qo'yishim mumkin" + the price, and nothing after).
_CARD_AND_RECEIPT = {
    "uz-latn": "To'lov uchun karta: {card}. To'lab, chek rasmini va telefon raqamingizni"
    " yuborsangiz, sizni yozib qo'yaman.",
    "uz-cyrl": "Тўлов учун карта: {card}. Тўлаб, чек расмини ва телефон рақамингизни"
    " юборсангиз, сизни ёзиб қўяман.",
    "ru": "Карта для оплаты: {card}. После оплаты пришлите фото чека и ваш номер телефона —"
    " я вас запишу.",
}


@lru_cache
def payment_card(profile: str) -> str | None:
    """The clinic's card as the rules give it: "9860 ... (Name)"."""
    found = re.search(r"karta: (\d{4} \d{4} \d{4} \d{4}(?: \([^)]+\))?)", load_profile(profile)[0])
    return found.group(1) if found else None


# "To'lov qildingizmi?" / "chekni yuborasizmi?" -- after the card was given,
# asked again with every new question (2026-12-08, the doctor: patients leave).
_ASKS_PAYMENT = re.compile(
    r"(?i)to.lov qildingizmi|тўлов қилдингизми|to.lov qilgach|тўлов қилгач|оплатили"
    r"|\bchek\w*[^.!?]{0,50}yubor|\bчек\w*[^.!?]{0,50}юбор|\bчек[^.!?]{0,30}отправ"
)

_DONE = re.compile(
    r"(?i)^\W*(?:rahmat|raxmat|раҳмат|рахмат|спасибо|tushunarli|тушунарли|понятно|bo.ldi|бўлди|булди"
    r"|xo.p|хо.?п|ok|ок|okay|mayli|майли|yaxshi|яхши|ладно|хорошо)\W*$"
)

_ABOUT_PAYMENT = re.compile(r"(?i)to.la|тўла|тула|chek|чек|karta|карта|оплат|перев|pul o.tkaz")


def drop_payment_nag(answer: "Answer", own: Sequence[str], user_message: str) -> None:
    """After the card: whatever else the patient writes is answered without
    the payment asked again each time. The reminder is for when they are done
    ("rahmat", "xo'p", an emoji)."""
    if not any(CARD_NUMBER.search(t) for t in own) or _ABOUT_PAYMENT.search(user_message):
        return
    earlier = {t.group(0) for turn in own for t in A_TIME.finditer(turn)}
    new_time = {t.group(0) for m in answer.messages for t in A_TIME.finditer(m)} - earlier
    if answer.lead is not None or new_time or phone_check.read(user_message):
        return  # their number: a new time or the booking itself: its card and receipt stay
    if _DONE.match(user_message) or not re.search(r"\w", user_message):
        return
    kept = []
    for message in answer.messages:
        if CARD_NUMBER.search(message) and not _ASKS_PAYMENT.search(message):
            continue  # the card line alone, with the payment ask gone
        sentences = re.split(r"(?<=[.!?])\s+", message)
        rest = " ".join(x for x in sentences if not _ASKS_PAYMENT.search(x)).strip()
        if rest and not CARD_NUMBER.search(rest):
            kept.append(rest)
    if kept:
        answer.messages = kept


def no_card_number_with_operation(answer: "Answer", user_message: str) -> None:
    """The payment card goes with a consultation booking only: no operation
    is prepaid or booked here (2026-12-09: "Микротезе нечпул" got the price
    and "Карта: 9860 …"). Kept when the patient asks how to pay, or the reply
    books a time."""
    if not any(c.startswith("op:") for c in answer.cards):
        return
    text = " ".join(answer.messages)
    if _ABOUT_PAYMENT.search(user_message) or answer.lead is not None or A_TIME.search(text):
        return
    _strip_card_numbers(answer)


def card_only_with_a_booking(answer: "Answer", user_message: str) -> None:
    """The card number goes with a booking -- a time, a lead, the receipt asked
    for -- or to a patient who asks how to pay. 2026-12-09: "konsultatsiya
    narxi qancha?" got the price and the card at once, before any complaint."""
    text = " ".join(answer.messages)
    if not CARD_NUMBER.search(text):
        return
    if (
        _ABOUT_PAYMENT.search(user_message)
        or answer.lead is not None
        or A_TIME.search(text)
        or _ASKS_RECEIPT.search(text)
    ):
        return
    _strip_card_numbers(answer)


_COMING = {
    "uz-latn": "Klinikaga kela olasizmi?",
    "uz-cyrl": "Клиникага кела оласизми?",
    "ru": "Сможете прийти в клинику?",
}


def no_card_number_before_a_time(
    answer: Answer, own: Sequence[str], user_message: str, script: str | None
) -> None:
    """ "Narxi qancha?" to the clinic invitation got the card number and "chek
    yuborsangiz, yozib qo'yaman" with no time agreed (model check, 2026-12-24):
    the price, and the invitation asked again."""
    text = " ".join(answer.messages)
    if not CARD_NUMBER.search(text) or answer.lead is not None:
        return
    if _ABOUT_PAYMENT.search(user_message) or not price_guard.asks_price(user_message, []):
        return
    if any(A_TIME.search(t) for t in [text, user_message, *own]):
        return
    kept = []
    for message in answer.messages:
        rest = " ".join(
            x
            for x in re.split(r"(?<=[.!?])\s+", message)
            if not (CARD_NUMBER.search(x) or _ASKS_RECEIPT.search(x))
        ).strip()
        if rest:
            kept.append(rest)
    if not kept:
        return
    if not any("?" in m for m in kept) and own and INVITE.search(own[-1]):
        kept.append(_COMING.get(script or "uz-latn", _COMING["uz-latn"]))
    answer.messages = kept


def _strip_card_numbers(answer: "Answer") -> None:
    """The sentences and lines with a card number taken out; messages
    without one are kept as they are."""
    kept = []
    for message in answer.messages:
        if not CARD_NUMBER.search(message):
            kept.append(message)
            continue
        lines = [
            " ".join(x for x in re.split(r"(?<=[.!?])\s+", line) if not CARD_NUMBER.search(x))
            for line in message.split("\n")
        ]
        rest = "\n".join(x for x in lines if x.strip()).strip()
        if rest:
            kept.append(rest)
    answer.messages = kept or answer.messages


# "To'ladim" -- the patient says they have paid: the receipt and the booked
# time are asked for, not the card again. 2026-12-09: "фирибгарсизлар, пул
# тўладим ... пулимни қайтаринглар!" was answered with the card number.
_SAYS_PAID = re.compile(
    r"(?i)to.la(?:dim|b qo.ydim|gan(?:man|im))|pul\w* (?:tashladim|o.tkazdim)"
    r"|тўла(?:дим|б қўйдим|ганман|ганим)|тула(?:дим|ганман)|пул\w* (?:ташладим|ўтказдим)"
    r"|оплатил|перевел|перевёл"
)

_ASKS_FOR_CARD = re.compile(r"(?i)karta|карта|qayerga|қаерга|куда|rekvizit|реквизит")


def _no_card_for(user_message: str) -> bool:
    """A complaint about us, or "I have paid": no card number in the reply."""
    return bool(
        COMPLAINT_ABOUT_US.search(user_message)
        or (_SAYS_PAID.search(user_message) and not _ASKS_FOR_CARD.search(user_message))
    )


_PAY_FIRST = re.compile(
    r"(?i)\b(?:to['‘ʻ’`]?lab|тўлаб|после оплаты|оплатите и),?\s+"
    r"(?=(?:chek|чек|пришлите|отправьте))(\w)"
)


def no_card_number_to_a_complaint(answer: "Answer", user_message: str) -> None:
    """Nor told to pay: "To'lab, chek rasmini yuboring" is the receipt only."""
    if _no_card_for(user_message):
        _strip_card_numbers(answer)
        answer.messages = [
            _PAY_FIRST.sub(lambda found: found.group(1).upper(), m) for m in answer.messages
        ]


# A photo with "chek" beside it is the receipt itself: "Chek rasmini oldim" got
# the card number put in front of it (model check, 2026-12-17).
_SENT_RECEIPT = re.compile(r"(?is)📷.*\b(?:chek|чек)\b|\b(?:chek|чек)\b.*📷")


def with_card(
    answer: "Answer",
    profile: str,
    own: Sequence[str],
    script: str | None,
    user_message: str = "",
) -> None:
    """A receipt asked for with no card to pay to: the card line is put in.
    2026-11-22: the second booking said "to'lab, chek yuboring" without the
    card, and the receipt that came was taken for a result. Not when the
    receipt is asked for to check a payment made or complained about."""
    card = payment_card(profile)
    if card is None or _no_card_for(user_message) or _SENT_RECEIPT.search(user_message):
        return
    text = " ".join(answer.messages)
    if CARD_NUMBER.search(text) or any(CARD_NUMBER.search(m) for m in own[-3:]):
        return
    timed = bool(A_TIME.search(text))
    priced_reply = bool(price_guard.amounts(text))
    if not _ASKS_RECEIPT.search(text):
        # One time, the price with its 50%, nothing asked: a booking whose card was
        # forgotten, "yozib qo'yaman" said or not (local model check, 2026-12-17).
        one_time = len(times_in(" ".join(t.group(0) for t in A_TIME.finditer(text)))) == 1
        agreed = one_time and "?" not in text and re.search(r"50 ?%", text)
        if timed and priced_reply and (PROMISES_BOOKING.search(text) or agreed):
            wording = _CARD_AND_RECEIPT.get(script or "uz-latn", _CARD_AND_RECEIPT["uz-latn"])
            answer.messages.append(wording.format(card=card))
        return
    # A receipt asked for to check something, with no booking in the reply
    # and no word of paying from the patient, is not a payment (2026-12-09:
    # "это развод?" got "пришлите чек" and the card).
    if not (timed or priced_reply or _ABOUT_PAYMENT.search(user_message)):
        return
    line = CARD_LINE.get(script or "uz-latn", CARD_LINE["uz-latn"]).format(card=card)
    # After the price, before the receipt is asked for when that is its own
    # message; after the message that asks for it otherwise.
    at = next(i for i, m in enumerate(answer.messages) if _ASKS_RECEIPT.search(m))
    priced = bool(price_guard.amounts(answer.messages[at]))
    answer.messages.insert(at + 1 if priced else at, line)


_PAYMENT_CAME = re.compile(
    r"(?i)📷|📎|📄|\bchek(?!l)|\bчек(?!л)|квитанц"
    r"|to.?la(?:dim|b qo.?ydim|gan(?:man|im))|(?:tashla|o.?tkaz)(?:dim|ib qo.?ydim)"
    r"|т[ўу]ла(?:дим|б қ[ўу]йдим|ган(?:ман|им))|(?:ташла|[ўу]тказ)дим|оплатил|перев[её]л"
)
_SAYS_IT_IS_PAID = re.compile(r"(?i)\s*[,(]?\s*(?:50 ?% )?to.?lan(?:di|gan)\)?")
_SEND_RECEIPT = {
    "uz-latn": "Raqamingizni oldim. Vaqtni band qilish uchun chek rasmini ham yuboring.",
    "uz-cyrl": "Рақамингизни олдим. Вақтни банд қилиш учун чек расмини ҳам юборинг.",
    "ru": "Номер записал. Чтобы закрепить время, пришлите ещё фото чека.",
}


def no_booking_before_the_receipt(
    answer: Answer,
    history: Sequence[ChatMessage],
    user_message: str,
    script: str | None,
) -> None:
    """The time goes in the appointment book only once a receipt, or word of the
    payment, came after the card. With the number known early the model booked
    "10:00 da boraman" as paid, before the card was even given (local model
    check, 2026-12-17)."""
    number = phone_check.read(user_message)
    if (answer.lead is None or "at" not in answer.lead) and number is None:
        return
    turns = [*history, ChatMessage(role="user", content=user_message)]
    card = next(
        (
            i
            for i in range(len(turns) - 1, -1, -1)
            if turns[i].get("role") == "assistant" and CARD_NUMBER.search(str(turns[i]["content"]))
        ),
        None,
    )
    since = turns[card:] if card is not None else turns[-8:]
    if any(_PAYMENT_CAME.search(str(t["content"])) for t in since if t.get("role") == "user"):
        return
    if answer.lead is None or "at" not in answer.lead:
        # The number alone, right after the card: "Rahmat." and the conversation
        # stood still (model check, 2026-12-17).
        bare = len(re.findall(r"[^\W\d]{3,}", user_message)) <= 2
        if (
            not bare
            or card is None
            or len(turns) - card > 3
            or _ASKS_RECEIPT.search(" ".join(answer.messages))
        ):
            return
        if not any("?" in m for m in answer.messages):
            answer.messages = [_SEND_RECEIPT.get(script or "uz-latn", _SEND_RECEIPT["uz-latn"])]
        return
    if card is None:
        answer.lead = None  # the card comes first: nothing for the administrator yet
        return
    answer.lead.pop("at")
    note = _SAYS_IT_IS_PAID.sub("", answer.lead.get("note", ""))
    answer.lead["note"] = f"CHEK HALI YO'Q. {note}".strip()
    if not any(_ASKS_RECEIPT.search(m) and "?" not in m for m in answer.messages) or any(
        _AS_IF_PAID.search(m) for m in answer.messages
    ):
        answer.messages = [_SEND_RECEIPT.get(script or "uz-latn", _SEND_RECEIPT["uz-latn"])]


# "Chek tekshirilgach siz ertaga 09:00 ga yozilasiz": said of a receipt that came.
_AS_IF_PAID = re.compile(r"(?i)chek\w* tekshiril|чек\w* текширил|провер\w* чек|чек\w* провер")


@lru_cache
def card_prices(profile: str) -> dict[int, str]:
    """Each card's own price as a number -> the card: the first sum of each
    "- **<card> — …" entry in the services text."""
    _, services = load_profile(profile)
    found: dict[int, str] = {}
    for entry in re.split(r"\n(?=- \*\*)", services):
        head = re.match(r"- \*\*(day|evening|sport|op:[a-z-]+)\b", entry)
        first = re.search(r"(\d{1,3}(?: \d{3})+) so'm|\$(\d{1,3}(?: \d{3})+)", entry)
        if head and first:
            found.setdefault(
                int((first.group(1) or first.group(2)).replace(" ", "")), head.group(1)
            )
    return found


def price_problems(answer: Answer, allowed_sums: Sequence[str]) -> list[str]:
    text = " ".join(answer.messages)
    return [
        *price_guard.check(text, allowed_sums),
        *(f"{m.group(0)} (in words -- write the digits)" for m in _SUM_IN_WORDS.finditer(text)),
    ]
