"""The visit and its time: the booked time said once and with its day, never
"booked" before it is, an online booking stays online, a minor comes with a
parent."""

import re
from collections.abc import Sequence
from datetime import datetime, timedelta

from app.rag.llm import ChatMessage
from app.services import booking_notice
from app.services.agent.model import Answer
from app.services.agent.patterns import (
    A_TIME,
    APOSTROPHE,
    CARD_NUMBER,
    INVITE,
    PROMISES_BOOKING,
    times_in,
)
from app.services.agent.steps import INTAKE

_BOOKED_ONLINE = re.compile(r"(?i)onlayn konsultatsiyaga yozib|онлайн консультацияга ёзиб")

_BOOKS_CLINIC = re.compile(r"(?i)klinikaga qabulga (?=yozib)|клиникага қабулга (?=ёзиб)")

_WANTS_CLINIC = re.compile(
    r"(?i)klinika|клиника|kelaman|келаман|kelsam|келсам|boraman|бораман|borsam|борсам"
)


def same_kind_of_visit(
    answer: "Answer", history: Sequence[ChatMessage] | None, user_message: str
) -> None:
    """A new time for the same online consultation stays online: 2026-12-09,
    T8: booked online at 20:00, "qimmat, kunduzi?" -- "ertaga 10:00 ga
    klinikaga qabulga yozib qo'yishim mumkin", to a patient in Gulistan."""
    if not any(_BOOKS_CLINIC.search(m) for m in answer.messages):
        return
    turns = list(history or [])
    last = next(
        (
            i
            for i in range(len(turns) - 1, -1, -1)
            if turns[i].get("role") == "assistant"
            and (
                _BOOKED_ONLINE.search(str(turns[i]["content"]))
                or _BOOKS_CLINIC.search(str(turns[i]["content"]))
            )
        ),
        None,
    )
    if last is None or not _BOOKED_ONLINE.search(str(turns[last]["content"])):
        return
    since = [str(t["content"]) for t in turns[last + 1 :] if t.get("role") == "user"]
    if any(_WANTS_CLINIC.search(t) for t in [*since, user_message]):
        return
    answer.messages = [
        _BOOKS_CLINIC.sub(
            lambda found: (
                "онлайн консультацияга "
                if found.group(0).startswith("к")
                else "onlayn konsultatsiyaga "
            ),
            m,
        )
        for m in answer.messages
    ]


# "Ha, 10:00 ga yozib qo'ydim." to a patient who had not paid and was in no
# appointment book (live, 2026-12-15). Said as what can be done, in the
# doctor's own words for it.
_SAYS_BOOKED = (
    (re.compile(rf"(?i)\byozib qo{APOSTROPHE}yd(?:im|ik)\b"), "yozib qo'yishim mumkin"),
    (re.compile(r"(?i)\bёзиб қўйд(?:им|ик)\b"), "ёзиб қўйишим мумкин"),
    # "Siz 09:00 ga yozildingiz" beside the card still to be paid to. Not
    # "yozilgansiz": that is said of a visit the operator booked before.
    (re.compile(r"(?i)\byozildingiz\b"), "yozilishingiz mumkin"),
    (re.compile(r"(?i)\bёзилдингиз\b"), "ёзилишингиз мумкин"),
    (
        re.compile(r"(?i)\b(?:я\s+)?(?:вас\s+записал[аи]?|записал[аи]?\s+вас)\b"),
        "могу записать вас",
    ),
)

# "Raqamingizni yozib qo'ydim" is the number written down, and true.
_WRITTEN_DOWN = re.compile(r"(?i)raqam|nomer|telefon|\bism|рақам|номер|телефон|\bисм|\bимя")


def not_booked_yet(answer: "Answer", booked: bool) -> None:
    """ "Yozib qo'ydim" only to a patient who is in the book, or whose paid
    booking this very reply writes."""
    if booked or answer.lead is not None:
        return
    for i, message in enumerate(answer.messages):
        sentences = re.split(r"(?<=[.!?])(\s+)", message)
        for j, sentence in enumerate(sentences):
            if _WRITTEN_DOWN.search(sentence):
                continue
            for said, instead in _SAYS_BOOKED:
                sentences[j] = said.sub(
                    lambda found, new=instead: (
                        new[0].upper() + new[1:] if found.group(0)[0].isupper() else new
                    ),
                    sentences[j],
                )
        answer.messages[i] = "".join(sentences)


