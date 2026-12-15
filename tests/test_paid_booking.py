"""A paid booking, end to end: the agent marks the time the patient paid for,
it is written to the appointment book, the doctor's Telegram bot shows it
with ✅ / ❌, and ✅ tells the patient they are booked.

The owner, 2026-12-15: "qabulga yozilgan bemorlar Telegram botga kelib
turishi kerak". Until now the assistant's paid bookings were only a call-back
number, and the appointment book stayed empty.
"""

import json
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, time, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.doctor_telegram as dt
from app.models.appointment import Appointment, AppointmentStatus
from app.models.message import Message, MessageSender
from app.repositories.appointment import AppointmentRepository
from app.services import booking_notice, callbacks, reminders
from app.services.agent.model import Answer, parse
from app.services.agent.pipeline import render
from app.services.appointment import (
    CLINIC_TIMEZONE,
    DAYS_OFF_KEY,
    Schedule,
    is_within_working_hours,
    schedule_from,
)
from app.services.booking import (
    AGREED_DAY_OFF,
    AGREED_OFF_HOURS,
    AGREED_PAST,
    AGREED_TAKEN,
    extract,
    settle_agreed,
)
from app.services.doctor_template import TemplateError, _schedule_settings
from tests.conftest import Seed, isolated_settings

AsTenant = Callable[[uuid.UUID], AbstractContextManager[None]]

SULTONBEK_WEEK = {
    "work_start": "09:00",
    "work_end": "16:00",
    "slot_minutes": 30,
    "evening_start": "19:00",
    "evening_end": "22:00",
}


def _next(weekday: int, hour: int, minute: int = 0) -> datetime:
    """The next such weekday (0 = Monday), at least two days ahead, local."""
    day = datetime.now(CLINIC_TIMEZONE).date() + timedelta(days=2)
    while day.weekday() != weekday:
        day += timedelta(days=1)
    return datetime.combine(day, time(hour, minute), CLINIC_TIMEZONE)


# --- the evening window ----------------------------------------------------------


def test_the_evening_window_is_read_from_the_settings() -> None:
    week = schedule_from(SULTONBEK_WEEK)
    assert week.evening_start == time(19, 0) and week.evening_end == time(22, 0)
    assert week.work_end == time(16, 0) and week.slot_minutes == 30


def test_an_evening_time_is_bookable_at_any_minute_but_never_on_sunday() -> None:
    week = schedule_from(SULTONBEK_WEEK)
    assert is_within_working_hours(_next(1, 20, 15), week)
    assert is_within_working_hours(_next(1, 19, 0), week)
    assert not is_within_working_hours(_next(1, 22, 0), week)
    assert not is_within_working_hours(_next(6, 20, 0), week)
    # The day's grid is unchanged: 30 minutes from 09:00, closed at 16:00.
    assert is_within_working_hours(_next(1, 15, 30), week)
    assert not is_within_working_hours(_next(1, 10, 15), week)
    assert not is_within_working_hours(_next(1, 16, 30), week)


def test_without_an_evening_the_evening_is_closed() -> None:
    assert not is_within_working_hours(_next(1, 20, 0), Schedule())
    assert schedule_from({"evening_start": "22:00", "evening_end": "19:00"}).evening_start is None


def test_the_template_turns_the_evening_hours_into_the_window() -> None:
    settings = _schedule_settings({"EVENING_HOURS": "19:00–22:00"})
    assert settings == {"evening_start": "19:00", "evening_end": "22:00"}
    with pytest.raises(TemplateError):
        _schedule_settings({"EVENING_HOURS": "kechqurun"})
    with pytest.raises(TemplateError):
        _schedule_settings({"EVENING_HOURS": "22:00–19:00"})


# --- the agent marks the paid time ------------------------------------------------


def _model_answer(lead: dict[str, str], name: str | None = "Murod") -> str:
    return json.dumps(
        {
            "messages": ["Rahmat, Murod. Chek tekshirilgach siz ertaga 10:00 ga yozilasiz."],
            "cards": [],
            "lead": lead,
            "known": {"name": name, "place": "Toshkent", "visit": "clinic"},
            "handoff": False,
        }
    )


def test_the_paid_time_is_kept_and_a_spoken_time_is_not() -> None:
    lead = {"phone": "+998901234567", "note": "x", "when": "ertaga 10:00"}
    with_at = parse(_model_answer({**lead, "at": "2026-12-16T10:00"}))
    assert with_at is not None and with_at.lead is not None
    assert with_at.lead["at"] == "2026-12-16T10:00"
    spoken = parse(_model_answer({**lead, "at": "ertaga 10:00"}))
    assert spoken is not None and spoken.lead is not None and "at" not in spoken.lead


