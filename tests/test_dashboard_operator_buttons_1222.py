"""The owner, 2026-12-22: every conversation staff have goes back to the bot
with one button, and a receipt no money came for is marked so on the dashboard."""

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.doctor_telegram as dt
from app.models.appointment import AppointmentStatus
from app.models.patient_media import MediaKind, PatientMedia, PatientMediaStatus
from app.services import patient_media, payments
from tests.conftest import Seed
from tests.test_paid_booking import _paid
from tests.test_payment_confirm import _announce, _operator, _photos, _two_chats
from tests.test_payment_confirm import client as client  # noqa: PLC0414 -- fixture
from tests.test_payment_confirm import told as told  # noqa: PLC0414 -- fixture

AsTenant = Callable[[uuid.UUID], AbstractContextManager[None]]
Client = httpx.AsyncClient


async def test_every_conversation_goes_back_to_the_bot_at_once(
    client: Client, db_session: AsyncSession, seed: Seed, told: list[str]
) -> None:
    mine, theirs = seed.a.conversation, seed.b.conversation
    waiting = datetime.now(UTC) - timedelta(hours=1)
    mine.is_bot_enabled = theirs.is_bot_enabled = False
    mine.needs_doctor_since = waiting
    await db_session.commit()
    await _operator(client, db_session, seed)
    held = (await client.get("/api/admin/conversations/counts")).json()["taken_over"]
    assert held >= 1

    answer = await client.post("/api/admin/conversations/return-to-bot")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"returned": held}
    assert (await client.get("/api/admin/conversations/counts")).json()["taken_over"] == 0
    await db_session.refresh(mine)
    await db_session.refresh(theirs)
    # Still owed an answer, nobody written to, and the other clinic untouched.
    assert mine.is_bot_enabled is True and mine.needs_doctor_since == waiting
    assert theirs.is_bot_enabled is False
    assert told == []
    again = await client.post("/api/admin/conversations/return-to-bot")
    assert again.json() == {"returned": 0}


async def test_the_button_needs_the_csrf_token(
    client: Client, db_session: AsyncSession, seed: Seed
) -> None:
    seed.a.conversation.is_bot_enabled = False
    await _operator(client, db_session, seed)
    client.headers.clear()
    assert (await client.post("/api/admin/conversations/return-to-bot")).status_code == 403
    await db_session.refresh(seed.a.conversation)
    assert seed.a.conversation.is_bot_enabled is False


async def test_no_money_came_frees_the_time_and_marks_the_receipt(
    client: Client, db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    await _two_chats(db_session, seed)
    with as_tenant(seed.tenant_a.id):
        complaint, receipt = await _photos(db_session, seed)
    await _announce(db_session, seed, as_tenant)
    await _operator(client, db_session, seed)

    url = f"/api/admin/appointments/{appointment.id}/unpaid"
    answer = await client.post(url)
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "cancelled"
    await db_session.refresh(appointment)
    await db_session.refresh(receipt)
    await db_session.refresh(complaint)
    assert f"{payments.NOT_PAID} dashboardda bekor qilindi (Malika)." in (appointment.notes or "")
    assert receipt.status == PatientMediaStatus.UNPAID
    assert complaint.status == PatientMediaStatus.NEW
    assert told == []

    # The doctor hears of it on Telegram, once; a second press changes nothing.
    said = await _announce(db_session, seed, as_tenant)
    assert [chat for chat, _t, _m in said.sent] == [1, 2]
    assert "to'lov kelmadi" in said.sent[0][1]
    assert (await _announce(db_session, seed, as_tenant)).sent == []
    assert (await client.post(url)).status_code == 409


async def test_a_confirmed_payment_is_not_cancelled_by_an_old_page(
    client: Client, db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    await _operator(client, db_session, seed)
    assert (await client.post(f"/api/admin/appointments/{appointment.id}/confirm")).is_success
    refused = await client.post(f"/api/admin/appointments/{appointment.id}/unpaid")
    assert refused.status_code == 409
    with as_tenant(seed.tenant_a.id):
        assert not await dt.reject_payment(
            db_session, dt.Booking(appointment, seed.a.user), "x", "y"
        )
    await db_session.refresh(appointment)
    assert appointment.status == AppointmentStatus.CONFIRMED
    assert len(told) == 1


async def test_a_receipt_without_a_booking_is_marked_and_a_new_one_is_new(
    client: Client, db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    seed.a.appointment.status = AppointmentStatus.CANCELLED  # the seed's own
    with as_tenant(seed.tenant_a.id):
        complaint, receipt = await _photos(db_session, seed)
    await _operator(client, db_session, seed)
    (card,) = (await client.get("/api/admin/media?receipts=true")).json()
    # A second receipt lands while somebody reaches for the button.
    later = PatientMedia(
        tenant_id=seed.tenant_a.id,
        user_id=seed.a.user.id,
        conversation_id=seed.a.conversation.id,
        kind=MediaKind.IMAGE,
        source_url="https://example.test/second",
        created_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    db_session.add(later)
    await db_session.commit()

    url = f"/api/admin/media/patients/{seed.a.user.id}/unpaid"
    answer = await client.post(url, json={"up_to": card["last_at"]})
    assert answer.status_code == 200 and answer.json() == {"updated": 1}
    for photo in (complaint, receipt, later):
        await db_session.refresh(photo)
    assert receipt.status == PatientMediaStatus.UNPAID
    assert complaint.status == later.status == PatientMediaStatus.NEW
    (card,) = (await client.get("/api/admin/media?receipts=true")).json()
    assert card["unseen"] == 1 and card["items"][0]["status"] == "new"

    # The money came after all: the mark goes with the confirmation.
    await patient_media.settle_receipts(
        db_session, seed.a.user.id, PatientMediaStatus.PAID, "Malika"
    )
    await db_session.commit()
    assert receipt.status == later.status == PatientMediaStatus.PAID
    # And is not taken back by a page drawn before it.
    last = later.created_at.isoformat()
    assert (await client.post(url, json={"up_to": last})).status_code == 409

    other = f"/api/admin/media/patients/{seed.b.user.id}/unpaid"
    assert (await client.post(other, json={"up_to": card["last_at"]})).status_code == 404
