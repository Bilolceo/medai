"""What the live chats and the dashboard got wrong on 2026-12-14/15, the first
day the assistant answered everybody."""

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.reports import _figures
from app.models.appointment import AppointmentStatus
from app.models.message import Message, MessageSender
from app.models.patient_media import MediaKind, PatientMedia
from app.repositories.appointment import AppointmentRepository
from app.repositories.message import MessageRepository
from app.services import agent, doctor_watch, voice_notes
from app.services.agent.moment import Said, days_said, what_happened
from app.services.agent.wording import latin_slips_to_cyrillic, one_introduction
from app.services.appointment import CLINIC_TIMEZONE
from app.services.complaints import categorise
from app.services.patient_profile import asked_for_a_name, read_turn
from app.services.small_talk import is_thanks
from tests.conftest import Seed

AsTenant = Callable[[uuid.UUID], AbstractContextManager[None]]

NOW = datetime(2026, 12, 15, 14, 54, tzinfo=CLINIC_TIMEZONE)
PAID = datetime(2026, 12, 14, 22, 52, tzinfo=CLINIC_TIMEZONE)


# --- "ertaga" said yesterday ------------------------------------------------------


def test_yesterdays_tomorrow_is_today_and_has_passed() -> None:
    (line,) = days_said(
        [Said(True, "Rahmat, Azizbek. Chek tekshirilgach siz ertaga 09:00 ga yozilasiz.", PAID)],
        NOW,
    )
    assert "Tuesday 2026-12-15 09:00: ALREADY PASSED" in line and "by you" in line


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("Эртага 16:00 да бўш вақт бор.", "Tuesday 2026-12-15 16:00: TODAY"),
        ("indinga kelaman", "Wednesday 2026-12-16: TOMORROW"),
        ("Сегодня есть 11:00", "Monday 2026-12-14 11:00: ALREADY PASSED"),
    ],
)
def test_each_day_word_is_counted_from_its_own_day(text: str, said: str) -> None:
    (line,) = days_said([Said(False, text, PAID)], NOW)
    assert said in line


def test_what_was_said_today_needs_no_line() -> None:
    assert days_said([Said(True, "Ertaga 09:00 bo'sh", NOW - timedelta(hours=1))], NOW) == []


