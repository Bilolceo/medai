"""A clinic on the agent gets its replies from the agent alone
(app.services.turn, app.services.answer): none of the older layers -- small
talk's silence, the greeting tidy, the scripted flow -- touches them, and a
turn the agent cannot answer goes to a person.

Driven through the real turn against the test database; the model is a
scripted fake, and the older layers are made to fail if they are called.
"""

import json
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation
from app.models.tenant import Tenant
from app.services import greeting, scripted_flow, small_talk, turn
from tests.conftest import Seed
from tests.test_conversation_memory import NoEmbeddings, ScriptedLLM, _settings


@pytest.fixture(autouse=True)
def _older_layers_refuse(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("an older layer touched a clinic on the agent")

    monkeypatch.setattr(small_talk, "plan", refuse)
    monkeypatch.setattr(greeting, "tidy", refuse)
    monkeypatch.setattr(scripted_flow, "plan", refuse)


async def _respond(
    session: AsyncSession, seed: Seed, message: str, history: list[Any], *replies: str
) -> tuple[turn.TurnResult, ScriptedLLM]:
    tenant = await session.get(Tenant, seed.tenant_a.id)
    assert tenant is not None
    tenant.settings = {**(tenant.settings or {}), "agent_profile": "sultonbek"}
    await session.flush()
    llm = ScriptedLLM()
    llm.say(*replies)
    result = await turn.respond(
        session,
        conversation_id=seed.a.conversation.id,
        user_id=seed.a.user.id,
        message=message,
        history=history,
        source="instagram",
        settings=_settings(booking_enabled=False),  # type: ignore[arg-type]
        llm_provider=llm,
        embedding_provider=NoEmbeddings(),
    )
    return result, llm


def _says(*messages: str) -> str:
    return json.dumps({"messages": list(messages)}, ensure_ascii=False)


PRICE_SAID = [
    {"role": "user", "content": "konsultatsiya narxi qancha"},
    {"role": "assistant", "content": "Kunduzgi konsultatsiya narxi 330 000 so'm."},
]


async def test_rahmat_is_the_agents_to_answer(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: Callable[[uuid.UUID], AbstractContextManager[None]],
) -> None:
    """The rules: "rahmat" at the end gets "Sog' bo'ling!" -- small talk used
    to leave it unanswered before the agent saw it."""
    with as_tenant(seed.tenant_a.id):
        result, _ = await _respond(db_session, seed, "rahmat", PRICE_SAID, _says("Sog' bo'ling!"))
    assert not result.silent and result.reply == "Sog' bo'ling!"


async def test_ok_after_the_farewell_is_not_answered(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: Callable[[uuid.UUID], AbstractContextManager[None]],
) -> None:
    history = [*PRICE_SAID, {"role": "user", "content": "rahmat"}]
    history.append({"role": "assistant", "content": "Sog' bo'ling!"})
    with as_tenant(seed.tenant_a.id):
        result, llm = await _respond(db_session, seed, "ok", history)
    assert result.silent and llm.prompts == []


async def test_the_greeting_is_the_agents_own(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: Callable[[uuid.UUID], AbstractContextManager[None]],
) -> None:
    intro = "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D."
    with as_tenant(seed.tenant_a.id):
        result, _ = await _respond(
            db_session,
            seed,
            "Assalomu alaykum",
            [],
            _says(intro, "Sizga qanday yordam bera olamiz?"),
        )
    assert result.reply.startswith(intro)


async def test_a_turn_the_agent_cannot_answer_goes_to_a_person(
    db_session: AsyncSession,
    seed: Seed,
    as_tenant: Callable[[uuid.UUID], AbstractContextManager[None]],
) -> None:
    """Not JSON, every time: no scripted line in its place -- the conversation
    is flagged for a person and nothing is sent."""
    with as_tenant(seed.tenant_a.id):
        result, llm = await _respond(db_session, seed, "narxi qancha", PRICE_SAID)
        conversation = await db_session.get(Conversation, seed.a.conversation.id)
    assert result.silent and result.needs_doctor and result.reply == ""
    assert conversation is not None and conversation.needs_doctor_since is not None
    assert len(llm.prompts) == 4  # two tries of the agent, each asking for JSON again
