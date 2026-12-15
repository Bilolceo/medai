"""Adding a booking from the doctor's Telegram bot: one typed line read into a
draft, what is missing asked for with buttons, nothing written before ✅."""

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.doctor_telegram as dt
from app.models.appointment import Appointment, AppointmentStatus
from app.repositories.appointment import AppointmentRepository
from app.services import quick_booking as qb
from app.services.appointment import CLINIC_TIMEZONE, DAYS_OFF_KEY
from tests.conftest import Seed, isolated_settings

AsTenant = Callable[[uuid.UUID], AbstractContextManager[None]]

# A Tuesday, 12:00 in Tashkent.
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=CLINIC_TIMEZONE)


def _read(text: str, draft: qb.Draft | None = None) -> qb.Draft:
    return qb.read(text, draft or qb.start(NOW), NOW)[0]


# --- the line ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "name", "day", "clock", "reason"),
    [
        (qb.EXAMPLE, "Ali Valiyev", "2026-12-16", "10:00", "varikotsele"),
        ("ali 901234567 bugun 15:30", "Ali", "2026-12-15", "15:30", None),
        ("Али Валиев, +998 90 123 45 67, эртага соат 9 га, бош оғриғи",
         "Али Валиев", "2026-12-16", "09:00", "бош оғриғи"),
        ("ertaga 10:00 ga Ali 901234567 eriksiya", "Ali", "2026-12-16", "10:00", "eriksiya"),
        ("Ali 90 123 45 67 18.12 soat 11.30", "Ali", "2026-12-18", "11:30", None),
        ("Ali 901234567 18-dekabr 11:00", "Ali", "2026-12-18", "11:00", None),
        ("Али 901234567 18 декабря в 11:00", "Али", "2026-12-18", "11:00", None),
        ("Ali 901234567 juma kuni 11:00", "Ali", "2026-12-18", "11:00", None),
        ("Ali 901234567 5.01 11:00", "Ali", "2027-01-05", "11:00", None),
        ("Jumaniyoz 901234567 kuniga 3 marta", "Jumaniyoz", None, None, "kuniga 3 marta"),
        ("Ali\n90 123 45 67\nindinga\n09:30\nprostata, 45 yosh",
         "Ali", "2026-12-17", "09:30", "prostata, 45 yosh"),
        # The way people really type it.
        ("Sardor aka 998901234567 ertaga soat 9 da prostata 52 yosh",
         "Sardor aka", "2026-12-16", "09:00", "prostata 52 yosh"),
        ("Ali 90-123-45-67 ertaga 10 ga", "Ali", "2026-12-16", "10:00", None),
        ("Ali 90 123 45 67 ertaga 10.00", "Ali", "2026-12-16", "10:00", None),
        ("Ali 90 123 45 67 45 yosh ertaga 10:00", "Ali", "2026-12-16", "10:00", "45 yosh"),
        ("ertaga 901234567 10 ga Ali", "Ali", "2026-12-16", "10:00", None),
        ("Ali 901234567 ertaga soat 2 ga", "Ali", "2026-12-16", "14:00", None),
        ("Ali 901234567 ertaga kechqurun 8 da", "Ali", "2026-12-16", "20:00", None),
        ("Иван Петров в среду в 10:00 901234567 простатит",
         "Иван Петров", "2026-12-16", "10:00", "простатит"),
        ("ali valiyev varikotsele 901234567 ertaga 10:00",
         "Ali Valiyev", "2026-12-16", "10:00", "varikotsele"),
        ("Ismoil 901234567 ertaga 10:00 600 000 to'ladi",
         "Ismoil", "2026-12-16", "10:00", "600 000 to'ladi"),
        ("Ali 901234567 ertaga 10:00 PSA 4.25", "Ali", "2026-12-16", "10:00", "PSA 4.25"),
    ],
)  # fmt: skip
def test_one_line_is_read_the_way_it_is_written(
    text: str, name: str, day: str | None, clock: str | None, reason: str | None
) -> None:
    draft = _read(text)
    assert draft.phone == "+998 90 123 45 67"
    assert (draft.name, draft.day, draft.clock, draft.reason) == (name, day, clock, reason)


def test_online_is_heard_and_is_not_the_reason() -> None:
    assert _read("Ali 901234567 ertaga 10:00 onlayn").online is True
    assert _read("Ali 901234567 ertaga 10:00 onlayn").reason is None
    assert _read("Ali 901234567 ertaga 10:00 klinikada").online is False


