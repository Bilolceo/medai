"""The doctor's own video a patient sends in Direct is known, not asked
about: "narxi qancha?" under it, "shu haqida batafsil", or no word at all."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.instagram_post import InstagramPost, TranscriptStatus
from app.models.patient_media import MediaKind, PatientMedia
from app.models.tenant import Tenant
from app.services import comments, instagram_posts, message_labels, shared_videos
from app.services.agent import video
from app.workers.tasks import ATTACHMENT_GREETINGS, answer_attachment, process_inbound_message
from tests.agent_support import Scripted
from tests.conftest import Seed
from tests.test_instagram_posts import REEL, PostClient, _hear
from tests.test_quiet_and_greeting_flow import SENDER, _conversation, _factory
from tests.test_worker_tasks import QUERY_VECTOR, FakeEmbeddingProvider, _fake_adapter

AsTenant = Callable[[UUID], AbstractContextManager[None]]
AD = "17938263597146622"  # the implant advertisement, sent 214 times in three weeks
SPERM = "17940056031275031"
SHARE = message_labels.TEXT[message_labels.SHARE]


@pytest.fixture(autouse=True)
def _token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.workers.tasks.decrypt", lambda value: "token")


async def _sent(
    db_session: AsyncSession, seed: Seed, media_id: str | None, minutes_ago: float = 1
) -> None:
    tenant = await db_session.get(Tenant, seed.tenant_a.id)
    assert tenant is not None
    tenant.settings = {**(tenant.settings or {}), "agent_profile": "sultonbek"}
    db_session.add(
        PatientMedia(
            tenant_id=seed.tenant_a.id,
            user_id=seed.a.user.id,
            conversation_id=seed.a.conversation.id,
            external_id=str(uuid4()),
            source_url="https://lookaside.fbsbx.com/x",
            kind=MediaKind.SHARE,
            platform_media_id=media_id,
            created_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        )
    )
    await db_session.flush()


async def _share_alone(
    db_session: AsyncSession, seed: Seed, client: PostClient | None = None
) -> list[str]:
    adapter, sent = _fake_adapter()
    await answer_attachment(
        {},
        str(seed.tenant_a.id),
        str(seed.a.channel.id),
        str(seed.a.conversation.id),
        SENDER,
        message_labels.SHARE,
        session_factory=_factory(db_session),
        adapter=adapter,
        instagram=client or PostClient(body=None),
    )
    return [text for _, _, text in sent.calls]


async def _ask(
    db_session: AsyncSession, seed: Seed, text: str, client: PostClient | None = None
) -> str:
    """The prompt the agent got for this message."""
    llm = Scripted(*[{"messages": ["Tushunarli."], "cards": []}] * 8)
    adapter, _ = _fake_adapter()
    await process_inbound_message(
        {},
        str(seed.tenant_a.id),
        str(seed.a.channel.id),
        str(seed.a.conversation.id),
        SENDER,
        text,
        session_factory=_factory(db_session),
        embedding_provider=FakeEmbeddingProvider(QUERY_VECTOR),
        llm_provider=llm,
        adapter=adapter,
        instagram=client or PostClient(body=None),
    )
    return "\n".join(llm.systems)


def test_every_card_can_be_read_and_names_each_video_once() -> None:
    cards = shared_videos._cards("sultonbek")
    assert len(cards) == 10
    for card in cards.values():
        assert len(card.about) > 60
        assert set(card.topic) in ({"uz-latn", "uz-cyrl", "ru"}, set())
    assert shared_videos._cards(None) == {} == shared_videos._cards("nobody")


async def test_a_price_asked_under_the_ad_reaches_the_agent_with_the_video(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _conversation(
        db_session, seed, as_tenant, [("patient", SHARE), ("patient", "narxi qancha?")]
    )
    await _sent(db_session, seed, AD)
    client = PostClient(body=None)
    prompt = await _ask(db_session, seed, "narxi qancha?", client)
    assert video.NOTE in prompt
    assert "Xizmat: falloprotez" in prompt
    assert client.fetches == 0  # a video with a card is not fetched, let alone heard


@pytest.mark.parametrize(
    ("text", "asks"),
    [
        ("Shu haqida batafsil ma'lumot bering", True),
        ("Батафсил малумот беринг", True),
        ("Расскажите подробнее", True),
        ("shu rostmi", True),
        ("Varikosele operatsiyasi narxi ?", False),
        ("24 yosh", False),
    ],
)
def test_asked_for_more_the_model_is_reminded_of_the_video_last(text: str, asks: bool) -> None:
    about = shared_videos.note(shared_videos.card_of("sultonbek", AD))
    assert bool(video.reminder(about, text)) is asks
    assert video.reminder("", text) == ""


async def test_a_video_nobody_sent_before_is_heard_once_and_kept(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    heard = 0

    async def speech(data: bytes) -> str | None:
        nonlocal heard
        heard += 1
        return "Bugun prostatit haqida gaplashamiz."

    monkeypatch.setattr(instagram_posts, "_speech_to_text", speech)

    async def summary(post: InstagramPost, provider: Any) -> None:
        post.summary = "Mavzu: prostatitni davolash\nDoktor prostatit haqida gapiradi."

    monkeypatch.setattr(instagram_posts, "_summarise", summary)
    await _conversation(
        db_session, seed, as_tenant, [("patient", SHARE), ("patient", "shu haqida batafsil")]
    )
    await _sent(db_session, seed, "18000000000000001")
    client = PostClient({**REEL, "id": "18000000000000001"})
    assert "Doktor prostatit haqida gapiradi." in await _ask(
        db_session, seed, "shu haqida batafsil", client
    )
    assert "Doktor prostatit haqida gapiradi." in await _ask(
        db_session, seed, "yana ayting", client
    )
    assert heard == 1 and client.fetches == 1


@pytest.mark.parametrize("last", ["18999999999999999", None])
async def test_another_pages_reel_after_ours_is_the_one_they_mean(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, last: str | None
) -> None:
    """Instagram does not open it: the agent asks, as it did."""
    await _conversation(db_session, seed, as_tenant, [("patient", "narxi qancha?")])
    await _sent(db_session, seed, AD, minutes_ago=30)
    await _sent(db_session, seed, last, minutes_ago=1)
    assert video.NOTE not in await _ask(db_session, seed, "narxi qancha?")


async def test_yesterdays_video_is_not_todays_question(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _conversation(db_session, seed, as_tenant, [("patient", "narxi qancha?")])
    await _sent(db_session, seed, AD, minutes_ago=60 * 25)
    assert video.NOTE not in await _ask(db_session, seed, "narxi qancha?")


async def test_a_video_that_fails_to_open_does_not_stop_the_answer(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def rollback() -> None:
        # What a rollback does to whatever was read before it; the seeded
        # rows themselves live in the test's own transaction.
        db_session.expire_all()

    monkeypatch.setattr(db_session, "rollback", rollback)

    class Broken(PostClient):
        async def fetch_media(self, *, access_token: str, media_id: str) -> dict[str, Any] | None:
            raise RuntimeError("down")

    await _conversation(db_session, seed, as_tenant, [("patient", "narxi qancha?")])
    await _sent(db_session, seed, "18000000000000002")
    prompt = await _ask(db_session, seed, "narxi qancha?", Broken())
    assert prompt and video.NOTE not in prompt


async def test_the_video_alone_is_said_what_it_is_about_and_once(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _conversation(db_session, seed, as_tenant, [("patient", SHARE)])
    await _sent(db_session, seed, AD)
    [text] = await _share_alone(db_session, seed)
    assert text == (
        "Assalomu alaykum. Bu videoda doktor jinsiy zaiflikda qo'yiladigan penil implant "
        "(falloprotez) haqida gapirgan. Nimasini bilmoqchisiz: narxinimi yoki qanday "
        "qilinishini?"
    )
    assert await _share_alone(db_session, seed) == []


async def test_a_question_of_ours_is_not_talked_over(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _conversation(
        db_session, seed, as_tenant, [("bot", "Yoshingiz nechada?"), ("patient", SHARE)]
    )
    await _sent(db_session, seed, AD)
    assert await _share_alone(db_session, seed) == []


async def test_mid_conversation_the_video_is_named_without_a_second_hello(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    await _conversation(db_session, seed, as_tenant, [("bot", "Sog' bo'ling!"), ("patient", SHARE)])
    await _sent(db_session, seed, AD)
    [text] = await _share_alone(db_session, seed)
    assert text.startswith("Bu videoda doktor")


@pytest.mark.parametrize("media_id", [SPERM, "18999999999999999", None])
async def test_nothing_is_offered_about_what_the_clinic_does_not_do_or_know(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant, media_id: str | None
) -> None:
    await _conversation(db_session, seed, as_tenant, [("patient", SHARE)])
    await _sent(db_session, seed, media_id)
    assert await _share_alone(db_session, seed) == [ATTACHMENT_GREETINGS["uz-latn"]]


def test_a_topic_is_read_from_the_summary_or_not_at_all() -> None:
    def post(summary: str | None) -> InstagramPost:
        return InstagramPost(media_id="1", summary=summary, transcript_status="ready")

    card = shared_videos.heard(post("Mavzu: varikosele operatsiyasi.\nDoktor aytadi..."))
    assert card is not None
    assert card.topic["uz-latn"] == "varikosele operatsiyasi"
    assert "варикос" in card.topic["uz-cyrl"]
    offered = shared_videos.offer(card, "uz-latn")
    assert offered is not None and "narxi" not in offered
    assert shared_videos.offer(card, "ru") is None
    for unknown in ("Mavzu: noma'lum\nMusiqa.", "Eski xulosa, mavzusiz."):
        assert instagram_posts.topic_of(post(unknown)) is None
    assert shared_videos.heard(None) is None


async def test_a_comment_is_told_the_card_before_what_was_heard(
    db_session: AsyncSession, seed: Seed, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _hear(monkeypatch, "x")
    post = InstagramPost(
        media_id=AD, summary="buzuq", transcript_status=TranscriptStatus.READY.value
    )
    said = shared_videos.describe("sultonbek", post)
    assert said is not None and "falloprotez" in said and "buzuq" not in said
    assert shared_videos.describe(None, post) == "Video mazmuni: buzuq"
    # A "+" is the word the card says the video asked for.
    penil = shared_videos.describe(
        "sultonbek", InstagramPost(media_id="18109281821654028", transcript_status="ready")
    )
    known = comments.keywords("sultonbek")
    assert comments.keyword_of("+", known, penil) is known[0]
