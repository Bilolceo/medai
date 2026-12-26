"""Comments answered in Direct and acknowledged in public -- and only the
patients' (the owner, 2026-12-26). The comments are ones left under the live
account's reels on 25-26 December, handles changed."""

import json
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import select

from app.models.conversation import Conversation
from app.models.tenant import Tenant
from app.models.user import User
from app.services import comments
from app.services.comments import Sort
from app.workers import tasks
from tests.test_conversation_memory import NoEmbeddings, ScriptedLLM
from tests.test_instagram_posts import REEL
from tests.test_worker_tasks import FakeInstagramClient

KNOWN = comments.keywords("sultonbek")
PENIL_REEL = "rasmlari qiziq bo'lsa, kommentariyada penil so'zini yozib keting"
PUL_REEL = "markaz haqida ma'lumotga qiziq bo'lsa, kommentariyaga pul deb yozing"


@pytest.mark.parametrize("text", ["Penil", "Пенил", "PINEL", "penil 👍", "Пенил пенил"])
def test_the_word_the_reel_asked_for_gets_the_doctors_channel(text: str) -> None:
    keyword = comments.keyword_of(text, KNOWN)
    assert keyword is not None and keyword.reply is not None
    assert all("https://t.me/sultonbekdr" in line for line in keyword.reply.values())


@pytest.mark.parametrize("text", ["Pul", "Пул", "pull😂", "Пул пул пуууул", "Pul++", "Пул😁"])
def test_pul_has_no_answer_until_the_doctor_gives_one(text: str) -> None:
    keyword = comments.keyword_of(text, KNOWN)
    assert keyword is not None and keyword.reply is None


def test_a_plus_is_the_word_its_own_post_asked_for() -> None:
    asked = comments.keyword_of("+++", KNOWN, PENIL_REEL)
    assert asked is not None and asked.reply is not None
    pul = comments.keyword_of("Плюс", KNOWN, PUL_REEL)
    assert pul is not None and pul.reply is None
    assert comments.keyword_of("+", KNOWN, "Penil implant narkozi haqida") is None
    assert comments.keyword_of("+", KNOWN, None) is None


@pytest.mark.parametrize(
    ("text", "sort"),
    [
        ("+", Sort.KEYWORD),
        ("Penil", Sort.KEYWORD),
        ("Нечи см ката булади", Sort.WORDS),
        ("Penil narxi qancha", Sort.WORDS),
        ("@dostim 😂😂", Sort.NOT_FOR_US),
        ("@dostim  pull 👍", Sort.NOT_FOR_US),
        ("@dostim", Sort.NOT_FOR_US),
        ("😂😂😂", Sort.NOT_FOR_US),
        ("👏👏👏👏😂😂", Sort.NOT_FOR_US),
        ("👏🔥", Sort.THANKS),
        ("@doc.sultonbek narxi qancha", Sort.WORDS),
        *((line, Sort.OURS) for line in comments.PUBLIC_REPLIES["uz-latn"]),
        *((line, Sort.OURS) for line in comments.WRITE_TO_US_REPLIES.values()),
    ],
)
def test_a_comment_is_sorted_by_what_it_is(text: str, sort: Sort) -> None:
    assert comments.sort_comment(text, known=KNOWN, own_username="doc.sultonbek") is sort


def test_the_clinics_own_comment_is_never_answered() -> None:
    sort = comments.sort_comment("Narxi?", own_username="doc.sultonbek", author="Doc.Sultonbek")
    assert sort is Sort.OURS


def test_a_thread_between_others_is_left_alone_unless_it_names_us() -> None:
    def sort(text: str) -> Sort:
        return comments.sort_comment(text, own_username="doc.sultonbek", in_thread=True)

    assert sort("narxi qancha") is Sort.NOT_FOR_US
    assert sort("@doc.sultonbek narxi qancha") is Sort.WORDS


