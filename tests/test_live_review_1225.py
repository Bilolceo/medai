"""The chats of 2026-12-24/25, read after the 12-24 deploy: an infertile
patient from Andijan was told "the first visit must be at the clinic" and
offered online in the next sentence, then sold the evening call; a pasted reel
link turned a Cyrillic chat's last line Latin; "лигаентотомия"."""

import pytest

from app.services.agent.after_price import CLOSING
from app.services.agent.far_place import (
    CLINIC_LINE,
    FAR_LINE,
    far_told_of_online,
    infertility_at_the_clinic,
)
from app.services.agent.model import Answer
from app.services.agent.wording import tidy_cyrillic
from app.services.language import conversation_script

CHILDLESS = "Мен 5 йл болди фарзантли болмадим анализм бор текширип лечение клп Бера оласзми"
HISTORY = [
    {"role": "user", "content": CHILDLESS},
    {"role": "assistant", "content": "Ёшингиз нечада?"},
    {"role": "user", "content": "31 да"},
    {"role": "assistant", "content": "Қаердансиз?"},
]


def test_a_childless_patient_from_afar_is_not_offered_online_after_the_clinic_line() -> None:
    answer = Answer(messages=[CLINIC_LINE["uz-cyrl"]])
    far_told_of_online(answer, HISTORY, [], "Андижанданман", "uz-cyrl")
    infertility_at_the_clinic(answer, HISTORY, "Андижанданман", "uz-cyrl")
    assert answer.messages == [CLINIC_LINE["uz-cyrl"]]


def test_online_offered_to_him_as_an_equal_choice_becomes_the_clinic_line() -> None:
    answer = Answer(messages=[FAR_LINE["uz-cyrl"]])
    infertility_at_the_clinic(answer, HISTORY, "Андижанданман", "uz-cyrl")
    assert answer.messages == [CLINIC_LINE["uz-cyrl"]]


def test_the_clinic_only_line_is_left_alone_whatever_the_complaint() -> None:
    for script in ("uz-latn", "uz-cyrl", "ru"):
        answer = Answer(messages=[CLINIC_LINE[script]])
        far_told_of_online(answer, [], [], "Andijondanman", script)
        assert answer.messages == [CLINIC_LINE[script]]


def test_any_other_patient_from_afar_still_hears_of_online() -> None:
    invite = "Доктор кўригига клиникага келишингизни тавсия қиламиз. Кела оласизми?"
    history = [{"role": "user", "content": "Эрта бушаниш бор"}]
    answer = Answer(messages=[invite])
    far_told_of_online(answer, history, [], "Андижанданман", "uz-cyrl")
    assert "онлайн" in " ".join(answer.messages)


@pytest.mark.parametrize(
    "words",
    [
        CHILDLESS,
        "farzantli bolmadik 3 yil",
        "фарзанд йк 4 йилдан бери",
        "farzand bo'lmayapti",
        "farzandimiz yoʻq",
    ],
)
def test_the_ways_patients_write_it(words: str) -> None:
    answer = Answer(messages=[FAR_LINE["uz-latn"]])
    infertility_at_the_clinic(answer, [{"role": "user", "content": words}], "Buxoro", "uz-latn")
    assert answer.messages == [CLINIC_LINE["uz-latn"]]


def test_a_question_about_harm_to_children_is_not_infertility() -> None:
    answer = Answer(messages=[FAR_LINE["uz-latn"]])
    history = [{"role": "user", "content": "Farzandlarga zarari bormi?"}]
    infertility_at_the_clinic(answer, history, "Buxoro", "uz-latn")
    assert answer.messages == [FAR_LINE["uz-latn"]]


def test_a_pasted_link_does_not_change_the_alphabet() -> None:
    history = [
        {"role": "user", "content": "Салом алекм нархи канча"},
        {"role": "assistant", "content": "Қайси операция нархи керак?"},
    ]
    link = "https://www.instagram.com/reel/Dg4opnyg0ZU/?hvrq=eGVyam5xd3Focm01"
    for message in (f"{link}\nШуни", link):
        script = conversation_script(history, message)
        assert script == "uz-cyrl"
        assert CLOSING[script].startswith("Саволларингиз")


def test_ligamentotomy_is_spelled_right() -> None:
    assert tidy_cyrillic("учун лигаентотомия — 12") == "учун лигаментотомия — 12"
    assert tidy_cyrillic("Лигаментотомия") == "Лигаментотомия"
