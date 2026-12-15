"""A booking typed into the doctor's Telegram bot by the clinic's own people.

Most patients are booked by a person -- on the phone, or in the clinic's
Telegram -- and none of those bookings used to reach the appointment book, so
the assistant kept offering their times. Here the administrator types one
line, the way they would write it on paper:

    Ali Valiyev 90 123 45 67 ertaga 10:00 varikotsele

Whatever is missing is asked for, the day and the free times as buttons, and
nothing is written until the booking has been shown whole and ✅ pressed.
Every later message fills in or corrects the same draft.
"""

import html
import logging
import re
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from app.models.appointment import Appointment, AppointmentStatus
from app.repositories.appointment import AppointmentRepository
from app.repositories.doctor import DoctorRepository
from app.services import booking_notice, phone_check
from app.services.appointment import (
    CLINIC_TIMEZONE,
    DoctorDayOffError,
    OutsideWorkingHoursError,
    Schedule,
    SlotAlreadyBookedError,
    assign_doctor,
    create_appointment,
    days_off,
    is_within_working_hours,
    schedule,
)

logger = logging.getLogger(__name__)

Screen = tuple[str, dict[str, Any] | None]

EXAMPLE = "Ali Valiyev 90 123 45 67 ertaga 10:00 varikotsele"
# A draft left half-way is not picked up by a message written hours later.
KEPT_FOR = timedelta(hours=2)
# Days offered as buttons; a later one is typed ("25.12").
DAYS_OFFERED = 6

_WEEKDAYS = ["Dushanba", "Seshanba", "Chorshanba", "Payshanba", "Juma", "Shanba", "Yakshanba"]
_MONTHS = [
    "yanvar", "fevral", "mart", "aprel", "may", "iyun",
    "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr",
]  # fmt: skip