@pytest.mark.parametrize(
    ("text", "script"),
    [("Пул", "uz-cyrl"), ("Пенил", "uz-cyrl"), ("Penil", "uz-latn"), ("Сколько стоит?", "ru")],
)
def test_one_cyrillic_word_is_not_taken_for_russian(text: str, script: str) -> None:
    assert comments.script_of(text) == script


@pytest.mark.parametrize(
    ("text", "direct", "script"),
    [
        (
            "Цена ??",
            "Здравствуйте. Я администратор доктора Султонбека, меня зовут D. Однокомпонентный "
            "фаллопротез — 30 000 000 сум. Если есть вопросы, можете написать их здесь.",
            "ru",
        ),
        (
            "Нархи +++",
            "Ассалому алайкум. Мен доктор Султонбекнинг администраториман, исмим D. "
            "1 компонентли фаллопротез — 30 000 000 сўм. Саволларингиз бўлса, ёзинг.",
            "uz-cyrl",
        ),
        (
            "Infeksitalani tashqi belgilari",
            "Assalomu alaykum. Men doktor Sultonbekning administratoriman, ismim D.",
            "uz-latn",
        ),
        ("Цена ??", "", "uz-cyrl"),
    ],
)
def test_the_public_line_speaks_the_language_of_the_direct_answer(
    text: str, direct: str, script: str
) -> None:
    assert comments.public_reply(text, direct=direct) in comments.PUBLIC_REPLIES[script]


def test_no_gap_is_left_where_something_was_taken_out() -> None:
    assert comments.one_message("30 000 000 so'm.   Savol bo'lsa, yozing.\n\nXo'p.") == (
        "30 000 000 so'm. Savol bo'lsa, yozing.\n\nXo'p."
    )


def test_a_long_reply_is_cut_at_a_sentence() -> None:
    cut = comments.one_message("Bu bir gap. " * 200)
    assert len(cut) <= 1000 and cut.endswith("gap.")


# --- the job -------------------------------------------------------------------


class Client(FakeInstagramClient):
    """The reel can be opened; its film cannot, so nothing is transcribed."""

    def __init__(self, caption: str = "", fail_private: bool = False) -> None:
        super().__init__()
        self.caption = caption
        self.fail_private = fail_private

    async def fetch_username(self, *, access_token: str, igsid: str) -> str | None:
        return "doc.sultonbek"

    async def fetch_media(self, *, access_token: str, media_id: str) -> dict[str, Any] | None:
        return {**REEL, "id": media_id, "media_type": "IMAGE", "caption": self.caption}

    async def send_private_reply(self, **kwargs: Any) -> None:
        if self.fail_private:
            raise RuntimeError("refused")
        await super().send_private_reply(**kwargs)


class OnceRedis:
    def __init__(self) -> None:
        self.keys: set[str] = set()

    async def set(self, key: str, value: str, **_: Any) -> bool:
        fresh = key not in self.keys
        self.keys.add(key)
        return fresh


@pytest.fixture(autouse=True)
def _forget_the_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tasks, "_own_usernames", {})


async def _comment(
    db_session: Any,
    seed: Any,
    text: str,
    *says: str,
    client: Client | None = None,
    ctx: dict[str, Any] | None = None,
    author: str = "1106997565420001",
    **kwargs: Any,
) -> tuple[Client, ScriptedLLM]:
    tenant = await db_session.get(Tenant, seed.tenant_a.id)
    tenant.settings = {**(tenant.settings or {}), "agent_profile": "sultonbek"}
    await db_session.flush()

    @asynccontextmanager
    async def sessions() -> Any:
        yield db_session

    llm = ScriptedLLM()
    llm.say(*says)
    client = client or Client()
    await tasks.answer_comment(
        ctx or {},
        str(seed.tenant_a.id),
        str(seed.a.channel.id),
        "comment-77",
        author,
        "aziz_9",
        text,
        session_factory=sessions,
        embedding_provider=NoEmbeddings(),
        llm_provider=llm,
        client=client,
        **kwargs,
    )
    return client, llm