def test_a_later_message_fills_in_and_corrects() -> None:
    draft = _read("Ali Valiyev")
    draft = _read("901234567", draft)
    draft = _read("ertaga 10:00", draft)
    draft = _read("yo'q, 11:00", draft)
    draft = _read("varikotsele", draft)
    assert (draft.name, draft.day, draft.clock) == ("Ali Valiyev", "2026-12-16", "11:00")
    assert draft.reason == "varikotsele"
    draft = _read("ism: Vali Aliyev", draft)
    draft = _read("sabab: prostata", draft)
    assert (draft.name, draft.reason, draft.clock) == ("Vali Aliyev", "prostata", "11:00")


def test_a_bare_hour_is_a_time_only_when_the_time_was_asked() -> None:
    asked = _read("Ali 901234567 ertaga")
    assert _read("11", asked).clock == "11:00"
    assert _read("11", _read("Ali")).clock is None


def test_a_number_with_a_digit_missing_is_said_not_saved() -> None:
    draft, problem = qb.read("Ali 90 123 45 6 ertaga 10:00", qb.start(NOW), NOW)
    assert draft.phone is None and draft.name == "Ali"
    assert problem is not None and "90 123 45 6" in problem


def test_a_draft_left_for_hours_is_forgotten() -> None:
    stored = _read("Ali 901234567").stored()
    assert qb.load(stored, NOW + timedelta(minutes=30)) is not None
    assert qb.load(stored, NOW + timedelta(hours=3)) is None
    assert qb.load({}, NOW) is None and qb.load({"name": "Ali"}, NOW) is None


# --- in the bot ---------------------------------------------------------------------

DOCTOR, DESK, VIEWER = "docSultonbekk", "desk_person", "looks_only"
DOCTOR_CHAT, DESK_CHAT, VIEWER_CHAT = 1, 2, 5


class FakeAPI:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str, Any]] = []
        self.edits: list[tuple[str, Any]] = []
        self.answers: list[str | None] = []

    async def send(self, chat_id: int, text: str, reply_markup: Any = None) -> bool:
        self.sent.append((chat_id, text, reply_markup))
        return True

    async def edit(
        self, chat_id: int, message_id: int, text: str, reply_markup: Any = None
    ) -> bool:
        self.edits.append((text, reply_markup))
        return True

    async def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        self.answers.append(text)


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = isolated_settings(
        doctor_telegram_usernames=DOCTOR,
        doctor_telegram_admins=DESK,
        doctor_telegram_viewers=VIEWER,
    )
    monkeypatch.setattr(dt, "get_settings", lambda: settings)


