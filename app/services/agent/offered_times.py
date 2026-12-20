"""The days and times a reply names, held to the calendar and the book.

The audit of 2026-12-20 (328 live chats, the owner's request):
* "Сизни 23-чи 10:00 га ёзиб қўяман" after offering "09:00, 11:00 ва 12:30"
  for the 23rd -- a time the book did not have free;
* "Bugun 11:00 va 12:30, ertaga 09:00" word for word the rules' example,
  offered while the book said otherwise;
* "23-чи эртага 10:00 га" on Sunday the 20th: the 23rd is a Wednesday.

A time the reply offers or books is checked against THE APPOINTMENT BOOK and
corrected once by the model; "ertaga" beside a date that is not tomorrow is
taken out."""

import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta

from app.services.agent.model import Answer
from app.services.agent.patterns import A_TIME
from app.services.agent.wishes import _WEEKDAY, _WEEKDAYS

CORRECT_TIME = (
    "Your last answer offered or booked times that are not free in THE APPOINTMENT BOOK: "
    "{times}. Write the answer again, same JSON, offering only times the book lists as free "
    "({free}). If the patient asked for a time that is not free, say so and offer the nearest "
    "free ones. Keep the cards and the lead."
)

# A sentence that offers or books a time -- not one saying a time is taken.
_OFFER = re.compile(
    r"(?i)bo.?sh\b|бўш\b|свободн|yozib\s+qo.y|ёзиб\s+қў[йя]|запиш"
    r"|yozilasiz|ёзиласиз|kela\s+olasizmi|кела\s+оласизми|сможете\s+прийти"
)
_TAKEN = re.compile(
    r"(?i)\bband\b|\bбанд\b|занят|\byo.?q\b|\bйўқ\b|\bнет\b|\bemas\b|\bэмас\b|\bне\s+свобод"
    r"|o.?tib\s+ketgan|ўтиб\s+кетган|прош[её]л"
)
_TODAY = re.compile(r"(?i)\b(?:bugun|бугун|сегодня)")
_TOMORROW_WORD = r"(?:ertaga|эртага|завтра)"
_TOMORROW = re.compile(rf"(?i)\b{_TOMORROW_WORD}")
_AFTER_TOMORROW = re.compile(r"(?i)\b(?:indinga|индинга|послезавтра)")
_MONTHS = {
    "dekabr": 12, "декабр": 12, "yanvar": 1, "январ": 1, "fevral": 2, "феврал": 2,
    "noyabr": 11, "ноябр": 11,
}  # fmt: skip
# "23-чи", "23-chi", "23-го", "23 декабр", "23.12" -- a day of the month.
_DATE_BODY = (
    r"\b(?P<day>[1-9]|[12]\d|3[01])(?:"
    r"\s?[-–]?\s?(?:i?n?chi|и?н?чи|го\b|ое\b|числ)"
    rf"|\s?[-–]?\s?(?P<month>{'|'.join(_MONTHS)})\w*"
    r"|\.(?P<num>0?[1-9]|1[0-2])\b(?![.:]\d))"
)
_DATE = re.compile(rf"(?i){_DATE_BODY}")
_A_WEEKDAY = r"\b(?:" + "|".join(_WEEKDAYS) + r")\w*"
# A sentence; "12.30" is a time, not two sentences.
_SENTENCE = re.compile(r"(?:[^.!?\n]|(?<=\d)\.(?=\d))+[.!?]?")
# The book holds the clinic's day; the evening online hours (19:00-22:00) are not in it.
_CLINIC_HOURS = ("08:00", "16:59")


def _date_of(found: re.Match[str], now: datetime) -> date | None:
    day = int(found["day"])
    month_word = (found["month"] or "").lower()
    month: int | None = now.month
    if month_word:
        month = next((n for word, n in _MONTHS.items() if month_word.startswith(word)), None)
    elif found["num"]:
        month = int(found["num"])
    if month is None:
        return None
    year = now.year
    if (month, day) < (now.month, now.day):
        if found["month"] or found["num"]:
            year += 1
        else:  # "3-chi" on the 20th is next month's
            month, year = (1, year + 1) if month == 12 else (month + 1, year)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _weekday_date(name: str, now: datetime) -> date | None:
    found = _WEEKDAY.search(name)
    if found is None:
        return None
    weekday = next(n for n in range(len(_WEEKDAYS)) if found[f"d{n}"])
    return (now + timedelta(days=(weekday - now.weekday()) % 7)).date()


