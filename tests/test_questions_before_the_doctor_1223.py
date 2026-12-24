"""Asad's voice notes of 2026-12-23: a complaint is asked about first -- the
age, how long, treated before -- and only then sent to the doctor."""

from typing import Any

import pytest

from app.services.agent.early_deferral import FIRST, put_off_note
from app.services.agent.model import system_prompt
from tests.agent_support import NOW, SLOTS, Scripted, answer_to

HELLO = [
    {"role": "user", "content": "Assalomu alaykum"},
    {
        "role": "assistant",
        "content": "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D."
        "\n\nSizga qanday yordam bera olamiz?",
    },
]


def _told(*turns: str) -> list[Any]:
    roles = ("user", "assistant")
    return [*HELLO, *({"role": roles[i % 2], "content": t} for i, t in enumerate(turns))]


async def _sent(said: list[str], wrote: str, history: Any = HELLO, script: str = "uz-latn") -> Any:
    answer = await answer_to(Scripted({"messages": said}), wrote, history, script=script)
    assert answer is not None
    return answer.messages


async def test_a_complaint_is_asked_about_not_sent_to_the_doctor() -> None:
    said = ["Tushunarli. Buni doktor qabulida doktor tushuntiradi. Yoshingiz nechada?"]
    assert await _sent(said, "Ereksiya yaxshi bo'lmayapti") == ["Tushunarli. Yoshingiz nechada?"]


async def test_only_the_doctor_and_no_question_gets_the_first_question() -> None:
    said = ["Tushunarli. Buni qabulda doktor tushuntiradi."]
    sent = await _sent(said, "Ereksiya yaxshi bo'lmayapti")
    assert sent[-1] == "Yoshingiz nechada?"
    assert "tushuntiradi" not in " ".join(sent)


async def test_a_question_with_the_complaint_is_put_off_once() -> None:
    """Live, 2026-12-21 16:51."""
    wrote = "Quchoqlashsak ham bushanib yuboraman. Shuni havotirli joyi bormi?"
    said = ["Buni doktor ko'rikda sizni ko'rib aytadi.", "Yoshingiz nechada?"]
    assert await _sent(said, wrote) == [f"{FIRST['uz-latn']} Yoshingiz nechada?"]
    # Asked again: the honest line, not put off a second time.
    history = _told(wrote, f"{FIRST['uz-latn']} Yoshingiz nechada?")
    said = ["Buni doktor ko'rikda sizni ko'rib aytadi.", "Yoshingiz nechada?"]
    assert "doktor" in " ".join(await _sent(said, "Xavotirli joyi bormi axir?", history))


async def test_the_answer_itself_stays() -> None:
    said = [
        "Ko'pincha ereksiya saqlanib qoladi, lekin aniq holatni doktor ko'rikda aytadi.",
        "Yoshingiz nechada?",
    ]
    assert await _sent(said, "Prostata ereksiyaga ta'sir qiladimi?") == [
        "Ko'pincha ereksiya saqlanib qoladi.",
        "Yoshingiz nechada?",
    ]


@pytest.mark.parametrize(
    ("said", "wrote", "script", "sent"),
    [
        (
            "Буни доктор кўрикда сизни кўриб айтади. Ёшингиз нечада?",
            "Простатит давоси борми?",
            "uz-cyrl",
            f"{FIRST['uz-cyrl']} Ёшингиз нечада?",
        ),
        (
            "Это врач скажет на осмотре. Сколько вам лет?",
            "Простатит лечится?",
            "ru",
            f"{FIRST['ru']} Сколько вам лет?",
        ),
    ],
)
async def test_every_alphabet(said: str, wrote: str, script: str, sent: str) -> None:
    assert await _sent([said], wrote, script=script) == [sent]


async def test_the_causes_after_the_three_questions_name_the_doctor() -> None:
    history = _told(
        "Tez tugayapti",
        "Yoshingiz nechada?",
        "30",
        "Bu holat qachondan beri bor?",
        "1 yildan beri",
        "Oldin boshqa doktorlarga ko'rinib, davolanganmisiz yoki biror dori ichganmisiz?",
    )
    said = [
        "Tushunarli. Bunga asabiylik yoki sezuvchanlik sabab bo'lishi mumkin. Aniq sababini"
        " doktor suhbatlashib aniqlaydi.",
        "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?",
    ]
    assert await _sent(said, "Yo'q", history) == said


