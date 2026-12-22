"""The owner, 2026-12-15: the operator looks at the receipt on the dashboard
and confirms the payment there; the patient is booked and told, the doctor
hears of it on Telegram; and a photo sent after the payment reaches Telegram."""

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.doctor_telegram as dt
from app.api.admin.deps import CSRF_HEADER
from app.core.db import get_db_session
from app.core.session import SESSION_COOKIE_NAME, create_session_cookie
from app.main import app
from app.models.appointment import Appointment, AppointmentStatus
from app.models.message import MessageSender
from app.models.patient_media import MediaKind, PatientMedia, PatientMediaStatus
from app.repositories.message import MessageRepository
from app.services import patient_media, payments
from app.services.complaints import patient_words
from app.workers import tasks
from tests.conftest import Seed, isolated_settings
from tests.test_paid_booking import DOCTOR, FakeAPI, _next, _paid, _press, _sultonbek

AsTenant = Callable[[uuid.UUID], AbstractContextManager[None]]


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[httpx.AsyncClient]:
    async def _same_session() -> AsyncSession:
        return db_session

    app.dependency_overrides[get_db_session] = _same_session
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.pop(get_db_session, None)


@pytest.fixture(autouse=True)
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the patient was written; the bot has two chats, 1 and 2."""
    settings = isolated_settings(doctor_telegram_usernames=DOCTOR, doctor_name="Sultonbek")
    monkeypatch.setattr(dt, "get_settings", lambda: settings)
    texts: list[str] = []

    async def delivered(*args: Any, **kwargs: Any) -> str:
        texts.append(kwargs["text"])
        return "instagram"

    monkeypatch.setattr(dt, "send_reply", delivered)
    return texts


async def _operator(client: httpx.AsyncClient, db_session: AsyncSession, seed: Seed) -> None:
    seed.a.operator.role = "operator"
    seed.a.operator.name = "Malika"
    await db_session.commit()
    cookie, csrf = create_session_cookie(seed.a.operator.id, seed.a.operator.password_hash)
    client.cookies.set(SESSION_COOKIE_NAME, cookie)
    client.headers[CSRF_HEADER] = csrf


async def _photos(db_session: AsyncSession, seed: Seed) -> tuple[PatientMedia, PatientMedia]:
    """A photo of the complaint, the card, then the receipt."""
    now = datetime.now(UTC)
    complaint, receipt = (
        PatientMedia(
            tenant_id=seed.tenant_a.id,
            user_id=seed.a.user.id,
            conversation_id=seed.a.conversation.id,
            kind=MediaKind.IMAGE,
            source_url="https://example.test/photo",
            created_at=now - timedelta(minutes=minutes),
        )
        for minutes in (30, 10)
    )
    db_session.add_all([complaint, receipt])
    card = await MessageRepository(db_session).create(
        conversation_id=seed.a.conversation.id,
        sender=MessageSender.BOT,
        content="Karta: 8600 0000 0000 0000",
        channel="instagram",
    )
    card.created_at = now - timedelta(minutes=20)
    await db_session.commit()
    return complaint, receipt


async def _two_chats(db_session: AsyncSession, seed: Seed) -> None:
    seed.tenant_a.settings = {**seed.tenant_a.settings, dt.CHATS_KEY: [1, 2]}
    await db_session.commit()


async def _announce(db_session: AsyncSession, seed: Seed, as_tenant: AsTenant) -> FakeAPI:
    api = FakeAPI()
    await db_session.refresh(seed.tenant_a)
    with as_tenant(seed.tenant_a.id):
        await dt.announce_new_bookings(api, db_session, seed.tenant_a)  # type: ignore[arg-type]
    return api


# --- on the dashboard -------------------------------------------------------------


async def test_the_operator_confirms_the_receipt_and_everybody_is_told_once(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    await _two_chats(db_session, seed)
    with as_tenant(seed.tenant_a.id):
        complaint, receipt = await _photos(db_session, seed)
    first = await _announce(db_session, seed, as_tenant)
    assert [chat for chat, text, _m in first.sent if "to'lovni tekshiring" in text] == [1, 2]

    await _operator(client, db_session, seed)
    (card,) = (await client.get("/api/admin/media?receipts=true")).json()
    assert card["visit"]["id"] == str(appointment.id) and card["visit"]["awaits_payment"] is True
    day = appointment.scheduled_at.astimezone(dt.CLINIC_TIMEZONE).date()
    (row,) = (await client.get(f"/api/admin/appointments?date={day}")).json()
    assert row["awaits_payment"] is True

    answer = await client.post(f"/api/admin/appointments/{appointment.id}/confirm")
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "confirmed" and answer.json()["patient_told"] is True
    assert len(told) == 1 and told[0].startswith("To'lovingiz tasdiqlandi")

    # The doctor, on Telegram -- and not a second time at the next look.
    said = await _announce(db_session, seed, as_tenant)
    assert [chat for chat, _t, _m in said.sent] == [1, 2]
    assert "Qabul tasdiqlandi" in said.sent[0][1] and "Malika" in said.sent[0][1]
    assert "Bemorga yozildi" in said.sent[0][1]
    assert (await _announce(db_session, seed, as_tenant)).sent == []

    # The receipt needs no more looking at; the photo of the complaint does.
    await db_session.refresh(receipt)
    await db_session.refresh(complaint)
    assert (receipt.status, complaint.status) == (
        PatientMediaStatus.PAID,
        PatientMediaStatus.NEW,
    )
    (card,) = (await client.get("/api/admin/media?receipts=true")).json()
    assert card["visit"]["awaits_payment"] is False


async def test_two_people_on_one_receipt_write_to_the_patient_once(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    booking = dt.Booking(appointment, seed.a.user)
    settings = dt.get_settings()
    with as_tenant(seed.tenant_a.id):
        assert await dt.settle_payment(db_session, booking, settings, "Malika") is not None
        assert await dt.settle_payment(db_session, booking, settings, "@vali") is None
    assert len(told) == 1 and payments.times_confirmed(appointment) == 1


async def test_a_cancelled_booking_is_not_brought_back_by_an_old_page(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    appointment.status = AppointmentStatus.CANCELLED
    await _operator(client, db_session, seed)
    answer = await client.post(f"/api/admin/appointments/{appointment.id}/confirm")
    assert answer.status_code == 409 and told == []


async def test_a_receipt_without_a_booking_is_booked_by_whoever_checks_it(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
) -> None:
    """The time was taken, or none was agreed: the assistant wrote no booking."""
    await _sultonbek(db_session, seed)
    old = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    later = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    seed.tenant_a.settings = {
        **seed.tenant_a.settings,
        dt.CHATS_KEY: [1],
        dt.NOTIFIED_UNTIL_KEY: old,
        dt.LEADS_NOTIFIED_UNTIL_KEY: later,
    }
    with as_tenant(seed.tenant_a.id):
        await _photos(db_session, seed)
    await _operator(client, db_session, seed)
    (card,) = (await client.get("/api/admin/media?receipts=true")).json()
    assert card["visit"] is None

    answer = await client.post(
        "/api/admin/appointments",
        json={
            "scheduled_at": _next(1, 20, 0).isoformat(),
            "patient_name": "Azizbek",
            "patient_phone": "+998901234567",
            "conversation_id": card["conversation_id"],
            "online": False,
            "paid": True,
        },
    )
    assert answer.status_code == 201, answer.text
    assert answer.json()["status"] == "confirmed" and answer.json()["patient_told"] is True
    # Eight in the evening is online only, whatever was picked.
    assert len(told) == 1 and "onlayn konsultatsiyasiga" in told[0]
    said = await _announce(db_session, seed, as_tenant)
    assert len(said.sent) == 1
    assert "Qabul tasdiqlandi" in said.sent[0][1] and "Azizbek" in said.sent[0][1]
    (card,) = (await client.get("/api/admin/media?receipts=true")).json()
    assert card["visit"]["patient_name"] == "Azizbek" and card["unseen"] == 0


async def test_another_clinics_conversation_cannot_be_booked_from(
    client: httpx.AsyncClient, db_session: AsyncSession, seed: Seed, told: list[str]
) -> None:
    await _operator(client, db_session, seed)
    answer = await client.post(
        "/api/admin/appointments",
        json={
            "scheduled_at": _next(1, 10, 0).isoformat(),
            "patient_name": "X",
            "conversation_id": str(seed.b.conversation.id),
            "paid": True,
        },
    )
    assert answer.status_code == 404 and told == []


async def test_last_months_visit_is_not_what_todays_receipt_is_for(
    client: httpx.AsyncClient, db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    appointment.scheduled_at = datetime.now(UTC) - timedelta(days=30)
    with as_tenant(seed.tenant_a.id):
        await _photos(db_session, seed)
    await _operator(client, db_session, seed)
    (card,) = (await client.get("/api/admin/media?receipts=true")).json()
    assert card["visit"] is None


# --- on Telegram ------------------------------------------------------------------


async def test_confirmed_on_one_phone_the_other_is_told(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    await _two_chats(db_session, seed)
    await _announce(db_session, seed, as_tenant)
    api = FakeAPI()
    await dt.handle_update(
        api,  # type: ignore[arg-type]
        db_session,
        seed.tenant_a,
        _press(1, DOCTOR, f"y:{appointment.id.hex[:12]}"),
    )
    assert "Qabul tasdiqlandi" in api.edits[-1][2]
    said = await _announce(db_session, seed, as_tenant)
    assert [chat for chat, _t, _m in said.sent] == [2]
    assert f"@{DOCTOR}" in said.sent[0][1]


async def test_a_confirmed_visit_that_moves_is_moved_not_confirmed_again(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    await _announce(db_session, seed, as_tenant)
    with as_tenant(seed.tenant_a.id):
        booking = dt.Booking(appointment, seed.a.user)
        await dt.settle_payment(db_session, booking, dt.get_settings(), "Malika")
    await _announce(db_session, seed, as_tenant)

    appointment.scheduled_at += timedelta(days=7)
    appointment.updated_at = datetime.now(UTC)
    await db_session.commit()
    (moved,) = (await _announce(db_session, seed, as_tenant)).sent
    assert "Qabul vaqti o'zgardi" in moved[1] and "to'lovni tekshiring" not in moved[1]
    kept = seed.tenant_a.settings[dt.PAID_TOLD_KEY]
    assert list(kept.values()) == [appointment.scheduled_at.isoformat()]

    # Touched again, by a reminder for one: nothing new to say.
    appointment.updated_at = datetime.now(UTC)
    await db_session.commit()
    assert (await _announce(db_session, seed, as_tenant)).sent == []


async def test_after_a_burst_the_confirmations_in_it_are_not_told_one_by_one(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    with as_tenant(seed.tenant_a.id):
        booking = dt.Booking(appointment, seed.a.user)
        await dt.settle_payment(db_session, booking, dt.get_settings(), "Malika")
    with monkeypatch.context() as patch:
        patch.setattr(dt, "CATCH_UP_LIMIT", 0)
        (burst,) = (await _announce(db_session, seed, as_tenant)).sent
    assert "Yangi xabarlar" in burst[1]
    appointment.updated_at = datetime.now(UTC)
    await db_session.commit()
    assert (await _announce(db_session, seed, as_tenant)).sent == []


async def test_the_notice_waits_until_it_is_known_whether_the_patient_was_told(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    await _announce(db_session, seed, as_tenant)
    appointment.status = AppointmentStatus.CONFIRMED
    appointment.notes = payments.noted(appointment.notes, "Malika")
    appointment.updated_at = datetime.now(UTC)
    await db_session.commit()
    assert (await _announce(db_session, seed, as_tenant)).sent == []
    appointment.notes = payments.with_outcome(appointment.notes, payments.UNTOLD)
    appointment.updated_at = datetime.now(UTC)
    await db_session.commit()
    (notice,) = (await _announce(db_session, seed, as_tenant)).sent
    assert "Bemorga yozib bo'lmadi" in notice[1] and "+998901234567" in notice[1]


@pytest.mark.parametrize("by", ["Malika", "Dr. Sultonbek", "@docsultonbekk"])
def test_who_confirmed_is_read_back_and_is_not_the_patients_complaint(by: str) -> None:
    notes = payments.with_outcome(payments.noted("KLINIKA · belim og'riydi", by), payments.TOLD)
    assert payments.confirmed(Appointment(notes=notes)) == payments.Payment(by, payments.TOLD)
    assert patient_words(notes) == "KLINIKA · belim og'riydi"


# --- photos -----------------------------------------------------------------------


def _bot(answers: list[Any], asked: list[str]) -> dt.BotAPI:
    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path.rpartition("/")[2])
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(200, json=answer)

    return dt.BotAPI("1:x", httpx.AsyncClient(transport=httpx.MockTransport(handle)))


async def test_a_dropped_connection_does_not_lose_the_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(dt, "PHOTO_RETRY_SECONDS", (0, 0))
    asked: list[str] = []
    bot = _bot([httpx.ConnectError("x"), {"ok": True}], asked)
    await bot.send_photo(1, b"img", "image/jpeg", "chek")
    assert asked == ["sendPhoto", "sendPhoto"]


async def test_a_picture_telegram_will_not_show_goes_as_a_file() -> None:
    asked: list[str] = []
    bot = _bot([{"ok": False, "description": "PHOTO_INVALID_DIMENSIONS"}, {"ok": True}], asked)
    await bot.send_photo(1, b"img", "image/heic", "chek")
    assert asked == ["sendPhoto", "sendDocument"]


async def test_one_blocked_chat_does_not_cost_the_other_the_photo(
    db_session: AsyncSession, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _two_chats(db_session, seed)
    got: list[int] = []

    class Bot:
        def __init__(self, token: str) -> None: ...

        async def send_photo(self, chat_id: int, *args: Any) -> None:
            if chat_id == 1:
                raise httpx.ConnectError("x")
            got.append(chat_id)

    settings = isolated_settings(doctor_telegram_bot_token="1:x")
    monkeypatch.setattr(dt, "get_settings", lambda: settings)
    monkeypatch.setattr(dt, "BotAPI", Bot)
    photo = PatientMedia(content=b"img", content_type="image/jpeg")
    await dt.notify_patient_media(db_session, seed.tenant_a.id, [photo], "chek")
    assert got == [2]


async def test_a_photo_after_the_payment_says_which_visit_it_is_about(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    captions: list[str] = []

    async def sent(session: Any, tenant_id: Any, media: Any, caption: str, **_: Any) -> None:
        captions.append(caption)

    monkeypatch.setattr(tasks.doctor_telegram, "notify_patient_media", sent)

    async def photo_comes() -> str:
        await tasks._notify_doctor_of_media(
            db_session, seed.tenant_a.id, str(seed.a.user.id), [object()], seed.a.conversation.id
        )
        return captions[-1]

    with as_tenant(seed.tenant_a.id):
        assert "to'lovi hali tekshirilmagan" in await photo_comes()
        booking = dt.Booking(appointment, seed.a.user)
        await dt.settle_payment(db_session, booking, dt.get_settings(), "Malika")
        caption = await photo_comes()
    assert "Qabulga yozilgan bemor rasm yubordi" in caption
    assert "10:00" in caption and "to'lovi tasdiqlangan" in caption
    assert "TO'LOV CHEKI" not in caption


def test_an_ordinary_photo_is_captioned_as_before() -> None:
    assert patient_media.caption(None, 1).startswith("📷 Bemor tomonidan rasm yuborildi")
