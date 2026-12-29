"""A day the doctor closed in his panel is told to the bot as closed: the
evening online hours are not in the book, so the empty day alone did not
stop them being offered (found before the New Year, 2026-12-29)."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import agent, turn
from app.services.agent.moment import closed_days
from app.services.appointment import CLINIC_TIMEZONE, DAYS_OFF_KEY
from tests.conftest import Seed

AsTenant = Callable[..., AbstractContextManager[None]]

NOW = datetime(2026, 12, 31, 20, 0, tzinfo=CLINIC_TIMEZONE)


async def _close(db_session: AsyncSession, seed: Seed, *days: str) -> None:
    seed.tenant_a.settings = {**seed.tenant_a.settings, DAYS_OFF_KEY: list(days)}
    await db_session.commit()


async def test_the_closed_days_are_named_and_the_evening_with_them(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    with as_tenant(seed.tenant_a.id):
        await _close(db_session, seed, "2027-01-01", "2026-12-31", "2026-12-20")
        said = await closed_days(db_session, NOW)
    assert "Thursday 2026-12-31 (TODAY), Friday 2027-01-01." in said
    assert "2026-12-20" not in said  # over
    assert "evening" in said
    prompt = agent.system_prompt("sultonbek", now_local=NOW, slots=[], cards_sent=[], about=said)
    assert said in prompt


async def test_no_closed_day_no_section(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    with as_tenant(seed.tenant_a.id):
        assert await closed_days(db_session, NOW) == ""


async def test_the_answer_is_written_knowing_the_closed_day(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []

    async def generate(*args: Any, about: str = "", **kwargs: Any) -> str:
        told.append(about)
        return "Yaxshi."

    async def profile(session: AsyncSession) -> str:
        return "sultonbek"

    monkeypatch.setattr(turn, "generate_answer", generate)
    monkeypatch.setattr(turn, "agent_profile", profile)
    with as_tenant(seed.tenant_a.id):
        await _close(db_session, seed, "2099-01-01")
        await turn.respond(
            db_session,
            conversation_id=seed.a.conversation.id,
            user_id=seed.a.user.id,
            message="Kechki onlayn 1-yanvarga bo'ladimi?",
        )
    assert "2099-01-01" in told[0]