@pytest.fixture
async def clinic(db_session: AsyncSession, seed: Seed) -> Seed:
    seed.tenant_a.settings = {
        **seed.tenant_a.settings,
        "agent_profile": "sultonbek",
        "work_start": "09:00",
        "work_end": "16:00",
        "slot_minutes": 30,
        "evening_start": "19:00",
        "evening_end": "22:00",
        dt.CHATS_KEY: [DOCTOR_CHAT, DESK_CHAT],
        dt.NOTIFIED_UNTIL_KEY: (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
        dt.LEADS_NOTIFIED_UNTIL_KEY: (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
    seed.a.appointment.status = AppointmentStatus.CANCELLED
    await db_session.commit()
    return seed


def _working_day() -> date:
    day = datetime.now(CLINIC_TIMEZONE).date() + timedelta(days=2)
    return day + timedelta(days=1) if day.weekday() == 6 else day


def _data(markup: Any) -> list[str]:
    return [b["callback_data"] for row in (markup or {}).get("inline_keyboard", []) for b in row]


class Person:
    def __init__(self, db: AsyncSession, seed: Seed, chat: int, username: str) -> None:
        self.db, self.seed, self.api = db, seed, FakeAPI()
        self.sender = {"id": chat, "username": username}

    async def write(self, text: str, **extra: Any) -> tuple[str, list[str]]:
        message = {"chat": {"id": self.sender["id"]}, "from": self.sender, "text": text, **extra}
        await dt.handle_update(self.api, self.db, self.seed.tenant_a, {"message": message})
        return self.api.sent[-1][1], _data(self.api.sent[-1][2])

    async def press(self, data: str) -> tuple[str, list[str]]:
        message = {"chat": {"id": self.sender["id"]}, "message_id": 7, "text": ""}
        query = {"id": "cb", "from": self.sender, "data": data, "message": message}
        await dt.handle_update(self.api, self.db, self.seed.tenant_a, {"callback_query": query})
        return (self.api.edits[-1][0], _data(self.api.edits[-1][1])) if self.api.edits else ("", [])


async def _bookings(db_session: AsyncSession) -> list[Appointment]:
    return list(
        (
            await db_session.execute(
                select(Appointment).where(
                    Appointment.source == "operator",
                    Appointment.status == AppointmentStatus.CONFIRMED,
                )
            )
        ).scalars()
    )


async def test_one_line_then_save(
    db_session: AsyncSession, clinic: Seed, as_tenant: AsTenant
) -> None:
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    day = _working_day()
    text, buttons = await desk.write(f"Ali Valiyev 901234567 {day:%d.%m} 10:00 varikotsele")
    assert "To'g'rimi?" in text and "Ali Valiyev" in text and "Klinikada" in text
    assert buttons[0] == "a:save"
    assert await _bookings(db_session) == []  # shown, not written

    text, buttons = await desk.press("a:save")
    assert "Qabul saqlandi" in text and buttons[0] == f"l:{day}"
    (booking,) = await _bookings(db_session)
    assert booking.patient_name == "Ali Valiyev"
    assert booking.patient_phone == "+998 90 123 45 67"
    assert booking.scheduled_at == datetime.combine(day, time(10), CLINIC_TIMEZONE)
    assert booking.notes == "KLINIKA · varikotsele"

    # A second tap on ✅ writes nothing more.
    text, _buttons = await desk.press("a:save")
    assert "yakunlangan" in text and len(await _bookings(db_session)) == 1

    # The doctor is told; whoever typed it in is not told again.
    api = FakeAPI()
    with as_tenant(clinic.tenant_a.id):
        await dt.announce_new_bookings(api, db_session, clinic.tenant_a)
    assert [chat for chat, _text, _markup in api.sent] == [DOCTOR_CHAT]
    assert "Sabab:</b> varikotsele" in api.sent[0][1]


async def test_what_is_missing_is_asked_one_at_a_time(
    db_session: AsyncSession, clinic: Seed
) -> None:
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    day = _working_day()
    text, _buttons = await desk.write(dt.BTN_ADD)
    assert qb.EXAMPLE in text
    text, _buttons = await desk.write("Ali")
    assert "Telefon raqamini" in text
    text, buttons = await desk.write("901234567")
    assert "Qaysi <b>kun</b>" in text and f"a:d:{day}" in buttons
    text, buttons = await desk.press(f"a:d:{day}")
    assert "a:t:0900" in buttons and "a:t:1530" in buttons and "a:t:1600" not in buttons
    text, buttons = await desk.press("a:t:1030")
    assert "10:30" in text and buttons[:2] == ["a:save", "a:v:1"]
    text, buttons = await desk.press("a:v:1")
    assert "Onlayn" in text and "a:v:0" in buttons
    await desk.press("a:save")
    (booking,) = await _bookings(db_session)
    assert booking.notes == "ONLAYN"


async def test_a_taken_time_offers_the_free_ones(db_session: AsyncSession, clinic: Seed) -> None:
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    day = _working_day()
    await desk.write(f"Ali 901234567 {day:%d.%m} 10:00")
    await desk.press("a:save")
    text, buttons = await desk.write(f"Vali 931234567 {day:%d.%m} 10:00")
    assert "Bu vaqt band: 10:00" in text
    assert "a:t:1000" not in buttons and "a:t:1030" in buttons


async def test_two_people_saving_one_time_make_one_booking(
    db_session: AsyncSession, clinic: Seed
) -> None:
    day = _working_day()
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    doctor = Person(db_session, clinic, DOCTOR_CHAT, DOCTOR)
    await desk.write(f"Ali 901234567 {day:%d.%m} 10:00")
    await doctor.write(f"Vali 931234567 {day:%d.%m} 10:00")
    await desk.press("a:save")
    text, _buttons = await doctor.press("a:save")
    assert "band" in text and "Vali" in text
    assert len(await _bookings(db_session)) == 1


async def test_the_evening_is_online_and_a_closed_day_is_refused(
    db_session: AsyncSession, clinic: Seed
) -> None:
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    day = _working_day()
    text, buttons = await desk.write(f"Ali 901234567 {day:%d.%m} 20:15")
    assert "To'g'rimi?" in text and "Onlayn" in text and "a:v:0" not in buttons
    await desk.press("a:x")

    clinic.tenant_a.settings = {**clinic.tenant_a.settings, DAYS_OFF_KEY: [day.isoformat()]}
    await db_session.commit()
    text, buttons = await desk.write(f"Ali 901234567 {day:%d.%m} 10:00")
    assert "yopilgan" in text and f"a:d:{day}" not in buttons
    assert await _bookings(db_session) == []


async def test_a_shared_contact_is_a_name_and_a_number(
    db_session: AsyncSession, clinic: Seed
) -> None:
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    contact = {"phone_number": "998901234567", "first_name": "Ali", "last_name": "Valiyev"}
    text, _buttons = await desk.write("", contact=contact)
    assert "Ali Valiyev" in text and "+998 90 123 45 67" in text and "Qaysi <b>kun</b>" in text


async def test_another_button_ends_the_draft_and_words_alone_start_none(
    db_session: AsyncSession, clinic: Seed
) -> None:
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    await desk.write(dt.BTN_ADD)
    await desk.write(dt.BTN_TODAY)
    text, _buttons = await desk.write("rahmat")
    assert "Doktor paneli" in text


async def test_who_may_do_what(db_session: AsyncSession, clinic: Seed, as_tenant: AsTenant) -> None:
    viewer = Person(db_session, clinic, VIEWER_CHAT, VIEWER)
    text, _buttons = await viewer.write("Ali 901234567 ertaga 10:00")
    assert "Doktor paneli" in text
    await viewer.press("a:save")
    assert viewer.api.answers[-1] == dt._DESK_ONLY_ANSWER

    # The desk runs bookings and payments; the doctor's day is the doctor's.
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    await desk.press(f"O:{_working_day()}")
    assert desk.api.answers[-1] == dt._DOCTOR_ONLY_ANSWER
    text, buttons = await desk.write(dt.BTN_NEXT)
    assert not any(b.startswith(("o:", "p:")) for b in buttons)


async def _unpaid(db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, at: datetime) -> str:
    with as_tenant(seed.tenant_a.id):
        appointment = await AppointmentRepository(db_session).create(
            user_id=seed.a.user.id,
            conversation_id=seed.a.conversation.id,
            scheduled_at=at,
            status=AppointmentStatus.SCHEDULED,
            source="instagram",
            patient_name="Murod",
            doctor_name="Dr",
        )
        await db_session.commit()
    return appointment.id.hex[:12]


async def test_an_unchecked_payment_is_found_from_its_day(
    db_session: AsyncSession, clinic: Seed, as_tenant: AsTenant
) -> None:
    day = _working_day()
    key = await _unpaid(
        db_session, clinic, as_tenant, datetime.combine(day, time(11), CLINIC_TIMEZONE)
    )
    desk = Person(db_session, clinic, DESK_CHAT, DESK)
    _text, buttons = await desk.press(f"l:{day}")
    assert buttons[0] == f"b:{key}"
    _text, buttons = await desk.press(f"b:{key}")
    assert buttons[:2] == [f"y:{key}", f"n:{key}"]
    viewer = Person(db_session, clinic, VIEWER_CHAT, VIEWER)
    _text, buttons = await viewer.press(f"l:{day}")
    assert f"b:{key}" not in buttons


async def test_tomorrow_comes_once_in_the_evening_and_only_with_patients(
    db_session: AsyncSession, clinic: Seed, as_tenant: AsTenant
) -> None:
    day = _working_day()
    evening = datetime.combine(day - timedelta(days=1), time(19, 30), CLINIC_TIMEZONE)
    api = FakeAPI()
    with as_tenant(clinic.tenant_a.id):
        await dt.evening_summary(api, db_session, clinic.tenant_a, [1], evening)
    assert api.sent == []
    await _unpaid(db_session, clinic, as_tenant, datetime.combine(day, time(11), CLINIC_TIMEZONE))
    with as_tenant(clinic.tenant_a.id):
        for moment in (evening - timedelta(hours=2), evening, evening + timedelta(minutes=5)):
            await dt.evening_summary(api, db_session, clinic.tenant_a, [1], moment)
    assert len(api.sent) == 1
    text = api.sent[0][1]
    assert "Ertaga 1 ta qabul" in text and "11:00 — Murod" in text
    assert "tekshirilmagan: <b>1 ta" in text
