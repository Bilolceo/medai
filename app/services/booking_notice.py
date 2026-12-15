"""What the patient is told when the clinic confirms their paid booking.

The assistant tells a paying patient "Chek tekshirilgach siz <vaqt> ga
yozilasiz" (the doctor's rule, step 10) and never says they are booked
itself. A person confirms the payment from the doctor's Telegram bot, and
this is the message that then goes to the patient -- in the alphabet of
their conversation, with the day written out, so "ertaga" a day later is not
read as the day after.

Every sentence here is the doctor's own wording from the rules; nothing
about the visit (price, address, what to bring) is added that the rules do
not give.
"""

import re
from datetime import date, datetime

from app.services.doctor_template import to_cyrillic

_WEEKDAYS = {
    "uz-latn": ["dushanba", "seshanba", "chorshanba", "payshanba", "juma", "shanba", "yakshanba"],
    "uz-cyrl": ["душанба", "сешанба", "чоршанба", "пайшанба", "жума", "шанба", "якшанба"],
    "ru": ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"],
}
_MONTHS = {
    "uz-latn": [
        "yanvar", "fevral", "mart", "aprel", "may", "iyun",
        "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr",
    ],
    "uz-cyrl": [
        "январь", "февраль", "март", "апрель", "май", "июнь",
        "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
    ],
    "ru": [
        "января", "февраля", "марта", "апреля", "мая", "июня",
        "июля", "августа", "сентября", "октября", "ноября", "декабря",
    ],
}  # fmt: skip

# How the visit was agreed, as the assistant's note for the clinic says it
# ("ONLAYN KONSULTATSIYA ertaga 09:00, 50% to'landi ...").
_ONLINE = re.compile(r"onlayn|online|онлайн", re.IGNORECASE)


_CLINIC = re.compile(r"klinika|клиника|oflayn|offline|офлайн", re.IGNORECASE)


def is_online(notes: str | None) -> bool:
    return bool(notes and _ONLINE.search(notes))


def says_where(notes: str | None) -> bool:
    """Whether the note tells online from the clinic at all: "SPORT
    KONSULTATSIYA ertaga 09:00" (live, 2026-12-14) does not."""
    return bool(notes and (_ONLINE.search(notes) or _CLINIC.search(notes)))


def with_place(notes: str | None, *, online: bool) -> str:
    """The note with where the visit is put first, unless it already says."""
    if says_where(notes):
        return notes or ""
    place = "ONLAYN" if online else "KLINIKA"
    return f"{place} · {notes}" if notes else place


def without_place(notes: str) -> str:
    """The note without the place with_place() put first: where the visit is
    has its own line on a card, and alone it is not a reason to come."""
    return re.sub(r"^(?:ONLAYN|KLINIKA)(?:\s*·\s*|$)", "", notes).strip()


def day_word(day: date, today: date, script: str) -> str:
    """The day as it is said next to a time: "ertaga", "dushanba kuni",
    "21 декабря"."""
    script = script if script in _WEEKDAYS else "uz-latn"
    near = {
        "uz-latn": ("bugun", "ertaga"),
        "uz-cyrl": ("бугун", "эртага"),
        "ru": ("сегодня", "завтра"),
    }[script]
    ahead = (day - today).days
    if ahead in (0, 1):
        return near[ahead]
    if script == "ru":
        return f"{day.day} {_MONTHS[script][day.month - 1]}"
    weekday = _WEEKDAYS[script][day.weekday()]
    return f"{weekday} kuni" if script == "uz-latn" else f"{weekday} куни"


def paid_confirmation(
    doctor_name: str | None, local: datetime, script: str, *, online: bool
) -> str:
    """The confirmation, in uz-latn, uz-cyrl or ru (anything else: uz-latn)."""
    script = script if script in _WEEKDAYS else "uz-latn"
    weekday = _WEEKDAYS[script][local.weekday()]
    month = _MONTHS[script][local.month - 1]
    clock = f"{local:%H:%M}"
    name = (doctor_name or "").strip()
    if script == "uz-cyrl":
        doctor = f"доктор {to_cyrillic(name)}" if name else "доктор"
        visit = "онлайн консультациясига" if online else "қабулига"
        return (
            "Тўловингиз тасдиқланди ✅\n"
            f"Сиз {local.day}-{month}, {weekday} куни соат {clock} га {doctor} {visit} "
            "ёзилдингиз. Қабулдан 1–2 соат олдин администраторимиз қўнғироқ қилиб тасдиқлайди."
        )
    if script == "ru":
        doctor = f"доктор {to_cyrillic(name)}" if name else "доктор"
        visit = "онлайн-консультация" if online else "приём"
        return (
            "Оплата подтверждена ✅\n"
            f"Ваша запись: {visit}, {doctor} — {weekday}, {local.day} {month}, в {clock}. "
            "За 1–2 часа до приёма администратор позвонит для подтверждения."
        )
    doctor = f"doktor {name}" if name else "doktor"
    visit = "onlayn konsultatsiyasiga" if online else "qabuliga"
    return (
        "To'lovingiz tasdiqlandi ✅\n"
        f"Siz {local.day}-{month}, {weekday} kuni soat {clock} ga {doctor} {visit} "
        "yozildingiz. Qabuldan 1–2 soat oldin administratorimiz qo'ng'iroq qilib tasdiqlaydi."
    )