def test_the_paid_time_is_rendered_as_a_booking_and_a_fallback_call() -> None:
    answer = Answer(
        messages=["Rahmat."],
        lead={
            "phone": "+998901234567",
            "note": "KLINIKA ertaga 10:00, 50% to'landi - ereksiya",
            "when": "ertaga 10:00",
            "at": "2026-12-16T10:00",
        },
        known={"name": "Murod", "place": None, "visit": "clinic"},
    )
    text = render(answer, images=[], clinic_phone_numbers=None)
    assert "[[BOOK:2026-12-16T10:00|Murod|+998901234567|KLINIKA" in text
    assert "[[CALLBACK:+998901234567|" in text
    cleaned, slot, name = extract(text)
    assert slot == datetime(2026, 12, 16, 10, 0, tzinfo=CLINIC_TIMEZONE)
    assert name == "Murod" and "[[BOOK" not in cleaned


def test_a_booking_without_a_name_still_has_its_shape() -> None:
    answer = Answer(
        messages=["Rahmat."],
        lead={"phone": "+998901234567", "note": "n", "when": "", "at": "2026-12-16T10:00"},
        known=None,
    )
    _cleaned, slot, name = extract(render(answer, images=[], clinic_phone_numbers=None))
    assert slot is not None and name is None


def test_a_lead_without_a_time_books_nothing() -> None:
    answer = Answer(messages=["Rahmat."], lead={"phone": "+998901234567", "note": "n", "when": ""})
    text = render(answer, images=[], clinic_phone_numbers=None)
    assert "[[BOOK" not in text and "[[CALLBACK:" in text


def test_the_call_request_says_why_it_is_not_a_booking() -> None:
    reply = "Rahmat. [[CALLBACK:+998901234567|KLINIKA ertaga 10:00|ertaga 10:00]]"
    warned = callbacks.with_warning(reply, "⚠️ Qabul yozilmadi: bu vaqt band")
    _text, request = callbacks.extract(warned)
    assert request is not None
    assert request.reason == "⚠️ Qabul yozilmadi: bu vaqt band -- KLINIKA ertaga 10:00"
    assert request.when == "ertaga 10:00"
    assert callbacks.with_warning("no marker", "w") == "no marker"


# --- written to the appointment book ------------------------------------------------


async def _sultonbek(db_session: AsyncSession, seed: Seed) -> None:
    seed.tenant_a.settings = {
        **seed.tenant_a.settings,
        **SULTONBEK_WEEK,
        "agent_profile": "sultonbek",
    }
    seed.a.appointment.status = AppointmentStatus.CANCELLED
    await db_session.commit()


def _marker(at: datetime, name: str = "Murod") -> str:
    return (
        f"Rahmat. [[BOOK:{at:%Y-%m-%dT%H:%M}|{name}|+998901234567|KLINIKA, 50% to'landi - "
        "ereksiya]] [[CALLBACK:+998901234567|KLINIKA]]"
    )


async def _settle(
    db_session: AsyncSession, seed: Seed, reply: str, conversation_id: uuid.UUID | None = None
) -> tuple[str, Appointment | None, str | None]:
    return await settle_agreed(
        AppointmentRepository(db_session),
        reply,
        user_id=seed.a.user.id,
        conversation_id=conversation_id or seed.a.conversation.id,
        source="instagram",
    )


