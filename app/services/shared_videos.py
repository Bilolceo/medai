"""The doctor's own video a patient sends in Direct: what is in it.

"Narxi qancha?" or "shu haqida batafsil" under a shared reel is about that
reel. Asking "Videodagi qaysi masala?" back is asking the patient to describe
the doctor's own video to the doctor (the owner, 2026-12-26). Instagram opens
only the account's own posts and advertisements to us; another page's reel
stays the caption it came with (app.services.agent.moment).

A video is heard once and kept by its Instagram id (app.services.
instagram_posts). The ones sent most have a card the clinic has read, in
app/agent_profiles/<profile>/videos.json, which goes before what was heard.
"""

import json
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.instagram.client import InstagramClient
from app.models.instagram_post import InstagramPost
from app.models.patient_media import MediaKind, PatientMedia
from app.rag.llm import LLMProvider
from app.services import instagram_posts
from app.services.agent import video
from app.services.agent.model import PROFILES
from app.services.doctor_template import to_cyrillic

logger = logging.getLogger(__name__)

_REMEMBERED = timedelta(hours=24)


@dataclass(frozen=True)
class Card:
    about: str
    # What fits "Bu videoda doktor ... haqida gapirgan", per alphabet; empty
    # for a video nothing should be offered about.
    topic: Mapping[str, str]


@lru_cache
def _cards(profile: str | None) -> Mapping[str, Card]:
    path = PROFILES / profile / "videos.json" if profile else None
    if path is None or not path.is_file():
        return {}
    return {
        media_id: Card(entry["about"], entry["topic"] or {})
        for entry in json.loads(path.read_text())["videos"]
        for media_id in entry["ids"]
    }


def card_of(profile: str | None, media_id: str | None) -> Card | None:
    """The card the clinic has read, if this video has one."""
    return _cards(profile).get(media_id or "")


def heard(post: InstagramPost | None) -> Card | None:
    """A card made of what was heard in the video."""
    about = instagram_posts.describe(post)
    if about is None:
        return None
    topic = instagram_posts.topic_of(post)
    if topic is None:
        return Card(about, {})
    return Card(about, {"uz-latn": topic, "uz-cyrl": to_cyrillic(topic)})


def describe(profile: str | None, post: InstagramPost | None) -> str | None:
    """What the model is told about a post: the card, else what was heard."""
    card = card_of(profile, post.media_id if post is not None else None)
    return f"Video mazmuni: {card.about}" if card is not None else instagram_posts.describe(post)


async def last_shared(session: AsyncSession, conversation_id: uuid.UUID) -> str | None:
    """Instagram's id of the last video or post the patient sent today. Only
    the last: with another page's reel after it, "shu" is that one."""
    return (
        await session.execute(
            select(PatientMedia.platform_media_id)
            .where(
                PatientMedia.conversation_id == conversation_id,
                PatientMedia.kind == MediaKind.SHARE,
                PatientMedia.created_at >= datetime.now(UTC) - _REMEMBERED,
            )
            .order_by(PatientMedia.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def sent_here(
    session: AsyncSession,
    *,
    profile: str | None,
    tenant_id: uuid.UUID,
    conversation_id: uuid.UUID,
    client: InstagramClient,
    access_token: str,
    llm_provider: LLMProvider | None = None,
) -> Card | None:
    """The card of the doctor's video the patient sent last; None when they
    sent none, or somebody else's."""
    try:
        media_id = await last_shared(session, conversation_id)
        if media_id is None:
            return None
        card = card_of(profile, media_id)
        if card is None:
            card = heard(
                await instagram_posts.context(
                    session,
                    tenant_id=tenant_id,
                    client=client,
                    access_token=access_token,
                    media_id=media_id,
                    llm_provider=llm_provider,
                )
            )
        logger.info("shared_video", extra={"media_id": media_id, "known": card is not None})
        return card
    except Exception:  # noqa: BLE001 - answered without the video, as before
        logger.exception("shared_video_failed")
        await session.rollback()
        return None


def note(card: Card | None) -> str:
    """The section for the agent's prompt, "" when there is no video."""
    return video.section(card.about) if card is not None else ""


_OFFER = {
    "uz-latn": (
        "Bu videoda doktor {topic} haqida gapirgan. Nimasini bilmoqchisiz: narxinimi yoki "
        "qanday qilinishini?"
    ),
    "uz-cyrl": (
        "Бу видеода доктор {topic} ҳақида гапирган. Нимасини билмоқчисиз: нархиними ёки "
        "қандай қилинишини?"
    ),
    "ru": "В этом видео доктор говорит о {topic}. Что хотите узнать: цену или как это проходит?",
}
_ASK = {
    "uz-latn": "Bu videoda doktor {topic} haqida gapirgan. Shu bo'yicha savolingiz bo'lsa, yozing.",
    "uz-cyrl": "Бу видеода доктор {topic} ҳақида гапирган. Шу бўйича саволингиз бўлса, ёзинг.",
    "ru": "В этом видео доктор говорит о {topic}. Если есть вопрос по этой теме, напишите.",
}


def offer(card: Card | None, script: str) -> str | None:
    """What is said to a video sent without a word; None when there is
    nothing to offer about it."""
    topic = card.topic.get(script) if card is not None else None
    if card is None or not topic:
        return None
    # A price is offered only where the video is about something with a price.
    lines = _OFFER if card.about.startswith("Xizmat:") else _ASK
    return lines[script].format(topic=topic)