async def test_penil_is_answered_in_direct_and_under_the_comment(
    db_session: Any, seed: Any
) -> None:
    client, llm = await _comment(db_session, seed, "Penil")
    [(_, direct)] = client.private_replies
    assert direct.startswith("Assalomu alaykum. Men doktor Sultonbekning administratoriman")
    assert "https://t.me/sultonbekdr" in direct and "so'm" not in direct
    [(_, public)] = client.comment_replies
    assert public in comments.PUBLIC_REPLIES["uz-latn"]
    assert llm.prompts == []  # the clinic's own line, no model asked


@pytest.mark.parametrize("text", ["Pul", "@dostim 😂😂", "😂😂😂"])
async def test_nothing_is_said_where_there_is_nothing_to_say(
    db_session: Any, seed: Any, text: str
) -> None:
    client, llm = await _comment(db_session, seed, text)
    assert client.private_replies == [] and client.comment_replies == []
    assert llm.prompts == []


async def test_a_joke_is_read_and_left_alone(db_session: Any, seed: Any) -> None:
    client, _ = await _comment(
        db_session, seed, "Совикда кравер иссикда шавер", '{"wants_answer": false}'
    )
    assert client.private_replies == [] and client.comment_replies == []


async def test_a_question_is_answered_by_the_agent_as_one_plain_message(
    db_session: Any, seed: Any
) -> None:
    client, llm = await _comment(
        db_session,
        seed,
        "Infeksiyaning tashqi belgilari qanaqa?",
        "Post infeksiyalar haqida.",
        '{"wants_answer": true}',
        json.dumps(
            {"messages": ["Belgilarini doktor ko'rikda aniqlaydi.", "Yoshingiz nechada?"]},
            ensure_ascii=False,
        ),
        client=Client(caption="Infeksiyalar haqida"),
        media_id="media-1",
    )
    [(_, direct)] = client.private_replies
    assert "|||" not in direct and "[[" not in direct
    # The doctor's order of questions holds here too: the age comes first.
    assert direct.startswith("Assalomu alaykum. Men doktor") and "Yoshingiz nechada?" in direct
    assert len(client.comment_replies) == 1
    # The agent was told it is a comment, and under which post.
    assert any("# IZOH" in p and "Infeksiyalar haqida" in p for p in llm.prompts)


async def test_an_unreadable_verdict_leaves_the_comment_alone(db_session: Any, seed: Any) -> None:
    client, _ = await _comment(db_session, seed, "nma gap bu", "bilmadim")
    assert client.private_replies == [] and client.comment_replies == []


async def test_the_public_line_does_not_claim_a_direct_that_failed(
    db_session: Any, seed: Any
) -> None:
    client, _ = await _comment(db_session, seed, "Penil", client=Client(fail_private=True))
    [(_, public)] = client.comment_replies
    assert public == comments.WRITE_TO_US_REPLIES["uz-latn"]


async def test_the_same_word_twice_under_one_reel_is_answered_once(
    db_session: Any, seed: Any
) -> None:
    ctx = {"redis": OnceRedis()}
    client = Client()
    for _ in range(2):
        await _comment(
            db_session, seed, "Penil", "Xulosa.", client=client, ctx=ctx, media_id="media-2"
        )
    assert len(client.private_replies) == 1 and len(client.comment_replies) == 1


async def test_a_conversation_a_person_holds_is_left_to_them(db_session: Any, seed: Any) -> None:
    author = "1106997565420077"
    first = Client()
    await _comment(db_session, seed, "Penil", client=first, author=author)
    from app.core.tenant_context import reset_current_tenant, set_current_tenant

    token = set_current_tenant(seed.tenant_a.id)
    try:
        held = (
            await db_session.execute(
                select(Conversation)
                .join(User, User.id == Conversation.user_id)
                .where(User.external_id == author)
            )
        ).scalar_one()
        held.is_bot_enabled = False
        await db_session.commit()
    finally:
        reset_current_tenant(token)
    client, _ = await _comment(db_session, seed, "Penil", author=author)
    assert client.private_replies == [] and client.comment_replies == []