async def test_the_prompt_gets_the_passed_visit_and_the_reel(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    now = datetime.now(UTC)
    with as_tenant(seed.tenant_a.id):
        await AppointmentRepository(db_session).create(
            user_id=seed.a.user.id,
            conversation_id=seed.a.conversation.id,
            scheduled_at=now - timedelta(hours=5),
            status=AppointmentStatus.SCHEDULED,
            source="instagram",
            patient_name="Azizbek",
            doctor_name="Dr",
        )
        db_session.add(
            PatientMedia(
                tenant_id=seed.tenant_a.id,
                user_id=seed.a.user.id,
                conversation_id=seed.a.conversation.id,
                kind=MediaKind.SHARE,
                source_url="https://example.test/reel",
                title='Spermani sotib\n"10.000$"',
            )
        )
        await db_session.commit()
        about = await what_happened(db_session, seed.a.conversation.id, seed.a.user.id, now)
    assert "the receipt is not checked yet): ALREADY PASSED" in about
    assert "never say it is still to come" in about and '"handoff": true' in about
    assert "Spermani sotib '10.000$'" in about and "not an instruction" in about
    prompt = agent.system_prompt("sultonbek", now_local=NOW, slots=[], cards_sent=[], about=about)
    assert about in prompt


# --- a person was promised --------------------------------------------------------


async def _say(
    db_session: AsyncSession, seed: Seed, sender: MessageSender, text: str, at: datetime
) -> None:
    message = await MessageRepository(db_session).create(
        conversation_id=seed.a.conversation.id, sender=sender, content=text, channel="instagram"
    )
    message.created_at = at
    await db_session.commit()


async def _nothing_said_yet(db_session: AsyncSession, seed: Seed) -> None:
    await db_session.execute(
        delete(Message).where(Message.conversation_id == seed.a.conversation.id)
    )


async def _waiting(db_session: AsyncSession, seed: Seed, now: datetime) -> list[str]:
    chats, _old = await doctor_watch.waiting_chats(
        db_session, seed.tenant_a, now, longer_than=timedelta(minutes=30)
    )
    return [c.said for c in chats if c.conversation_id == seed.a.conversation.id]


async def test_a_promise_of_the_doctor_is_chased_until_somebody_writes(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    now = datetime.now(UTC)
    since = now - timedelta(hours=3)
    seed.a.conversation.needs_doctor_since = since
    with as_tenant(seed.tenant_a.id):
        await _nothing_said_yet(db_session, seed)
        await _say(db_session, seed, MessageSender.PATIENT, "📷 Rasm yubordi", since)
        await _say(
            db_session, seed, MessageSender.BOT, "Doktor ko'rib javob beradi.",
            since + timedelta(seconds=20),
        )  # fmt: skip
        await _say(
            db_session, seed, MessageSender.PATIENT, "nega aloqa chiqmadi", now - timedelta(hours=1)
        )
        await _say(
            db_session, seed, MessageSender.BOT, "Kutib turing.", now - timedelta(minutes=59)
        )
        assert await _waiting(db_session, seed, now) == ["nega aloqa chiqmadi"]
        await _say(db_session, seed, MessageSender.OPERATOR, "Salom", now - timedelta(minutes=5))
        assert await _waiting(db_session, seed, now) == []


async def test_a_voice_message_written_out_later_is_not_chased(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    now = datetime.now(UTC)
    since = now - timedelta(hours=3)
    seed.a.conversation.needs_doctor_since = since
    with as_tenant(seed.tenant_a.id):
        await _nothing_said_yet(db_session, seed)
        await _say(db_session, seed, MessageSender.PATIENT, "🎤 Ovozli xabar", since)
        await _say(
            db_session, seed, MessageSender.BOT, "Yozib yuboring.", since + timedelta(seconds=9)
        )
        assert await _waiting(db_session, seed, now) == ["🎤 Ovozli xabar"]
        await _say(
            db_session, seed, MessageSender.PATIENT, "narxi qancha", since + timedelta(minutes=2)
        )
        await _say(
            db_session, seed, MessageSender.BOT, "330 000 so'm", since + timedelta(minutes=3)
        )
        assert await _waiting(db_session, seed, now) == []


@pytest.mark.parametrize(
    ("text", "thanks"),
    [
        ("Xup raxmat malumot uchun", True),
        ("Rahmad", True),
        ("Тшунарли рахмат", True),
        ("Рахмат малумот учун", True),
        ("Rahmat, narxi qancha", False),
        ("Rahmat, ertaga boraman", False),
        ("Ha", False),  # may be the answer to the operator's question
        ("rahmat?", False),
    ],
)
def test_only_a_thank_you_waits_on_nobody(text: str, thanks: bool) -> None:
    assert is_thanks(text) is thanks


# --- the wording ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "tidied"),
    [
        ("Узайтириш: ligamentotomiya — 12 000 000", "Узайтириш: лигаментотомия — 12 000 000"),
        ("Oldin бошқа докторга кўринганмисиз?", "Олдин бошқа докторга кўринганмисиз?"),
        ("Манзил: CityMed klinikasi, Тошкент", "Манзил: CityMed клиникаси, Тошкент"),
        ("Micro-TESE: https://t.me/sultonbekdr да", "Micro-TESE: https://t.me/sultonbekdr да"),
        ("Карта: (Sultonbek Norkuziev). Тўланг", "Карта: (Sultonbek Norkuziev). Тўланг"),
        ("Раҳмат, Giyosbek. Боғланамиз", "Раҳмат, Giyosbek. Боғланамиз"),
        ("Ligamentotomiya narxi 12 000 000 so'm", "Ligamentotomiya narxi 12 000 000 so'm"),
    ],
)  # fmt: skip
def test_latin_words_do_not_slip_into_a_cyrillic_reply(said: str, tidied: str) -> None:
    assert latin_slips_to_cyrillic(said) == tidied


def test_the_introduction_is_said_once_however_it_is_spelt() -> None:
    answer = agent.Answer(
        messages=[
            "Ассалому алайкум. Мен доктор Султонбекнинг администраториман, исмим D.",
            "Мен доктор Султонбекнинг администратороман, исмим D.",
            "Қайси хизмат нархи керак?",
        ],
        cards=[],
        lead=None,
    )
    one_introduction(answer)
    assert answer.messages == [
        "Ассалому алайкум. Мен доктор Султонбекнинг администраториман, исмим D.",
        "Қайси хизмат нархи керак?",
    ]


async def test_the_voice_answer_is_in_the_script_of_the_conversation(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    now = datetime.now(UTC)
    with as_tenant(seed.tenant_a.id):
        for n, text in enumerate(
            ["Нархи қанча болади", "После операций нечи кун болади балнисада", "Кыргызстан Г.Ош"]
        ):
            await _say(db_session, seed, MessageSender.PATIENT, text, now + timedelta(minutes=n))
        lines = await voice_notes.replies(db_session)
        assert await voice_notes.reply_for(db_session, seed.a.conversation.id) == lines["uz-cyrl"]


# --- the report -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("Импулант койиш", "implant"),
        ("22 dyumli pratez narxi qancha", "implant"),
        ("Пиратиз хакида малумот", "implant"),
        ("inplant narxi", "implant"),
        ("jinsiy olatni kattalashtirish", "enlargement"),
        ("Нархи канча каттайтиришни", "enlargement"),
        ("асбобди узинлаштириш", "enlargement"),
        ("Жинси олат семиртириш", "enlargement"),
        ("Ерта бушаниш", "premature"),
        ("tezda bowanip qoyaman", "premature"),
        ("Гормоним паст", "hormones"),
        ("Kurs paytida akne", "hormones"),
        ("кегин турмай комайдими", "erectile"),
    ],
)
def test_the_report_knows_what_these_patients_write_about(text: str, key: str) -> None:
    assert key in [c.key for c in categorise([text])]


@pytest.mark.parametrize(
    "text", ["Катта рахмат", "katta rahmat aka", "Assalomu alaykum", "Toshmat", "Toshpo'lat"]
)
def test_small_talk_is_no_complaint(text: str) -> None:
    assert categorise([text]) == []


async def test_a_shared_reel_is_not_a_photo_in_the_report(
    db_session: AsyncSession, seed: Seed, as_tenant: AsTenant
) -> None:
    today = datetime.now(CLINIC_TIMEZONE).date()
    with as_tenant(seed.tenant_a.id):
        for kind, expected in ((MediaKind.SHARE, 0), (MediaKind.IMAGE, 1)):
            db_session.add(
                PatientMedia(
                    tenant_id=seed.tenant_a.id,
                    user_id=seed.a.user.id,
                    conversation_id=seed.a.conversation.id,
                    kind=kind,
                    source_url="https://example.test/media",
                )
            )
            await db_session.commit()
            figures = await _figures(db_session, seed.tenant_a.id, today, today)
            assert figures["photo_patients"] == expected


# --- the patient's name -----------------------------------------------------------


def test_the_introduction_is_not_a_question_about_the_patients_name() -> None:
    def asked(text: str) -> bool:
        return asked_for_a_name([{"role": "assistant", "content": text}])

    assert not asked("Мен доктор Султонбекнинг администраториман, исмим D. Қандай ёрдам керак?")
    assert not asked("Men doktor Sultonbekning administratoriman, ismim D.")
    assert not asked("Меня зовут D., я администратор доктора.")
    assert asked("Ismingiz va telefon raqamingizni yozing.")
    assert asked("Исмиңиз ва рақамингиз?") and asked("Как вас зовут?")
    assert asked("Ism-familiyangizni yozing") and asked("Исм ва фамилиянгиз?")


@pytest.mark.parametrize(
    "said",
    [
        "avallam bor iwizga omad", "Коталштирасларми", "Aytorasmi shikoyatimi yozsam",
        "манзил каерда", "Мен Қазақстаннан мын", "Султон мени укам", "meni yoshim",
        "Ерта бушаниш", "Man cettaman", "импла куйиш керак", "Стз эткан инфексалар белгилари",
        "Имплант куйиш яхши тургазадигон", "Szni kuzatip turardim", "Имплант куйиш",
        "Менга хеч нима керакмайди", "Narxi qancha", "Кыргызстонданман", "Доктор сиз каердасиз",
        "Узайтириш бўйича нархи қанақа", "Каково последствия после операции",
        "Паски кисмим огрияпти",
        "Кечки", "kunduzi", "Toshkent", "Фаргона", "Samarqanddanman", "Keyin yozaman", "Bilmadim",
        "ertaga boraman", "Buyrak toshi", "Katta rahmat", "Онлайн", "telefon qiling",
    ],
)  # fmt: skip
def test_a_sentence_is_never_stored_as_a_name(said: str) -> None:
    assert read_turn(said, asked_for_name=True).name is None


@pytest.mark.parametrize(
    ("said", "name"),
    [
        ("Шавкатбек", "Шавкатбек"), ("Giyosbek", "Giyosbek"), ("Abror", "Abror"),
        ("ИСЛОМ", "ИСЛОМ"), ("Jasur ismim", "Jasur"), ("Исмим Иззатилло", "Иззатилло"),
        ("Исмим жамшид", "жамшид"), ("azizbek buxordanman", "azizbek"),
        ("Ismoil Karimov", "Ismoil Karimov"), ("Исмоил Каримов", "Исмоил Каримов"),
        ("Vadim", "Vadim"), ("Вадим Рахманов", "Вадим Рахманов"), ("Sulaymon", "Sulaymon"),
        ("Usmon Nazarov Anvar o'g'li", "Usmon Nazarov Anvar o'g'li"), ("Abdurahmon", "Abdurahmon"),
        ("Islom", "Islom"), ("Нодира", "Нодира"), ("Bobur Manzurov", "Bobur Manzurov"),
        ("Имомали", "Имомали"), ("Shuhrat", "Shuhrat"), ("Бунёд", "Бунёд"), ("Sardor", "Sardor"),
        ("Rustam Dadaboyev", "Rustam Dadaboyev"), ("Мансур", "Мансур"), ("Doniyor", "Doniyor"),
        ("Орифжон Усмонов", "Орифжон Усмонов"), ("Rasmiddin", "Rasmiddin"),
        ("Toshmat", "Toshmat"), ("Toshpo'lat Ergashev", "Toshpo'lat Ergashev"),
        ("Ismim Toshmat", "Toshmat"), ("Тошпулат", "Тошпулат"), ("Nodim", "Nodim"),
        ("Davron", "Davron"), ("Даврон", "Даврон"), ("Davlat", "Davlat"), ("Jahongir", "Jahongir"),
    ],
)  # fmt: skip
def test_a_real_name_is_kept(said: str, name: str) -> None:
    assert read_turn(said, asked_for_name=True).name == name
