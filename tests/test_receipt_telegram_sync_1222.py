"""The owner, 2026-12-22: the receipt's photo comes to Telegram with its own
buttons, and a payment settled there is settled on the dashboard, and back."""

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
from app.models.message import MessageSender
from app.models.patient_media import PatientMedia, PatientMediaStatus
from app.repositories.message import MessageRepository
from app.services import patient_media
from app.workers import tasks
from tests.conftest import Seed, isolated_settings
from tests.test_paid_booking import DOCTOR, VIEWER, FakeAPI, _paid, _press
from tests.test_payment_confirm import _operator, _photos, _two_chats
from tests.test_payment_confirm import client as client  # noqa: PLC0414 -- fixture

AsTenant = Callable[[uuid.UUID], AbstractContextManager[None]]
MEDIA = "/api/admin/media?receipts=true"


class Bot(FakeAPI):
    """Both the bot that sends the photo and the one that hears the press."""

    def __init__(self) -> None:
        super().__init__()
        self.photos: list[tuple[int, str, Any]] = []
        self.receipts: list[tuple[list[Any], str, Any]] = []

    async def send_photo(
        self, chat_id: int, photo: Any, content_type: str, caption: str, markup: Any = None
    ) -> list[Any]:
        self.photos.append((chat_id, caption, markup))
        return [chat_id, 100 + chat_id, "caption"]

    async def edit_receipt(self, card: Any, text: str, markup: Any = None) -> None:
        self.receipts.append((list(card), text, markup))


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    settings = isolated_settings(
        doctor_telegram_bot_token="1:x",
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
    monkeypatch.setattr(patient_media, "send_reply", delivered)
    return texts


@pytest.fixture
def bot(monkeypatch: pytest.MonkeyPatch) -> Bot:
    api = Bot()
    monkeypatch.setattr(dt, "BotAPI", lambda token: api)
    return api


async def _sent(db_session: AsyncSession, seed: Seed, as_tenant: AsTenant) -> PatientMedia:
    """The card was given, the receipt came and went to both chats."""
    await _two_chats(db_session, seed)
    with as_tenant(seed.tenant_a.id):
        _complaint, receipt = await _photos(db_session, seed)
        receipt.content, receipt.content_type = b"img", "image/jpeg"
        await db_session.commit()
        await tasks._notify_doctor_of_media(
            db_session,
            seed.tenant_a.id,
            str(seed.a.user.id),
            [receipt],
            seed.a.conversation.id,
        )
    return receipt


def _data(markup: Any) -> list[str]:
    return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


async def _push(api: Bot, db: AsyncSession, seed: Seed, data: str, who: str = DOCTOR) -> None:
    await dt.handle_update(api, db, seed.tenant_a, _press(1, who, data))  # type: ignore[arg-type]


async def test_confirmed_on_telegram_it_is_confirmed_on_the_dashboard(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    bot: Bot,
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    receipt = await _sent(db_session, seed, as_tenant)
    key = receipt.id.hex[:12]
    assert [chat for chat, _c, _m in bot.photos] == [1, 2]
    assert "TO'LOV CHEKI" in bot.photos[0][1]
    assert _data(bot.photos[0][2]) == [f"ry:{key}", f"rn:{key}"]

    await _push(bot, db_session, seed, f"ry:{key}")
    await db_session.refresh(appointment)
    await db_session.refresh(receipt)
    assert appointment.status == AppointmentStatus.CONFIRMED
    assert receipt.status == PatientMediaStatus.PAID
    assert len(told) == 1 and told[0].startswith("To'lovingiz tasdiqlandi")
    # Both phones say so, and neither has a button left.
    assert [card for card, _t, _m in bot.receipts] == [[1, 101, "caption"], [2, 102, "caption"]]
    assert all("TASDIQLANDI" in t and "Bemorga yozildi" in t for _c, t, _m in bot.receipts)
    assert all(m is None for _c, _t, m in bot.receipts)

    await _operator(client, db_session, seed)
    (card,) = (await client.get(MEDIA)).json()
    assert card["items"][0]["status"] == "paid" and card["items"][0]["settled_by"] == f"@{DOCTOR}"
    assert card["visit"]["awaits_payment"] is False and card["unseen"] == 0
    # An old page, or the second phone: nothing happens twice.
    url = f"/api/admin/appointments/{appointment.id}/unpaid"
    assert (await client.post(url)).status_code == 409
    await _push(bot, db_session, seed, f"ry:{key}")
    await _push(bot, db_session, seed, f"rN:{key}")
    await db_session.refresh(appointment)
    assert appointment.status == AppointmentStatus.CONFIRMED and len(told) == 1


async def test_confirmed_on_the_dashboard_telegram_says_so(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    bot: Bot,
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    await _sent(db_session, seed, as_tenant)
    await _operator(client, db_session, seed)
    assert (await client.post(f"/api/admin/appointments/{appointment.id}/confirm")).is_success
    for _ in range(2):  # the loop's next looks: rewritten once, not every time
        with as_tenant(seed.tenant_a.id):
            await dt.refresh_receipts(bot, db_session, seed.tenant_a)  # type: ignore[arg-type]
    assert [card[0] for card, _t, _m in bot.receipts] == [1, 2]
    assert "TASDIQLANDI — Malika" in bot.receipts[0][1]


async def test_no_money_is_asked_once_and_frees_the_time_on_both_sides(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    bot: Bot,
) -> None:
    appointment = await _paid(db_session, seed, as_tenant)
    receipt = await _sent(db_session, seed, as_tenant)
    key = receipt.id.hex[:12]
    await _push(bot, db_session, seed, f"rn:{key}")
    await db_session.refresh(receipt)
    assert receipt.status == PatientMediaStatus.NEW
    assert _data(bot.receipts[-1][2]) == [f"rN:{key}", f"rb:{key}"]
    await _push(bot, db_session, seed, f"rb:{key}")
    assert _data(bot.receipts[-1][2]) == [f"ry:{key}", f"rn:{key}"]

    await _push(bot, db_session, seed, f"rN:{key}")
    await db_session.refresh(appointment)
    await db_session.refresh(receipt)
    assert appointment.status == AppointmentStatus.CANCELLED
    assert receipt.status == PatientMediaStatus.UNPAID and told == []
    assert "TO'LOV BO'LMAGAN" in bot.receipts[-1][1]
    await _operator(client, db_session, seed)
    (card,) = (await client.get(MEDIA)).json()
    assert card["visit"] is None and card["items"][0]["status"] == "unpaid"


async def test_a_receipt_with_no_booking_is_confirmed_then_booked_on_the_dashboard(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    bot: Bot,
) -> None:
    seed.a.appointment.status = AppointmentStatus.CANCELLED  # the seed's own
    receipt = await _sent(db_session, seed, as_tenant)
    await _push(bot, db_session, seed, f"ry:{receipt.id.hex[:12]}")
    await db_session.refresh(receipt)
    assert receipt.status == PatientMediaStatus.PAID and told == []
    assert "Hali qabulga yozilmagan" in bot.receipts[-1][1]
    await _operator(client, db_session, seed)
    url = f"/api/admin/media/patients/{seed.a.user.id}/unpaid"
    refused = await client.post(url, json={"up_to": receipt.created_at.isoformat()})
    assert refused.status_code == 409


async def test_somebody_who_may_only_look_cannot_settle_it(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, told: list[str], bot: Bot
) -> None:
    receipt = await _sent(db_session, seed, as_tenant)
    await _push(bot, db_session, seed, f"ry:{receipt.id.hex[:12]}", VIEWER)
    await db_session.refresh(receipt)
    assert receipt.status == PatientMediaStatus.NEW and bot.receipts == []


async def test_the_acknowledgement_does_not_hide_that_it_is_a_receipt(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: AsTenant,
    told: list[str],
    bot: Bot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "Chekingiz keldi" was in the chat before Telegram was told, so every
    real receipt went to the doctor as "bemor rasm yubordi"."""
    from contextlib import asynccontextmanager

    from tests.test_quiet_and_greeting_flow import FakeRedis

    await _two_chats(db_session, seed)
    with as_tenant(seed.tenant_a.id):
        _complaint, receipt = await _photos(db_session, seed)
        receipt.content = b"img"
        await db_session.commit()

    @asynccontextmanager
    async def same() -> Any:
        yield db_session

    async def stored(*args: Any, **kwargs: Any) -> list[PatientMedia]:
        return [receipt]

    async def looked(*args: Any, **kwargs: Any) -> patient_media.receipt_check.Verdict:
        return patient_media.receipt_check.Verdict(receipt=True, amount="165 000")

    monkeypatch.setattr(tasks, "db_session", same)
    monkeypatch.setattr(tasks.patient_media, "store", stored)
    monkeypatch.setattr(patient_media.receipt_check, "check", looked)
    await tasks.handle_patient_media(
        {"redis": FakeRedis()},
        str(seed.tenant_a.id),
        str(seed.a.channel.id),
        str(seed.a.user.id),
        str(seed.a.conversation.id),
        "sender",
        None,
        ["https://example.test/r.jpg"],
    )
    assert told and told[0].startswith("Chekingiz keldi")
    assert "TO'LOV CHEKI" in bot.photos[0][1] and bot.photos[0][2] is not None


async def test_after_a_refused_receipt_the_next_photo_is_a_receipt_again(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    with as_tenant(seed.tenant_a.id):
        _complaint, receipt = await _photos(db_session, seed)
        ack = await MessageRepository(db_session).create(
            conversation_id=seed.a.conversation.id,
            sender=MessageSender.BOT,
            content=patient_media.RECEIPT_ACKNOWLEDGEMENTS["uz-latn"],
            channel="instagram",
        )
        ack.created_at = datetime.now(UTC) - timedelta(minutes=9)
        await db_session.commit()
        conversation = seed.a.conversation.id
        assert await patient_media.awaiting_payment(db_session, conversation) is None
        receipt.status = PatientMediaStatus.UNPAID
        await db_session.commit()
        assert await patient_media.awaiting_payment(db_session, conversation) is not None


async def test_the_photo_carries_its_buttons_and_gives_back_its_message() -> None:
    asked: list[tuple[str, bytes]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append((request.url.path.rsplit("/", 1)[1], request.content))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})

    api = dt.BotAPI("1:x", httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    markup = {"inline_keyboard": [[{"text": "x", "callback_data": "ry:1"}]]}
    assert await api.send_photo(5, b"i", "image/jpeg", "chek", markup) == [5, 7, "caption"]
    assert await api.send_photo(5, None, "", "chek", markup) == [5, 7, "text"]
    await api.edit_receipt([5, 7, "caption"], "bo'ldi")
    await api.edit_receipt([5, 7, "text"], "bo'ldi")
    assert [method for method, _b in asked] == [
        "sendPhoto",
        "sendMessage",
        "editMessageCaption",
        "editMessageText",
    ]
    assert b"ry:1" in asked[0][1] and b"ry:1" in asked[1][1]
    assert b'"inline_keyboard":[]' in asked[2][1].replace(b" ", b"")