def _day_marks(text: str, now: datetime) -> list[tuple[int, date]]:
    marks: list[tuple[int, date]] = []
    marks += [(f.start(), now.date()) for f in _TODAY.finditer(text)]
    marks += [(f.start(), now.date() + timedelta(days=1)) for f in _TOMORROW.finditer(text)]
    marks += [(f.start(), now.date() + timedelta(days=2)) for f in _AFTER_TOMORROW.finditer(text)]
    for found in _WEEKDAY.finditer(text):
        day = _weekday_date(found.group(0), now)
        if day is not None:
            marks.append((found.start(), day))
    for found in _DATE.finditer(text):
        day = _date_of(found, now)
        if day is not None:
            marks.append((found.start(), day))
    return sorted(marks)


def wrong_times(
    answer: Answer, now: datetime, slots: Sequence[datetime], booked: bool
) -> list[str]:
    """ "<day> HH:MM" for each time offered or booked that the book does not
    have free."""
    if booked or not slots:
        return []  # a booked patient hears their own time, which the book shows taken
    free = {(s.date(), f"{s:%H:%M}") for s in slots if s > now}
    any_day = {t for _, t in free}
    # Only a day the book has free times on is judged: past its last day, or
    # a day with none (Sunday, a day full up), the reply is the rules' business.
    open_days = {d for d, _ in free}
    wrong: list[str] = []
    for message in answer.messages:
        if not _OFFER.search(message):
            continue
        marks = _day_marks(message, now)
        for sentence in _SENTENCE.finditer(message):
            if _TAKEN.search(sentence.group(0)):
                continue
            for found in A_TIME.finditer(sentence.group(0)):
                hour, minute = re.split(r"[:.]", found.group(0))
                time = f"{int(hour):02d}:{minute}"
                if not _CLINIC_HOURS[0] <= time <= _CLINIC_HOURS[1]:
                    continue
                at = sentence.start() + found.start()
                days = [d for pos, d in marks if pos < at]
                if days and days[-1] not in open_days:
                    continue
                if days and (days[-1], time) not in free:
                    wrong.append(f"{days[-1]:%A %d.%m} {time}")
                elif not days and time not in any_day:
                    wrong.append(time)
    return wrong


def free_for(wrong: Sequence[str], now: datetime, slots: Sequence[datetime]) -> str:
    """The free times of the days the wrong ones were on (or the next
    three days), for the correction."""
    days = sorted({s.date() for s in slots if s > now})
    named = {w.split(" ")[0] for w in wrong if " " in w}
    chosen = [d for d in days if f"{d:%A}" in named] or days
    parts = []
    for day in chosen[:3]:
        times = [f"{s:%H:%M}" for s in slots if s > now and s.date() == day]
        parts.append(f"{day:%A %d.%m}: {', '.join(times)}")
    return "; ".join(parts) or "none"


def drop_wrong_times(
    answer: Answer, now: datetime, slots: Sequence[datetime], booked: bool
) -> None:
    answer.messages = [
        m for m in answer.messages if not wrong_times(Answer(messages=[m]), now, slots, booked)
    ]


# "23-чи эртага 10:00 га" -- "ertaga" beside a date or a weekday that is not
# tomorrow's: the date stands, the word goes. Not across a comma: "bugun,
# ertaga, shanba va dushanba" is a list.
_DATE_THEN_TOMORROW = re.compile(rf"(?i)(?P<date>{_DATE_BODY})\s+{_TOMORROW_WORD}\b")
_TOMORROW_THEN_DATE = re.compile(
    rf"(?i)\b{_TOMORROW_WORD}\s+(?:kuni\s+|куни\s+)?(?P<date>{_DATE_BODY})"
)
_WEEKDAY_THEN_TOMORROW = re.compile(
    rf"(?i)(?P<date>{_A_WEEKDAY}(?:\s+(?:kuni|куни))?)\s+{_TOMORROW_WORD}\b"
)
_TOMORROW_THEN_WEEKDAY = re.compile(rf"(?i)\b{_TOMORROW_WORD}\s+(?P<date>{_A_WEEKDAY})")


