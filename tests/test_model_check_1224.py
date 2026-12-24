"""What whole conversations on the real model showed, 2026-12-24."""

from typing import Any

import pytest

from app.services.agent.early_deferral import FIRST
from app.services.agent.far_place import CLINIC_LINE, FAR_LINE, lives_far
from app.services.agent.steps import INTAKE
from app.services.language import conversation_script, plainly_russian, uzbek_cyrillic
from tests.agent_support import Scripted, answer_to
from tests.test_questions_before_the_doctor_1223 import _sent, _told

PUT_OFF = FIRST["uz-latn"]
KNOWN = {"name": True, "place": True}
INVITED = {
    "uz-latn": "Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz — ko'rikda doktor"
    " hammasini aniq ko'rib, to'g'ri davolash rejasini tuzadi. Kela olasizmi?",
    "uz-cyrl": "Доктор кўригига клиникага келишингизни тавсия қиламиз. Кела оласизми?",
    "ru": "На осмотр к доктору лучше прийти в клинику. Сможете приехать?",
}


async def test_the_put_off_line_is_said_once() -> None:
    wrote = "Moyagim ba'zida simillab og'riydi, xavflimi?"
    for said in (
        [PUT_OFF, f"{PUT_OFF} Yoshingiz nechada?"],
        [f"{PUT_OFF} Buni doktor ko'rikda aytadi.", "Yoshingiz nechada?"],
        [f"{PUT_OFF} {PUT_OFF} Yoshingiz nechada?"],
    ):
        assert " ".join(await _sent(said, wrote)).count(PUT_OFF) == 1


async def test_the_put_off_line_is_not_for_somebody_who_asked_nothing() -> None:
    history = _told("Farzand bo'lmayapti", "Yoshingiz nechada?")
    said = [PUT_OFF, "Bu holat qachondan beri bor?"]
    assert await _sent(said, "29", history) == ["Bu holat qachondan beri bor?"]


def test_treated_before_is_known_in_the_models_own_words() -> None:
    assert INTAKE["treated"].search("Oldin biror dori ichganmisiz yoki davolanish olganmisiz?")


async def test_a_misspelt_medicine_gets_the_doctors_line() -> None:
    said = [
        "Testosteronni qayerdan va qanday olishni doktor konsultatsiyada tushuntirib beradi.",
        "Bu sizga sport uchunmi yoki biror shikoyat bo'yichami?",
    ]
    assert await _sent(said, "Menga testesterton kerak szda bormi") == said


async def test_a_card_marker_never_goes_out_as_words() -> None:
    said = ["Кундузги консультация нархи 330 000 сўм, олдиндан 165 000 сўм. 📎 day"]
    sent = " ".join(await _sent(said, "Консультация нархи канча", script="uz-cyrl"))
    assert "330 000" in sent and "📎" not in sent and "дай" not in sent


async def test_a_russian_is_not_answered_in_uzbek() -> None:
    uzbek = ["Кечикканимиз учун узр. Чек расми ёки рақамингизни юборинг, қўнғироқ қиламиз."]
    russian = ["Извините за задержку. Пришлите фото чека или ваш номер."]
    model = Scripted({"messages": uzbek}, {"messages": russian})
    answer = await answer_to(model, "Вы вообще отвечаете?! Мне нужен врач", [], script="ru")
    assert answer is not None
    assert "Извините" in " ".join(answer.messages) and "узр" not in " ".join(answer.messages)
    assert not uzbek_cyrillic("Консультация стоит 330 000 сўм.")
    # Kyrgyz patients, live: not rewritten in Russian.
    assert not plainly_russian("Кыргызстан Джалал-Абад")
    assert not plainly_russian("Процедура баасы канча сом Консультация берип койгулачы")


def test_a_place_does_not_turn_the_conversation_russian() -> None:
    history: list[Any] = [{"role": "user", "content": "Паски кисмим огрияпти моякларда огрик бор"}]
    assert conversation_script(history, "Сырдаре") == "uz-cyrl"
    russian: list[Any] = [{"role": "user", "content": "Здравствуйте, сколько стоит приём?"}]
    assert conversation_script(russian, "Сырдарья") == "ru"


@pytest.mark.parametrize(
    ("place", "script"),
    [("Фаргона", "uz-cyrl"), ("Samarqanddanman", "uz-latn"), ("Из Самарканда", "ru")],
)
async def test_online_is_named_to_the_far_away(place: str, script: str) -> None:
    history = _told("Prostatit bor", "Ismingiz nima?", "Ali", "Ali, qayerdansiz?")
    model = Scripted({"messages": [INVITED[script]], "known": KNOWN})
    answer = await answer_to(model, place, history, script=script)
    assert answer is not None and answer.messages == [FAR_LINE[script]]


@pytest.mark.parametrize(
    ("complaint", "place"),
    [
        ("Prostatit bor", "Toshkentdan"),
        ("2 yildan beri farzand bo'lmayapti", "Qarshi"),
        ("O'g'lim 12 yoshda, vazni ortiqcha", "Namangandan"),
        ("Prostatit bor, Toshkentga boraman", "Buxorodan"),
    ],
)
async def test_the_plain_invitation_stays(complaint: str, place: str) -> None:
    history = _told(complaint, "Ismingiz nima?", "Ali", "Ali, qayerdansiz?")
    model = Scripted({"messages": [INVITED["uz-latn"]], "known": KNOWN})
    answer = await answer_to(model, place, history)
    assert answer is not None and answer.messages == [INVITED["uz-latn"]]


def test_the_last_place_named_counts() -> None:
    assert lives_far(["Andijonlikman"])
    assert not lives_far(["Andijonlikman", "Hozir Toshkentdaman"])
    assert not lives_far(["Tez bo'shanish bor"])


async def test_infertility_from_afar_comes_to_the_clinic_first() -> None:
    history = _told("2 yildan beri farzand bo'lmayapti", "Ismingiz nima?", "Ali", "Qayerdansiz?")
    said = ["Tushunarli.", FAR_LINE["uz-latn"]]
    model = Scripted({"messages": said, "known": KNOWN})
    answer = await answer_to(model, "Qarshi", history)
    assert answer is not None and answer.messages[-1] == CLINIC_LINE["uz-latn"]
    # They cannot come: online stays.
    model = Scripted({"messages": said, "known": KNOWN})
    answer = await answer_to(model, "Qarshidanman, kela olmayman", history)
    assert answer is not None and answer.messages[-1] == FAR_LINE["uz-latn"]


async def test_a_question_about_children_is_not_infertility() -> None:
    history = _told("Xlamidiya farzandlarga zararmi?", "Ismingiz nima?", "Ali", "Qayerdansiz?")
    model = Scripted({"messages": [INVITED["uz-latn"]], "known": KNOWN})
    answer = await answer_to(model, "Samarqand", history)
    assert answer is not None and answer.messages == [FAR_LINE["uz-latn"]]


async def test_not_said_to_be_harmless_to_children() -> None:
    history = _told("Xlamidiya chiqdi", "Ismingiz nima?", "Ali", "Ali, qayerdansiz?")
    said = ["Farzandlarga o'zi yuqmaydi. Kela olasizmi?"]
    model = Scripted({"messages": said, "known": KNOWN})
    answer = await answer_to(model, "Toshkent", history)
    assert answer is not None and "yuqmaydi" not in " ".join(answer.messages)
