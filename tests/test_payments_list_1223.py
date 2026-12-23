"""The owner, 2026-12-23: who has paid, on the Telegram bot too, and a word when
a receipt is left unchecked."""

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import app.services.doctor_telegram as dt
from app.models.appointment import AppointmentStatus
from app.models.patient_media import PatientMedia, PatientMediaStatus
from tests.conftest import Seed
from tests.test_paid_booking import DOCTOR, VIEWER, _paid, _press
from tests.test_payment_confirm import _operator, _photos, _two_chats
from tests.test_payment_confirm import client as client  # noqa: PLC0414 -- fixture
from tests.test_receipt_telegram_sync_1222 import Bot, _data
from tests.test_receipt_telegram_sync_1222 import told as told  # noqa: PLC0414 -- fixture

AsTenant = Callable[[uuid.UUID], AbstractContextManager[None]]


async def _receipt(db_session: AsyncSession, seed: Seed, as_tenant: AsTenant) -> PatientMedia:
    seed.a.appointment.status = AppointmentStatus.CANCELLED  # the seed's own
    await _two_chats(db_session, seed)
    with as_tenant(seed.tenant_a.id):
        _complaint, receipt = await _photos(db_session, seed)
    receipt.content, receipt.content_type = b"img", "image/jpeg"
    await db_session.commit()
    return receipt


def _message(who: str, text: str) -> dict[str, Any]:
    return {
        "message": {"chat": {"id": 1}, "from": {"id": 1, "username": who}, "text": text},
    }


async def _say(bot: Bot, db: AsyncSession, seed: Seed, text: str, who: str = DOCTOR) -> Any:
    await dt.handle_update(bot, db, seed.tenant_a, _message(who, text))  # type: ignore[arg-type]
    return bot.sent[-1]


async def _push(bot: Bot, db: AsyncSession, seed: Seed, data: str, who: str = DOCTOR) -> None:
    await dt.handle_update(bot, db, seed.tenant_a, _press(1, who, data))  # type: ignore[arg-type]


async def test_the_list_opens_a_receipt_that_can_be_settled(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    receipt = await _receipt(db_session, seed, as_tenant)
    key = receipt.id.hex[:12]
    bot = Bot()
    _chat, text, markup = await _say(bot, db_session, seed, dt.BTN_PAYMENTS)
    assert "Tekshirish kerak: 1 ta" in text
    assert _data(markup)[0] == f"rs:{key}"

    # A receipt from before the buttons: its photo comes now, with them.
    await _push(bot, db_session, seed, f"rs:{key}")
    ((chat, caption, buttons),) = bot.photos
    assert chat == 1 and "TO'LOV CHEKI" in caption
    assert _data(buttons) == [f"ry:{key}", f"rn:{key}"]
    await _push(bot, db_session, seed, f"ry:{key}")
    await db_session.refresh(receipt)
    assert receipt.status == PatientMediaStatus.PAID
    assert bot.receipts[-1][0] == [1, 101, "caption"] and "TASDIQLANDI" in bot.receipts[-1][1]

    text = (await _say(bot, db_session, seed, "/tolovlar"))[1]
    assert "Tekshirilmagan chek yo'q" in text
    assert "To'lagan, qabulga yozilmagan: 1 ta" in text
    # Settled already: shown, with nothing to press.
    await _push(bot, db_session, seed, f"rs:{key}")
    assert "TASDIQLANDI" in bot.photos[-1][1] and bot.photos[-1][2] is None


async def test_a_confirmed_visit_is_listed_with_its_time_and_who(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    receipt = await _receipt(db_session, seed, as_tenant)
    bot = Bot()
    await _push(bot, db_session, seed, f"ry:{receipt.id.hex[:12]}")
    text = (await _say(bot, db_session, seed, dt.BTN_PAYMENTS))[1]
    assert "Tasdiqlangan: 1 ta" in text and f"@{DOCTOR}" in text
    local = appointment.scheduled_at.astimezone(dt.CLINIC_TIMEZONE)
    assert f"{local:%d.%m, %H:%M}" in text and "yozilmagan" not in text


async def test_somebody_who_may_only_look_sees_the_list_without_the_buttons(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str]
) -> None:
    receipt = await _receipt(db_session, seed, as_tenant)
    bot = Bot()
    _chat, text, markup = await _say(bot, db_session, seed, dt.BTN_PAYMENTS, VIEWER)
    assert "Tekshirish kerak: 1 ta" in text and _data(markup) == ["m:pay", "x"]
    await _push(bot, db_session, seed, f"rs:{receipt.id.hex[:12]}", VIEWER)
    assert bot.photos == []


async def test_an_unchecked_receipt_is_reminded_of_once_and_then_the_booking(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    receipt = await _receipt(db_session, seed, as_tenant)
    is_open = True
    monkeypatch.setattr(dt, "_in_work_hours", lambda tenant, local: is_open)
    now = datetime.now(UTC)

    async def remind(after: timedelta) -> list[Any]:
        bot = Bot()
        with as_tenant(seed.tenant_a.id):
            await dt.remind_payments(bot, db_session, seed.tenant_a, [1, 2], now + after)  # type: ignore[arg-type]
        return bot.sent

    assert await remind(timedelta(minutes=5)) == []  # sent a quarter of an hour ago
    is_open = False
    assert await remind(timedelta(minutes=40)) == []
    is_open = True
    said = await remind(timedelta(minutes=40))
    assert [chat for chat, _t, _m in said] == [1, 2]
    assert "hali tekshirilmagan" in said[0][1] and _data(said[0][2]) == ["m:pay"]
    assert await remind(timedelta(minutes=50)) == []

    receipt.status = PatientMediaStatus.PAID
    await db_session.commit()
    said = await remind(timedelta(hours=2))
    assert len(said) == 2 and "qabulga yozilmagan" in said[0][1]
    assert await remind(timedelta(hours=3)) == []


async def test_the_dashboard_asks_only_for_the_last_days(
    client: httpx.AsyncClient, db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    receipt = await _receipt(db_session, seed, as_tenant)
    await _operator(client, db_session, seed)
    url = "/api/admin/media?receipts=true"
    assert len((await client.get(f"{url}&days=14")).json()) == 1
    receipt.created_at -= timedelta(days=20)
    await db_session.commit()
    assert (await client.get(f"{url}&days=14")).json() == []