@pytest.mark.parametrize(
    ("said", "wrote"),
    [
        ("Necha sm bo'lishini doktor ko'rikda aytadi. Yoshingiz nechada?", "20 sm bo'ladimi?"),
        (
            "Testosteronni qayerdan va qanday olishni doktor konsultatsiyada tushuntirib beradi."
            " Yoshingiz nechada?",
            "testosteron qayerdan olsam bo'ladi",
        ),
        (
            "Xavfi va zarari haqida doktor ko'rikda, sizni ko'rib aytadi. Yoshingiz nechada?",
            "implant zarari yo'qmi",
        ),
        (
            "Sunnat narxini doktor ko'rikda aytadi — avval konsultatsiya. Yoshingiz nechada?",
            "Sunnat narxi qancha?",
        ),
    ],
)
async def test_the_doctors_own_exact_answers_stay(said: str, wrote: str) -> None:
    assert await _sent([said], wrote) == [said]


async def test_one_question_answered_the_harm_put_off() -> None:
    """Live, 2026-12-24 11:29; and a size asked in misspelt words, 12-23 22:57."""
    said = [
        "Xavfi va zarari haqida doktor ko'rikda, sizni ko'rib aytadi.",
        "Qachon yuqqanini aniq bilish har doim ham mumkin emas.",
        "Yoshingiz nechada?",
    ]
    wrote = "Xlamidiya chiqdi, qachon yuqqanini bilsa bo'ladimi, farzandga zarari bormi?"
    assert await _sent(said, wrote) == [said[1], f"{FIRST['uz-latn']} Yoshingiz nechada?"]
    said = ["Necha sm bo'lishini doktor ko'rikda aytadi. Yoshingiz nechada?"]
    assert await _sent(said, "Asbobga qoshimcha ostirsa boladimj") == said


def test_the_question_put_off_is_answered_with_the_causes() -> None:
    history = _told(
        "Tez tugayapti, davosi bormi?",
        f"{FIRST['uz-latn']} Yoshingiz nechada?",
        "30",
        "Bu holat qachondan beri bor?",
        "1 yildan beri",
        "Oldin boshqa doktorlarga ko'rinib, davolanganmisiz yoki biror dori ichganmisiz?",
    )
    own = [t["content"] for t in history if t["role"] == "assistant"]
    assert "Answer it now" in put_off_note(history, own, "Yo'q")
    assert "not over" in put_off_note(history[:-2], own[:-1], "1 yildan beri")
    assert put_off_note(HELLO, own[:1], "Tez tugayapti") == ""


@pytest.mark.parametrize(
    ("said", "wrote", "script", "question"),
    [
        ("Давоси бор. Ёшингиз нечада?", "Простатит давоси борми", "uz-cyrl", "Ёшингиз нечада?"),
        ("Да, простатит лечится. Сколько вам лет?", "Простатит лечится?", "ru", "Сколько вам лет?"),
        (
            "Farzandlarga bevosita zarar degani emas. Yoshingiz nechada?",
            "Xlamidiya farzandga zararmi?",
            "uz-latn",
            "Yoshingiz nechada?",
        ),
    ],
)
async def test_no_cure_or_harmlessness_is_claimed(
    said: str, wrote: str, script: str, question: str
) -> None:
    assert await _sent([said], wrote, script=script) == [f"{FIRST[script]} {question}"]


async def test_the_doctors_reassurance_stays() -> None:
    history = _told("Tez tugayapti", "Ismingiz nima?", "Ali", "Ali, qayerdansiz?")
    said = [
        "Tushunarli. Bunday holatlar doktorda davolanadi, qabulda doktor hammasini batafsil"
        " tushuntiradi.",
        "Kela olasizmi?",
    ]
    model = Scripted({"messages": said, "known": {"name": True, "place": True}})
    answer = await answer_to(model, "Toshkent", history)
    assert answer is not None and answer.messages == said


INVITED = "Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz. Kela olasizmi?"
PRICED = [
    "Kunduzgi konsultatsiya narxi 330 000 so'm. 50% — 165 000 so'm oldindan to'lanadi.",
    "To'lov uchun karta: 9860 1501 1048 3446 (Sultonbek Norkuziev). To'lab, chek rasmini va"
    " telefon raqamingizni yuborsangiz, sizni yozib qo'yaman.",
]


async def test_the_price_before_a_time_goes_without_the_card_number() -> None:
    history = _told("Tez tugayapti", INVITED)
    assert await _sent(PRICED, "Narxi qancha?", history) == [
        PRICED[0],
        "Klinikaga kela olasizmi?",
    ]
    # How to pay, or a time already offered: the number stays.
    assert await _sent(PRICED, "Kartangizni bering, to'layman", history) == PRICED
    timed = _told("Tez tugayapti", "Ertaga 09:00 da bo'sh vaqt bor. Kela olasizmi?")
    assert "9860" in " ".join(await _sent(PRICED, "Narxi qancha?", timed))


def test_the_rules_say_it() -> None:
    system = system_prompt("sultonbek", now_local=NOW, slots=SLOTS, cards_sent=[], about="")
    assert "Avval bir-ikki narsani so'rab olay" in system