def no_false_tomorrow(answer: Answer, now: datetime) -> None:
    tomorrow = (now + timedelta(days=1)).date()

    def by_date(found: re.Match[str]) -> str:
        day = _date_of(found, now)
        return found.group(0) if day is None or day == tomorrow else found["date"]

    def by_weekday(found: re.Match[str]) -> str:
        day = _weekday_date(found["date"], now)
        return found.group(0) if day is None or day == tomorrow else found["date"]

    fixed = []
    for message in answer.messages:
        message = _DATE_THEN_TOMORROW.sub(by_date, message)
        message = _TOMORROW_THEN_DATE.sub(by_date, message)
        message = _WEEKDAY_THEN_TOMORROW.sub(by_weekday, message)
        message = _TOMORROW_THEN_WEEKDAY.sub(by_weekday, message)
        fixed.append(message)
    answer.messages = fixed


# The rule says it ("never offer today's or tomorrow's clinic times to a
# patient who is not near") and the model still did, in a dozen chats of the
# audit: "Завтра есть 09:00 и 10:00" to a patient in Kyrgyzstan two replies
# after "Вы далеко…" (live, 2026-12-20 18:01). Once the clinic has said they
# are far, and they have named no day, today's and tomorrow's times give way
# to the question of the day.
_SAID_FAR = re.compile(
    r"(?i)uzoqda\s+ekansiz|узоқда\s+экансиз|вы\s+(?:находитесь\s+)?далеко|издалека"
)
_ONLINE = re.compile(r"(?i)onl[ae]yn|online|онлайн|video|видео")
_WHICH_DAY = {
    "uz-latn": "Toshkentga qaysi kuni kela olasiz?",
    "uz-cyrl": "Тошкентга қайси куни кела оласиз?",
    "ru": "В какой день сможете быть в Ташкенте?",
}


_SOON_WORD = re.compile(rf"(?i)\b(?:bugun|бугун|сегодня|{_TOMORROW_WORD[3:-1]})")


def _soon_times(message: str, now: datetime) -> bool:
    soon = {now.date(), now.date() + timedelta(days=1)}
    marks = _day_marks(message, now)
    for found in A_TIME.finditer(message):
        hour = int(re.split(r"[:.]", found.group(0))[0])
        if not 8 <= hour <= 16:
            continue
        days = [d for pos, d in marks if pos < found.start()]
        if days and days[-1] in soon:
            return True
    return False


def far_not_soon(
    answer: Answer,
    own: Sequence[str],
    patient_said: Sequence[str],
    now: datetime,
    script: str | None,
) -> None:
    if not any(_SAID_FAR.search(m) for m in own):
        return
    if any(_day_marks(said, now) for said in patient_said):
        return  # a day they named is theirs to be offered
    # Online from afar is what the far line offers: its times may be tomorrow's.
    if any(_ONLINE.search(t) for t in patient_said) or any(
        _ONLINE.search(t) for t in [*own, *answer.messages] if not _SAID_FAR.search(t)
    ):
        return
    first = next((i for i, m in enumerate(answer.messages) if _soon_times(m, now)), None)
    if first is None:
        return
    # What was said before the times stays ("Метод доктор скажет на осмотре."):
    # from the first sentence with one, the rest -- the times and the question
    # about them -- gives way.
    sentences = _SENTENCE.findall(answer.messages[first])
    cut = next(
        (i for i in range(len(sentences)) if _soon_times("".join(sentences[: i + 1]), now)),
        len(sentences) - 1,
    )
    # "Ertaga bo'sh vaqtlar bor. 09:00 yoki 10:00?" -- the day said one sentence before.
    while cut and _SOON_WORD.search(sentences[cut - 1]) and not A_TIME.search(sentences[cut - 1]):
        cut -= 1
    kept = "".join(sentences[:cut]).strip()
    line = _WHICH_DAY.get(script or "uz-latn", _WHICH_DAY["uz-latn"])
    answer.messages = [*answer.messages[:first], *([kept] if kept else []), line]