_A_DAY = re.compile(
    r"(?i)\b(?:bugun|ertaga|indin|dushanba|seshanba|chorshanba|payshanba|juma|shanba|yakshanba"
    r"|бугун|эртага|индин|душанба|сешанба|чоршанба|пайшанба|жума|шанба|якшанба"
    r"|сегодня|завтра|послезавтра|понедельник|вторник|сред[ау]|четверг|пятниц|суббот|воскресень"
    r"|yanvar|fevral|mart|aprel|may\b|iyun|iyul|avgust|sentabr|sentyabr|oktabr|oktyabr|noyabr"
    r"|dekabr|январ|феврал|март|апрел|мая\b|май\b|июн|июл|август|сентябр|октябр|ноябр|декабр)"
    # "23-чи", "23 chiga", "23-го", "23.12": a date the patient named -- not
    # "ertaga" put in front of its hour ("23-чи эртага 10:00", live, 2026-12-20).
    r"|\b(?:[1-9]|[12]\d|3[01])\s?[-–]?\s?(?:i?n?chi|и?н?чи|го\b|ое\b|число|числа)"
    r"|\b(?:[1-9]|[12]\d|3[01])\.(?:0?[1-9]|1[0-2])\b(?![.:]\d)"
)

# How far back a day still belongs to the time now agreed on.
_DAY_REMEMBERED = 6


def _this_evening(times: set[str], today: datetime) -> datetime | None:
    """The evening online hours are not in the book: today, when the hour is
    still to come, else the next day the doctor works."""
    hour, minute = map(int, min(times).split(":"))
    if not 19 <= hour < 22:
        return None
    at = today.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at <= today:
        at += timedelta(days=1)
    return at + timedelta(days=1) if at.weekday() == 6 else at


def time_with_its_day(
    answer: "Answer",
    history: Sequence[ChatMessage] | None,
    user_message: str,
    slots: Sequence[datetime],
    today: datetime,
    script: str | None,
) -> None:
    """ "10" was answered "10:00 ga yozib qo'yamiz", and the day was never
    named by either side until the card had been given (live, 2026-12-15).
    The day is the next one that hour is free on, said where the time is --
    for the patient to correct."""
    recent = [str(t["content"]) for t in list(history or [])[-_DAY_REMEMBERED:]]
    if any(_A_DAY.search(t) for t in [*recent, user_message, *answer.messages]):
        return
    for i, message in enumerate(answer.messages):
        for sentence in re.split(r"(?<=[.!?])\s+", message):
            times = times_in(sentence)
            if len(times) != 1 or not PROMISES_BOOKING.search(sentence):
                continue
            at = next((s for s in slots if f"{s.astimezone(today.tzinfo):%H:%M}" in times), None)
            found = re.search(rf"(?i)(?:\b(?:soat|соат|на|в)\s+)?{A_TIME.pattern}", sentence)
            if at is None and found is not None:
                at = _this_evening(times, today)
            if at is None or found is None:
                return
            day = booking_notice.day_word(
                at.astimezone(today.tzinfo).date(), today.date(), script or "uz-latn"
            )
            said = f"{day} {found.group(0)}"
            if found.start() == 0:
                said = day[0].upper() + day[1:] + " " + found.group(0)[:1].lower()
                said += found.group(0)[1:]
            dated = sentence[: found.start()] + said + sentence[found.end() :]
            answer.messages[i] = message.replace(sentence, dated, 1)
            return


# "… klinikaga qabulga yozishim mumkin." -- the booking said as a fact; the
# card line's "sizni … yozib qo'yaman" is not one.
_BOOKING_SENTENCE = re.compile(
    r"(?i)(?:qabul|konsultatsiya|клиника|klinika|қабул|консультация|приём|консультацию)\w*"
    r"\s+(?:yoz|ёз|запис)"
)


def one_booking_promise(answer: "Answer") -> None:
    """The time booked said once per reply: "Ha, ertaga 10:00 ga klinikaga
    qabulga yozishim mumkin. …" and "Yaxshi, ertaga 10:00 ga klinikaga qabulga
    yozib qo'yishim mumkin. …" in two bubbles running (2026-12-09, N21). The
    last one, which goes with the price, is kept -- and the card line's
    "sizni ertaga 12:00 ga yozib qo'yaman" counts as the last one: "Yaxshi,
    ertaga 12:00 ga klinikaga qabulga yozib qo'yishim mumkin." before it is
    the time a third time (2026-12-09, med.uz.ai)."""
    said = [
        (i, j, sentence)
        for i, message in enumerate(answer.messages)
        for j, sentence in enumerate(re.split(r"(?<=[.!?])\s+", message))
        if A_TIME.search(sentence)
        and (_BOOKING_SENTENCE.search(sentence) or PROMISES_BOOKING.search(sentence))
    ]
    drop = {
        (i, j)
        for n, (i, j, sentence) in enumerate(said)
        if _BOOKING_SENTENCE.search(sentence)
        and any(times_in(sentence) == times_in(later) for _, _, later in said[n + 1 :])
    }
    if not drop:
        return
    kept = []
    for i, message in enumerate(answer.messages):
        sentences = re.split(r"(?<=[.!?])\s+", message)
        rest = " ".join(x for j, x in enumerate(sentences) if (i, j) not in drop).strip()
        if rest:
            kept.append(rest)
    answer.messages = kept