@dataclass(frozen=True)
class Draft:
    name: str | None = None
    phone: str | None = None
    day: str | None = None  # ISO date
    clock: str | None = None  # HH:MM
    reason: str | None = None
    online: bool | None = None
    started: str | None = None

    @property
    def at(self) -> datetime | None:
        if self.day is None or self.clock is None:
            return None
        return datetime.combine(
            date.fromisoformat(self.day), time.fromisoformat(self.clock), CLINIC_TIMEZONE
        )

    def stored(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


def start(now: datetime) -> Draft:
    return Draft(started=now.astimezone(UTC).isoformat())


def load(stored: Mapping[str, Any] | None, now: datetime) -> Draft | None:
    """The chat's unfinished booking, or None if there is none or it is old."""
    if not stored:
        return None
    known = {f.name for f in fields(Draft)}
    draft = Draft(**{k: v for k, v in stored.items() if k in known})
    try:
        started = datetime.fromisoformat(draft.started or "")
    except ValueError:
        return None
    return draft if now - started <= KEPT_FOR else None


# --- reading the line -----------------------------------------------------------

_GAP = " \n "  # where something was taken out: what stood either side is apart

# "10:30", "soat 10", "соат 10.30". A dot only after "soat": "16.12" is a day.
_CLOCK = re.compile(
    r"(?:\b(?:soat|соат|в)\s*(?P<h1>[01]?\d|2[0-3])(?:[:.](?P<m1>[0-5]\d))?"
    r"|(?<![\d:.])(?P<h2>[01]?\d|2[0-3]):(?P<m2>[0-5]\d))(?![\d:])"
    r"(?:\s*(?:ga|da|га|да)\b)?",
    re.IGNORECASE,
)
_NEAR_DAYS = (
    (re.compile(r"\b(?:indinga|индинга|послезавтра)\b", re.IGNORECASE), 2),
    (re.compile(r"\b(?:ertaga|эртага|завтра)\b", re.IGNORECASE), 1),
    (re.compile(r"\b(?:bugun(?:ga)?|бугун(?:га)?|сегодня)\b", re.IGNORECASE), 0),
)
_DAY_MONTH = re.compile(r"(?<![\d.])(\d{1,2})[./](\d{1,2})(?:[./](\d{4}))?(?!\d|\.\d)")
# Latin whole ("3 marta" is three times, not the third of March), Cyrillic by
# its stem ("16 декабря", "16 декабрга").
_MONTH_WORDS = (
    "yanvar", "fevral", "mart", "aprel", "may", "iyun",
    "iyul", "avgust", "sentabr|sentyabr", "oktabr|oktyabr", "noyabr", "dekabr",
)  # fmt: skip
_MONTH_STEMS = (
    "январ", "феврал", "март", "апрел", "ма[йя]", "июн",
    "июл", "август", "сентябр", "октябр", "ноябр", "декабр",
)  # fmt: skip
_DAY_MONTH_WORD = re.compile(
    r"(?<!\d)(\d{1,2})[\s-]*(?:"
    + "|".join(
        rf"((?:{word})(?:ga|da)?\b|(?:{stem})\w*)"
        for word, stem in zip(_MONTH_WORDS, _MONTH_STEMS, strict=True)
    )
    + ")",
    re.IGNORECASE,
)
_WEEKDAY_WORDS = (
    "dushanba|душанба|понедельник", "seshanba|сешанба|вторник", "chorshanba|чоршанба|сред[ау]",
    "payshanba|пайшанба|четверг", "juma|жума|пятниц[ау]", "shanba|шанба|суббот[ау]",
    "yakshanba|якшанба|воскресенье",
)  # fmt: skip
_WEEKDAY = re.compile(
    r"\b(?:"
    + "|".join(f"({words})" for words in _WEEKDAY_WORDS)
    + r")(?:ga|га)?(?:\s+(?:kuni|куни))?\b",
    re.IGNORECASE,
)
_ONLINE = re.compile(r"\b(?:onlayn|online|онлайн)\b", re.IGNORECASE)
_CLINIC = re.compile(r"\b(?:klinika(?:da|ga)?|клиника(?:да|га)?|oflayn|offline)\b", re.IGNORECASE)
# Nine digits as they are grouped here, with or without 998: what follows them
# ("90 123 45 67 45 yosh") is not part of the number.
_UZ_NUMBER = re.compile(
    r"(?<![\d+])(?:\+?998[\s().-]*)?\d{2}[ \t().-]*\d{3}[ \t().-]*\d{2}[ \t().-]*\d{2}(?!\d)"
    r"|\+998[\s().-]*\d{2}[ \t().-]*\d{3}[ \t().-]*\d{2}[ \t().-]*\d{2}(?!\d)"
)
_PHONE_RUN = re.compile(r"(?:\+|00)?\d[\d \t().\-‐-―]{5,}\d")
# "10.30", once the day has been taken out; "10 ga"; an answer of just "10".
_DOT_CLOCK = re.compile(
    r"(?<![\d.,])(?P<h>[01]?\d|2[0-3])\.(?P<m>00|15|30|45)(?![\d.])(?:\s*(?:ga|da|га|да)\b)?",
    re.IGNORECASE,
)
_HOUR = re.compile(r"(?<![\d.,:+-])(?P<h>[01]?\d|2[0-3])\s*(?:ga|da|га|да)\b", re.IGNORECASE)
_ONLY_HOUR = re.compile(r"\s*(?P<h>[01]?\d|2[0-3])\s*")
_EVENING = re.compile(
    r"\b(?:kechqurun|kechki|kechasi|кечқурун|кечки|кечаси|вечером)\b", re.IGNORECASE
)
_FILLER_WORDS = r"ga|da|га|да|в|на|kuni|куни|soat|соат|tel(?:efon)?|тел(?:ефон)?|raqami?|рақами?"
_FILLER_FIRST = re.compile(rf"^(?:{_FILLER_WORDS})\b[\s:.-]*", re.IGNORECASE)
_FILLER_LAST = re.compile(rf"[\s:.-]*\b(?:{_FILLER_WORDS})$", re.IGNORECASE)
# "ism: Vali" corrects the name, "sabab: ..." the reason.
_NAMED = re.compile(r"^(?:ismi?|исми?|имя)\b[\s:.-]*(?P<value>.+)", re.IGNORECASE)
_REASONED = re.compile(r"^(?:sababi?|сабаби?|причина)\b[\s:.-]*(?P<value>.+)", re.IGNORECASE)
# Said after a name and part of how the person is called.
_HONORIFIC = re.compile(r"^(?:aka|opa|uka|ака|опа|ука)$", re.IGNORECASE)


def _which(match: re.Match[str], first: int) -> int:
    """Which of a pattern's alternatives matched, counted from 0."""
    return next(n for n, group in enumerate(match.groups()[first:]) if group)


def _calendar_day(day: int, month: int, year: int | None, today: date) -> date | None:
    """That day, this year or -- already behind us -- the next."""
    try:
        found = date(year or today.year, month, day)
        return found.replace(year=today.year + 1) if year is None and found < today else found
    except ValueError:
        return None


def _day_in(text: str, today: date) -> tuple[date | None, str]:
    """The day named, and the text without it."""

    def without(match: re.Match[str]) -> str:
        return text[: match.start()] + _GAP + text[match.end() :]

    for pattern, ahead in _NEAR_DAYS:
        if near := pattern.search(text):
            return today + timedelta(days=ahead), without(near)
    for match in _DAY_MONTH.finditer(text):
        year = int(match.group(3)) if match.group(3) else None
        if day := _calendar_day(int(match.group(1)), int(match.group(2)), year, today):
            return day, without(match)
    for match in _DAY_MONTH_WORD.finditer(text):
        if day := _calendar_day(int(match.group(1)), _which(match, 1) + 1, None, today):
            return day, without(match)
    if weekday := _WEEKDAY.search(text):
        ahead = (_which(weekday, 0) - today.weekday()) % 7
        return today + timedelta(days=ahead), without(weekday)
    return None, text


def _name_and_rest(words: str) -> tuple[str | None, str | None]:
    """ "Ali Valiyev varikotsele" -> the capitalised words, then the rest. All
    in small letters, the first two are the name."""
    parts = words.split()
    if not parts:
        return None, None
    count = 0
    if parts[0][:1].isupper():
        while count < min(len(parts), 3) and parts[count][:1].isupper():
            count += 1
    else:
        count = min(len(parts), 2)
        if len(parts) > 1 and _HONORIFIC.match(parts[1]):
            count = 2
        parts[:count] = [
            part if _HONORIFIC.match(part) else part[:1].upper() + part[1:]
            for part in parts[:count]
        ]
    if count < len(parts) and _HONORIFIC.match(parts[count]):
        count += 1
    return " ".join(parts[:count]), " ".join(parts[count:]) or None


def _phone_in(text: str) -> tuple[str | None, str | None, str]:
    """The number, or what was wrong with it, and the text without it."""
    for match in _UZ_NUMBER.finditer(text):
        number = phone_check.read(match.group(0))
        if number is not None and number.kind == phone_check.UZ:
            return number.shown, None, text[: match.start()] + _GAP + text[match.end() :]
    for match in _PHONE_RUN.finditer(text):
        number = phone_check.read(match.group(0))
        if number is None:
            continue  # a sum, a date
        rest = text[: match.start()] + _GAP + text[match.end() :]
        if number.kind in (phone_check.UZ, phone_check.FOREIGN):
            return number.shown, None, rest
        return None, f"Raqam to'g'ri emas: {match.group(0).strip()}", rest
    return None, None, text


def _clock_in(text: str, *, answering: bool) -> tuple[str | None, str]:
    """A time said without a colon, read last: by now the day and the number
    are out of the text. `answering`: the time is what was just asked."""
    found = _DOT_CLOCK.search(text) or _HOUR.search(text)
    if found is None and answering:
        found = _ONLY_HOUR.fullmatch(text)
    if found is None:
        return None, text
    minute = found.groupdict().get("m") or "00"
    return (
        f"{int(found.group('h')):02d}:{minute}",
        text[: found.start()] + _GAP + text[found.end() :],
    )


def _afternoon(clock: str, evening: bool) -> str:
    """ "soat 2 ga" is two in the afternoon, "kechqurun 8 da" is 20:00: nobody
    is seen at night."""
    hour, minute = clock.split(":")
    if 1 <= int(hour) <= 6 or (evening and int(hour) < 12):
        return f"{int(hour) + 12:02d}:{minute}"
    return clock


def read(text: str, draft: Draft, now: datetime) -> tuple[Draft, str | None]:
    """The draft with what this message says put in, and what was wrong with
    it, if anything. What is said now wins over what was said before."""
    today = now.astimezone(CLINIC_TIMEZONE).date()
    rest = text
    clock: str | None = None

    if said := _CLOCK.search(rest):
        hour = said.group("h1") or said.group("h2")
        clock = f"{int(hour):02d}:{said.group('m1') or said.group('m2') or '00'}"
        rest = rest[: said.start()] + _GAP + rest[said.end() :]
    day, rest = _day_in(rest, today)
    if day is not None:
        draft = replace(draft, day=day.isoformat())
    phone, problem, rest = _phone_in(rest)
    if phone is not None:
        draft = replace(draft, phone=phone)
    if clock is None:
        asked = bool(draft.name and draft.phone and draft.day and not draft.clock)
        clock, rest = _clock_in(rest, answering=asked)
    if clock is not None:
        evening = _EVENING.search(rest) is not None
        draft = replace(draft, clock=_afternoon(clock, evening))
        rest = _EVENING.sub(_GAP, rest)
    if _ONLINE.search(rest):
        draft, rest = replace(draft, online=True), _ONLINE.sub(_GAP, rest)
    elif _CLINIC.search(rest):
        draft, rest = replace(draft, online=False), _CLINIC.sub(_GAP, rest)

    pieces = []
    for piece in re.split(r"[\n,;|]+", rest):
        cleaned = piece.strip(" .:-–—\t")
        while (shorter := _FILLER_LAST.sub("", _FILLER_FIRST.sub("", cleaned))) != cleaned:
            cleaned = shorter
        if named := _NAMED.match(cleaned):
            draft = replace(draft, name=" ".join(named.group("value").split())[:80])
        elif reasoned := _REASONED.match(cleaned):
            pieces.append(" ".join(reasoned.group("value").split()))
        elif any(ch.isalpha() for ch in cleaned):
            pieces.append(" ".join(cleaned.split()))
    if pieces and draft.name is None:
        name, more = _name_and_rest(pieces.pop(0))
        draft = replace(draft, name=(name or "")[:80] or None)
        if more:
            pieces.insert(0, more)
    if pieces:
        draft = replace(draft, reason=", ".join(pieces)[:200])
    return draft, problem


def has_phone(text: str) -> bool:
    """Whether a message typed out of the blue is a booking: it has a number."""
    today = datetime.now(CLINIC_TIMEZONE).date()
    return _phone_in(_day_in(_CLOCK.sub(_GAP, text), today)[1])[0] is not None


# --- what is shown ----------------------------------------------------------------


def _btn(text: str, data: str) -> dict[str, str]:
    return {"text": text, "callback_data": f"a:{data}"}


_CANCEL = [_btn("✖️ Bekor qilish", "x")]


def _long(day: date) -> str:
    return f"{_WEEKDAYS[day.weekday()]}, {day.day}-{_MONTHS[day.month - 1]}"


def _is_online(draft: Draft, week: Schedule) -> bool:
    at = draft.at
    return bool(draft.online) or (at is not None and week.in_evening(at))


def _summary(draft: Draft, week: Schedule) -> list[str]:
    lines = []
    if draft.name:
        lines.append(f"👤 <b>{html.escape(draft.name)}</b>")
    if draft.phone:
        lines.append(f"📞 <code>{html.escape(draft.phone)}</code>")
    if draft.day:
        lines.append(f"📅 {_long(date.fromisoformat(draft.day))}")
    if draft.clock:
        lines.append(f"🕐 <b>{draft.clock}</b>")
    if draft.at is not None or draft.online is not None:
        lines.append("💻 Onlayn" if _is_online(draft, week) else "🏥 Klinikada")
    if draft.reason:
        lines.append(f"📝 {html.escape(draft.reason)}")
    return lines


async def free_on(repo: AppointmentRepository, day: date, now: datetime) -> list[datetime]:
    """The free times of one day, as the appointment book has them."""
    if day in await days_off(repo):
        return []
    slots = [s for s in (await schedule(repo)).day_slots(day) if s > now]
    if not slots:
        return []
    taken = {
        a.scheduled_at
        for a in await repo.list_active_between(
            slots[0].astimezone(UTC), (slots[-1] + timedelta(minutes=1)).astimezone(UTC)
        )
    }
    return [s for s in slots if s.astimezone(UTC) not in taken]


async def _why_not(repo: AppointmentRepository, at: datetime, now: datetime) -> str | None:
    """Why this time cannot be booked, or None."""
    if at <= now:
        return "Bu vaqt o'tib ketgan"
    if at.date() in await days_off(repo):
        return "Bu kun yopilgan"
    if not is_within_working_hours(at, await schedule(repo)):
        return "Bu vaqt ish jadvalida yo'q"
    if await repo.get_active_at(at.astimezone(UTC)) is not None:
        return "Bu vaqt band"
    return None


async def screen(
    repo: AppointmentRepository, draft: Draft, now: datetime, problem: str | None = None
) -> tuple[Draft, Screen]:
    """The next question, or the whole booking to confirm. Returns the draft
    too: a time that cannot be booked is taken out of it."""
    week = await schedule(repo)
    if draft.at is not None and (reason := await _why_not(repo, draft.at, now)):
        problem = f"{reason}: {draft.clock}"
        draft = replace(draft, clock=None)
        if not await free_on(repo, date.fromisoformat(draft.day or ""), now):
            draft = replace(draft, day=None)

    head = ["➕ <b>Qabul qo'shish</b>", ""]
    said = _summary(draft, week)
    if said:
        head += [*said, ""]
    if problem:
        head += [f"⚠️ {html.escape(problem)}", ""]

    if not draft.name and not draft.phone and not said:
        head += [
            "Bitta xabarda yozing: ism, telefon, kun, soat, sabab.",
            f"Masalan: <code>{EXAMPLE}</code>",
        ]
        return draft, ("\n".join(head), {"inline_keyboard": [_CANCEL]})
    if not draft.name:
        return draft, (
            "\n".join([*head, "Bemorning <b>ismini</b> yozing."]),
            {"inline_keyboard": [_CANCEL]},
        )
    if not draft.phone:
        return draft, (
            "\n".join([*head, "<b>Telefon raqamini</b> yozing."]),
            {"inline_keyboard": [_CANCEL]},
        )
    today = now.astimezone(CLINIC_TIMEZONE).date()
    if not draft.day:
        rows: list[list[dict[str, str]]] = []
        for n in range(21):
            day = today + timedelta(days=n)
            free = await free_on(repo, day, now)
            if not free:
                continue
            word = {0: "Bugun", 1: "Ertaga"}.get(n, _WEEKDAYS[day.weekday()])
            button = _btn(f"{word} · {day:%d.%m} ({len(free)})", f"d:{day.isoformat()}")
            if rows and len(rows[-1]) < 2:
                rows[-1].append(button)
            else:
                rows.append([button])
            if sum(len(row) for row in rows) == DAYS_OFFERED:
                break
        return draft, (
            "\n".join([*head, "Qaysi <b>kun</b>? Qavsda — bo'sh joylar soni."]),
            {"inline_keyboard": [*rows, _CANCEL]},
        )
    if not draft.clock:
        day = date.fromisoformat(draft.day)
        buttons = [_btn(f"{s:%H:%M}", f"t:{s:%H%M}") for s in await free_on(repo, day, now)]
        rows = [buttons[i : i + 4] for i in range(0, len(buttons), 4)]
        ask = "Soat <b>nechchiga</b>? Bo'sh vaqtlar:" if rows else "Bu kunda bo'sh vaqt yo'q."
        if week.evening_start and week.evening_end:
            ask += (
                f"\n<i>Kechki onlayn uchun soatni yozing: {week.evening_start:%H:%M}–"
                f"{week.evening_end:%H:%M}.</i>"
            )
        return draft, (
            "\n".join([*head, ask]),
            {"inline_keyboard": [*rows, [_btn("📅 Boshqa kun", "day")], _CANCEL]},
        )
    evening = draft.at is not None and week.in_evening(draft.at)
    place = (
        []
        if evening
        else [
            [
                (
                    _btn("🏥 Klinikada qilish", "v:0")
                    if _is_online(draft, week)
                    else _btn("💻 Onlayn qilish", "v:1")
                )
            ]
        ]
    )
    return draft, (
        "\n".join(
            [
                *head,
                "To'g'rimi? Tuzatish uchun yozing, masalan: "
                "<code>11:00</code> yoki <code>ism: Vali</code>",
            ]
        ),
        {
            "inline_keyboard": [
                [_btn("✅ Saqlash", "save")],
                *place,
                [_btn("🕐 Boshqa vaqt", "time"), _btn("✏️ Qaytadan", "new")],
                _CANCEL,
            ]
        },
    )


def press(draft: Draft, action: str, now: datetime) -> Draft:
    """The draft after one of its buttons (all but save and cancel)."""
    kind, _, value = action.partition(":")
    if kind == "new":
        return start(now)
    if kind == "day":
        return replace(draft, day=None, clock=None)
    if kind == "time":
        return replace(draft, clock=None)
    if kind == "v":
        return replace(draft, online=value == "1")
    if kind == "d":
        try:
            return replace(draft, day=date.fromisoformat(value).isoformat(), clock=None)
        except ValueError:
            return draft
    if kind == "t" and re.fullmatch(r"(?:[01]\d|2[0-3])[0-5]\d", value):
        return replace(draft, clock=f"{value[:2]}:{value[2:]}")
    return draft


async def save(
    repo: AppointmentRepository, draft: Draft, now: datetime
) -> tuple[Appointment | None, str | None]:
    """The booking written, or why it could not be. Confirmed at once: the
    clinic's own person has spoken to the patient."""
    if not (draft.name and draft.phone and draft.at):
        return None, "Ma'lumot to'liq emas"
    if reason := await _why_not(repo, draft.at, now):
        return None, f"{reason}: {draft.clock}"
    at = draft.at.astimezone(UTC)
    try:
        doctors = await DoctorRepository(repo.session).list_active()
        doctor_id, doctor_name = await assign_doctor(repo, doctors, at)
        appointment = await create_appointment(
            repo,
            scheduled_at=at,
            source="operator",
            patient_name=draft.name,
            patient_phone=draft.phone,
            doctor_id=doctor_id,
            doctor_name=doctor_name,
            notes=booking_notice.with_place(
                draft.reason, online=_is_online(draft, await schedule(repo))
            ),
        )
    except SlotAlreadyBookedError:
        return None, f"Bu vaqt hozirgina band bo'ldi: {draft.clock}"
    except (DoctorDayOffError, OutsideWorkingHoursError):
        return None, f"Bu vaqt ish jadvalida yo'q: {draft.clock}"
    appointment.status = AppointmentStatus.CONFIRMED
    await repo.session.commit()
    logger.info("quick_booking_saved", extra={"appointment_id": str(appointment.id)})
    return appointment, None


def saved_screen(draft: Draft, appointment_id: uuid.UUID, week: Schedule) -> Screen:
    day = draft.day or ""
    return (
        "\n".join(["✅ <b>Qabul saqlandi</b>", "", *_summary(draft, week)]),
        {
            "inline_keyboard": [
                [
                    {"text": "📋 Shu kun ro'yxati", "callback_data": f"l:{day}"},
                    _btn("➕ Yana qo'shish", "new"),
                ]
            ]
        },
    )