async def test_the_paid_time_is_booked_and_held(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _sultonbek(db_session, seed)
    at = _next(1, 10, 0)
    with as_tenant(seed.tenant_a.id):
        text, appointment, problem = await _settle(db_session, seed, _marker(at))
    assert problem is None and appointment is not None
    assert appointment.status == AppointmentStatus.SCHEDULED
    assert appointment.scheduled_at == at.astimezone(UTC)
    assert appointment.patient_name == "Murod"
    assert appointment.patient_phone == "+998901234567"
    assert "50% to'landi" in (appointment.notes or "")
    assert "[[BOOK" not in text and "[[CALLBACK:" in text

    # The same marker a turn later is the same booking, not a second one.
    with as_tenant(seed.tenant_a.id):
        _text, again, problem = await _settle(db_session, seed, _marker(at))
    assert problem is None and again is not None and again.id == appointment.id


async def test_an_evening_online_time_is_booked(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _sultonbek(db_session, seed)
    with as_tenant(seed.tenant_a.id):
        _text, appointment, problem = await _settle(
            db_session, seed, _marker(_next(2, 20, 15)).replace("KLINIKA, ", "")
        )
    assert problem is None and appointment is not None
    assert (appointment.notes or "").startswith("ONLAYN")


async def test_a_time_that_cannot_be_booked_says_why_and_books_nothing(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _sultonbek(db_session, seed)
    yesterday = datetime.now(CLINIC_TIMEZONE) - timedelta(days=1)
    with as_tenant(seed.tenant_a.id):
        past = await _settle(db_session, seed, _marker(yesterday.replace(hour=10, minute=0)))
        off_grid = await _settle(db_session, seed, _marker(_next(1, 10, 15)))
        sunday = await _settle(db_session, seed, _marker(_next(6, 10, 0)))
    assert past[1:] == (None, AGREED_PAST)
    assert off_grid[1:] == (None, AGREED_OFF_HOURS)
    assert sunday[1:] == (None, AGREED_OFF_HOURS)
    # Nothing is added to what the patient reads; the call request stays.
    for text, _appointment, _problem in (past, off_grid, sunday):
        assert "Kechirasiz" not in text and "[[BOOK" not in text and "[[CALLBACK:" in text

    seed.tenant_a.settings = {
        **seed.tenant_a.settings,
        DAYS_OFF_KEY: [f"{_next(3, 10):%Y-%m-%d}"],
    }
    await db_session.commit()
    with as_tenant(seed.tenant_a.id):
        closed = await _settle(db_session, seed, _marker(_next(3, 10, 0)))
    assert closed[1:] == (None, AGREED_DAY_OFF)


async def test_a_time_another_patient_holds_is_not_taken_from_them(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _sultonbek(db_session, seed)
    at = _next(4, 11, 0)
    with as_tenant(seed.tenant_a.id):
        _t, first, _p = await _settle(db_session, seed, _marker(at))
        assert first is not None
        # The time now belongs to somebody else's conversation.
        first.conversation_id = None
        await db_session.flush()
        text, second, problem = await _settle(db_session, seed, _marker(at, "Ali"))
    assert second is None and problem == AGREED_TAKEN
    assert "Kechirasiz" not in text


# --- what the patient is told ---------------------------------------------------------


def test_the_confirmation_is_in_the_patients_alphabet() -> None:
    at = datetime(2026, 12, 16, 10, 0, tzinfo=CLINIC_TIMEZONE)  # a Wednesday
    latin = booking_notice.paid_confirmation("Sultonbek", at, "uz-latn", online=False)
    assert latin == (
        "To'lovingiz tasdiqlandi ✅\n"
        "Siz 16-dekabr, chorshanba kuni soat 10:00 ga doktor Sultonbek qabuliga yozildingiz. "
        "Qabuldan 1–2 soat oldin administratorimiz qo'ng'iroq qilib tasdiqlaydi."
    )
    cyrillic = booking_notice.paid_confirmation("Sultonbek", at, "uz-cyrl", online=True)
    assert "16-декабрь, чоршанба" in cyrillic and "доктор Султонбек онлайн консультациясига" in (
        cyrillic
    )
    russian = booking_notice.paid_confirmation("Sultonbek", at, "ru", online=False)
    assert "приём, доктор Султонбек — среда, 16 декабря, в 10:00" in russian
    assert booking_notice.paid_confirmation(None, at, "en", online=False).startswith("To'lov")


def test_online_is_read_from_the_assistants_note() -> None:
    assert booking_notice.is_online("ONLAYN KONSULTATSIYA ertaga 09:00")
    assert booking_notice.is_online("онлайн")
    assert not booking_notice.is_online("KLINIKA ertaga 09:00")
    assert not booking_notice.is_online(None)


def test_where_the_visit_is_comes_from_what_the_patient_chose() -> None:
    """Live, 2026-12-14: "SPORT KONSULTATSIYA ertaga 09:00, 50% to'landi" said
    neither, and a card must not guess the clinic."""
    note = "SPORT KONSULTATSIYA ertaga 09:00, 50% to'landi"
    assert not booking_notice.says_where(note)
    assert booking_notice.with_place(note, online=True) == f"ONLAYN · {note}"
    assert booking_notice.with_place("KLINIKA ertaga", online=True) == "KLINIKA ertaga"
    assert "aniqlang" in dt._visit_line(Appointment(notes=note))
    lead = {"phone": "+998901234567", "note": note, "when": "", "at": "2026-12-16T09:00"}
    answer = Answer(messages=["Rahmat."], lead=lead, known={"name": "Ali", "visit": "online"})
    assert "|ONLAYN · SPORT" in render(answer, images=[], clinic_phone_numbers=None)


# --- the doctor's Telegram bot ----------------------------------------------------------

DOCTOR = "docSultonbekk"
VIEWER = "Abdumajidovna_D"


class FakeAPI:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str, Any]] = []
        self.edits: list[tuple[int, int, str, Any]] = []
        self.answers: list[tuple[str, str | None]] = []

    async def send(self, chat_id: int, text: str, reply_markup: Any = None) -> bool:
        self.sent.append((chat_id, text, reply_markup))
        return True

    async def edit(
        self, chat_id: int, message_id: int, text: str, reply_markup: Any = None
    ) -> bool:
        self.edits.append((chat_id, message_id, text, reply_markup))
        return True

    async def answer_callback(self, callback_id: str, text: str | None = None) -> None:
        self.answers.append((callback_id, text))


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    settings = isolated_settings(
        doctor_telegram_usernames=DOCTOR,
        doctor_telegram_viewers=VIEWER,
        doctor_name="Sultonbek",
    )
    monkeypatch.setattr(dt, "get_settings", lambda: settings)
    texts: list[str] = []

    async def delivered(*args: Any, **kwargs: Any) -> str:
        texts.append(kwargs["text"])
        return "instagram"

    monkeypatch.setattr(dt, "send_reply", delivered)
    return texts


def _press(user_id: int, username: str, data: str) -> dict[str, Any]:
    return {
        "callback_query": {
            "id": "cb",
            "from": {"id": user_id, "username": username},
            "data": data,
            "message": {"chat": {"id": user_id}, "message_id": 7, "text": ""},
        }
    }


def _buttons(markup: dict[str, Any] | None) -> list[str]:
    return [b["callback_data"] for row in (markup or {}).get("inline_keyboard", []) for b in row]


async def _paid(db_session: AsyncSession, seed: Seed, as_tenant: AsTenant) -> Appointment:
    await _sultonbek(db_session, seed)
    seed.tenant_a.settings = {
        **seed.tenant_a.settings,
        dt.CHATS_KEY: [1],
        dt.NOTIFIED_UNTIL_KEY: (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
        # The seed's own lead is old news.
        dt.LEADS_NOTIFIED_UNTIL_KEY: (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    }
    await db_session.commit()
    with as_tenant(seed.tenant_a.id):
        _text, appointment, problem = await _settle(db_session, seed, _marker(_next(1, 10, 0)))
        await db_session.commit()
    assert appointment is not None and problem is None
    return appointment


async def test_a_paid_booking_arrives_with_the_payment_buttons(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    api = FakeAPI()
    with as_tenant(seed.tenant_a.id):
        await dt.announce_new_bookings(api, db_session, seed.tenant_a)
    assert len(api.sent) == 1
    _chat, text, markup = api.sent[0]
    assert "to'lovni tekshiring" in text and "Murod" in text and "🏥 Klinikada" in text
    key = appointment.id.hex[:12]
    assert _buttons(markup)[:2] == [f"y:{key}", f"n:{key}"]


async def test_paid_confirms_the_booking_and_tells_the_patient(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    api = FakeAPI()
    key = appointment.id.hex[:12]
    await dt.handle_update(api, db_session, seed.tenant_a, _press(1, DOCTOR, f"y:{key}"))

    await db_session.refresh(appointment)
    assert appointment.status == AppointmentStatus.CONFIRMED
    assert len(told) == 1 and told[0].startswith("To'lovingiz tasdiqlandi")
    card = api.edits[-1][2]
    assert "Qabul tasdiqlandi" in card and f"@{DOCTOR}" in card and "Bemorga yozildi" in card
    kept = (
        await db_session.execute(
            select(Message).where(
                Message.conversation_id == seed.a.conversation.id,
                Message.sender == MessageSender.BOT,
            )
        )
    ).scalars()
    assert any((m.content or "").startswith("To'lovingiz tasdiqlandi") for m in kept)

    # A second press -- the other phone -- changes nothing.
    await dt.handle_update(api, db_session, seed.tenant_a, _press(1, DOCTOR, f"y:{key}"))
    assert api.answers[-1] == ("cb", "Bu qabul allaqachon tasdiqlangan")
    assert len(told) == 1


async def test_a_patient_out_of_reach_is_a_call_to_make(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)

    async def window_closed(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(dt, "send_reply", window_closed)
    api = FakeAPI()
    await dt.handle_update(
        api, db_session, seed.tenant_a, _press(1, DOCTOR, f"y:{appointment.id.hex[:12]}")
    )
    card = api.edits[-1][2]
    assert "Bemorga yozib bo'lmadi" in card and "+998901234567" in card


async def test_not_paid_asks_once_then_frees_the_time_without_messaging_the_patient(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    key = appointment.id.hex[:12]
    api = FakeAPI()
    await dt.handle_update(api, db_session, seed.tenant_a, _press(1, DOCTOR, f"n:{key}"))
    await db_session.refresh(appointment)
    assert appointment.status == AppointmentStatus.SCHEDULED
    assert _buttons(api.edits[-1][3]) == [f"N:{key}", f"b:{key}"]

    await dt.handle_update(api, db_session, seed.tenant_a, _press(1, DOCTOR, f"b:{key}"))
    assert _buttons(api.edits[-1][3])[:2] == [f"y:{key}", f"n:{key}"]

    await dt.handle_update(api, db_session, seed.tenant_a, _press(1, DOCTOR, f"N:{key}"))
    await db_session.refresh(appointment)
    assert appointment.status == AppointmentStatus.CANCELLED
    assert dt.UNPAID_NOTE in (appointment.notes or "")
    assert told == []
    assert "to'lov kelmadi" in api.edits[-1][2]

    # Its cancellation is not announced again: the card already says it.
    with as_tenant(seed.tenant_a.id):
        await dt.announce_new_bookings(api, db_session, seed.tenant_a)
    assert not any("Qabul bekor qilindi</b>" in text for _c, text, _m in api.sent)


async def test_the_viewer_cannot_confirm_a_payment(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    api = FakeAPI()
    await dt.handle_update(
        api, db_session, seed.tenant_a, _press(5, VIEWER, f"y:{appointment.id.hex[:12]}")
    )
    await db_session.refresh(appointment)
    assert appointment.status == AppointmentStatus.SCHEDULED
    assert api.answers[-1] == ("cb", dt._DESK_ONLY_ANSWER)
    assert told == []


async def test_a_clinic_without_prepayment_gets_the_plain_notice(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    await _paid(db_session, seed, as_tenant)
    settings = dict(seed.tenant_a.settings)
    settings.pop("agent_profile")
    seed.tenant_a.settings = settings
    await db_session.commit()
    api = FakeAPI()
    with as_tenant(seed.tenant_a.id):
        await dt.announce_new_bookings(api, db_session, seed.tenant_a)
    _chat, text, markup = api.sent[0]
    assert "🆕 <b>Yangi qabul</b>" in text
    assert not any(b.startswith("y:") for b in _buttons(markup))


async def test_a_button_naming_no_booking_finds_none(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    with as_tenant(seed.tenant_a.id):
        assert await dt._booking_by_short_id(db_session, seed.tenant_a, "zz' or 1=1") is None
        assert await dt._booking_by_short_id(db_session, seed.tenant_a, "0" * 12) is None
        found = await dt._booking_by_short_id(
            db_session, seed.tenant_a, seed.a.appointment.id.hex[:12]
        )
    assert found is not None and found.appointment.id == seed.a.appointment.id


# --- what else a booking sets in motion ---------------------------------------------------


async def _remind(db_session: AsyncSession, now: datetime | None = None) -> list[str]:
    """The reminders one pass sends, by their text."""
    texts: list[str] = []

    async def delivered(*args: Any, **kwargs: Any) -> str:
        texts.append(kwargs["text"])
        return "instagram"

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(reminders, "send_reply", delivered)
        await reminders.send_due_reminders(db_session, now=now)
    return texts


async def test_an_unpaid_booking_is_not_reminded_and_a_confirmed_one_not_twice(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    """The patient was told "chek tekshirilgach yozilasiz": no "ertaga
    qabulga yozilgansiz" before the payment is confirmed, nor straight after
    the confirmation that already says the day and time."""
    appointment = await _paid(db_session, seed, as_tenant)
    day_before = appointment.scheduled_at - timedelta(hours=20)
    assert await _remind(db_session, day_before) == []

    api = FakeAPI()
    key = appointment.id.hex[:12]
    await dt.handle_update(api, db_session, seed.tenant_a, _press(1, DOCTOR, f"y:{key}"))
    await db_session.refresh(appointment)
    # Confirmed days ahead, the day-before reminder is still to come.
    assert not appointment.reminder_24h_sent
    reminders.mark_told(appointment, day_before)
    assert appointment.reminder_24h_sent and not appointment.reminder_2h_sent
    await db_session.commit()
    assert await _remind(db_session, day_before) == []
    later = await _remind(db_session, appointment.scheduled_at - timedelta(minutes=90))
    assert len(later) == 1 and "bugun soat 10:00" in later[0]


async def test_a_visit_today_is_never_called_tomorrow(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    appointment.status = AppointmentStatus.CONFIRMED
    appointment.scheduled_at = _next(1, 15, 0).astimezone(UTC)
    await db_session.commit()
    assert await _remind(db_session, appointment.scheduled_at - timedelta(hours=5)) == []
    await db_session.refresh(appointment)
    assert appointment.reminder_24h_sent and not appointment.reminder_2h_sent


async def test_a_patient_who_comes_back_gets_a_new_booking(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    """Last month's visit, never closed by anybody, is not moved to the new
    time: it would lose its history and arrive without the payment buttons."""
    await _sultonbek(db_session, seed)
    seed.a.appointment.status = AppointmentStatus.SCHEDULED
    seed.a.appointment.scheduled_at = datetime.now(UTC) - timedelta(days=30)
    await db_session.commit()
    with as_tenant(seed.tenant_a.id):
        _text, appointment, problem = await _settle(db_session, seed, _marker(_next(1, 10, 0)))
    assert problem is None and appointment is not None
    assert appointment.id != seed.a.appointment.id


async def test_a_brother_booked_from_the_same_chat_is_a_second_booking(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _sultonbek(db_session, seed)
    with as_tenant(seed.tenant_a.id):
        _t, murod, _p = await _settle(db_session, seed, _marker(_next(1, 12, 0)))
        _t, ali, _p = await _settle(db_session, seed, _marker(_next(1, 12, 30), "Ali"))
        # Murod, in the other alphabet, moving his own time moves his own.
        _t, moved, _p = await _settle(db_session, seed, _marker(_next(1, 14, 0), "Мурод"))
    assert murod is not None and ali is not None and moved is not None
    assert ali.id != murod.id and moved.id == murod.id
    assert ali.scheduled_at == _next(1, 12, 30).astimezone(UTC)
    assert moved.scheduled_at == _next(1, 14, 0).astimezone(UTC)


async def test_the_card_says_whether_a_receipt_came(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    today = datetime.now(CLINIC_TIMEZONE).date()
    with as_tenant(seed.tenant_a.id):
        booking = dt.Booking(appointment, seed.a.user)
        text, _markup = await dt._payment_card(db_session, booking, today)
        assert "chek rasmi kelmagan" in text
        db_session.add(
            Message(
                conversation_id=seed.a.conversation.id,
                channel="instagram",
                sender=MessageSender.PATIENT,
                content="📷 Rasm yubordi",
            )
        )
        await db_session.flush()
        text, _markup = await dt._payment_card(db_session, booking, today)
    assert "chek keldi, tekshiring" in text


async def test_a_moved_unpaid_booking_comes_with_the_buttons_again(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    api = FakeAPI()
    with as_tenant(seed.tenant_a.id):
        await dt.announce_new_bookings(api, db_session, seed.tenant_a)
        appointment.scheduled_at = _next(1, 11, 0).astimezone(UTC)
        appointment.created_at = datetime.now(UTC) - timedelta(hours=1)
        appointment.updated_at = datetime.now(UTC) + timedelta(seconds=5)
        await db_session.commit()
        await dt.announce_new_bookings(api, db_session, seed.tenant_a)
    _chat, text, markup = api.sent[-1]
    assert len(api.sent) == 2 and "vaqti o'zgardi" in text and "11:00" in text
    assert _buttons(markup)[0] == f"y:{appointment.id.hex[:12]}"


async def test_confirming_after_the_hour_does_not_message_the_patient(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    appointment.scheduled_at = datetime.now(UTC) - timedelta(hours=1)
    await db_session.commit()
    api = FakeAPI()
    await dt.handle_update(
        api, db_session, seed.tenant_a, _press(1, DOCTOR, f"y:{appointment.id.hex[:12]}")
    )
    await db_session.refresh(appointment)
    assert appointment.status == AppointmentStatus.CONFIRMED and told == []
    assert "o'tib ketgan" in api.edits[-1][2]