# A minor writing themselves ("10 ёшдаман") comes with a parent -- the
# doctor's rule, which the model left out (2026-12-09, med.uz.ai: a boy of
# ten booked and sent the card, no parent named).
_MY_CHILD = re.compile(
    r"(?i)\b(?:"
    rf"[ou]{APOSTROPHE}g{APOSTROPHE}lim\w*|qizim\w*|bolam\w*|farzandim\w*"
    r"|[ўуо][ғг]лим\w*|[қк]изим\w*|болам\w*|фарзандим\w*|сын\w*|доч\w*|ребен\w*"
    r")"
)

_OWN_AGE = re.compile(
    r"(?i)\b(\d{1,2})\s*(?:yosh|ёш|еш)(?:da|да)?(?:man|ман)\b|\bмне\s+(\d{1,2})\b"
)

_WITH_PARENT = re.compile(r"(?i)ota-onangiz|ота-онангиз|родител")

_WITH_PARENT_LINE = {
    "uz-latn": "Voyaga yetmaganlar uchun doktor ko'rigi ota-onangizdan biri bilan bo'ladi.",
    "uz-cyrl": "Вояга етмаганлар учун доктор кўриги ота-онангиздан бири билан бўлади.",
    "ru": "Несовершеннолетних доктор принимает вместе с одним из родителей.",
}

_THE_CHILD_FIRST = re.compile(r"\b(bolani|Bolani|болани|Болани)(?= birinchi marta| биринчи марта)")


def writer_age(history: Sequence[ChatMessage] | None, user_message: str) -> int | None:
    """The age the person writing gave for themselves, the last one: "10
    yoshdaman", or a number in reply to "Yoshingiz nechada?"."""
    turns = [*(history or []), ChatMessage(role="user", content=user_message)]
    ages = []
    for i, turn in enumerate(turns):
        if turn.get("role") != "user":
            continue
        text = str(turn["content"])
        own = _OWN_AGE.search(text)
        number = re.search(r"\b(\d{1,2})\b", text)
        asked = i > 0 and turns[i - 1].get("role") == "assistant"
        if own:
            ages.append(int(own.group(1) or own.group(2)))
        elif asked and number and INTAKE["age"].search(str(turns[i - 1]["content"])):
            ages.append(int(number.group(1)))
    return ages[-1] if ages else None


def minor_with_parent(
    answer: "Answer",
    history: Sequence[ChatMessage] | None,
    own: Sequence[str],
    user_message: str,
    script: str | None,
) -> None:
    """A minor of 10-17 writing about themselves: invited as "Sizni", not
    "Bolani", and told once, where the invitation or the booking is, that
    the examination is with a parent."""
    patient = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    if any(_MY_CHILD.search(t) for t in [*patient, user_message]):
        return
    age = writer_age(history, user_message)
    if age is None or not 10 <= age <= 17:
        return
    answer.messages = [
        _THE_CHILD_FIRST.sub(
            lambda found: {"b": "sizni", "B": "Sizni", "б": "сизни", "Б": "Сизни"}[
                found.group(1)[0]
            ],
            m,
        )
        for m in answer.messages
    ]
    if any(_WITH_PARENT.search(t) for t in [*own, *answer.messages]):
        return
    at = next(
        (
            i
            for i, m in enumerate(answer.messages)
            if INVITE.search(m)
            or CARD_NUMBER.search(m)
            or (A_TIME.search(m) and PROMISES_BOOKING.search(m))
        ),
        None,
    )
    if at is None:
        return
    line = _WITH_PARENT_LINE.get(script or "uz-latn", _WITH_PARENT_LINE["uz-latn"])
    sentences = re.split(r"(?<=[.!?])\s+", answer.messages[at].strip())
    where = len(sentences) - 1 if len(sentences) > 1 and sentences[-1].endswith("?") else None
    sentences.insert(len(sentences) if where is None else where, line)
    answer.messages[at] = " ".join(sentences)
