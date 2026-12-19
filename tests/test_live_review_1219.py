"""Asad's voice note of 2026-12-18 21:08 about "Massa" (weight gain), and the
chats of 2026-12-18/19."""

import pytest

from app.services.agent import weight_gain
from app.services.agent.model import Answer, load_profile
from app.services.agent.steps import _said_before, next_step, not_for_them, step_problems
from app.services.agent.wording import latin_slips_to_cyrillic
from tests.agent_support import Scripted, answer_to

LINE = weight_gain.LINE["uz-latn"]
NAME = weight_gain.NAME["uz-latn"]
OFFER = weight_gain.OFFER["uz-latn"]
INTRO = "Assalomu alaykum. Men doktor Sultonbekning administratoriman, ismim D."

# Live, 2026-12-18 16:11 (Abdullox, Namangan), up to the message Asad meant.
ABDULLOX = [
    {"role": "user", "content": "Massa"},
    {"role": "assistant", "content": f"{INTRO}\n\nSizga qanday yordam bera olamiz?"},
    {"role": "user", "content": "74 ves menda"},
    {"role": "assistant", "content": "Tushunarli. Sizni nima bezovta qilyapti?"},
]

FAR_AWAY = (
    "Siz uzoqda ekansiz. Doktor ko'rigiga klinikaga kelsangiz yaxshi — doktor hammasini aniq"
    " ko'radi; kela olmasangiz, video qo'ng'iroq orqali onlayn konsultatsiya ham bor. Sizga qaysi"
    " biri qulay?"
)

# --- the topic ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "wrote",
    [
        "Massa",
        "Масса",
        "Massa nabor darsligini tashaberaman deb yozibsizlar",
        "Ves olgani",
        "vazn olmoqchiman",
        "Хочу набрать массу",
        "набор мышечной массы",
        "mushak o'stirmoqchiman",
    ],
)
def test_weight_and_muscle_are_this_topic(wrote: str) -> None:
    assert weight_gain.in_conversation([], wrote)


@pytest.mark.parametrize(
    "wrote",
    [
        "prostata massaji kerak",
        "массаж простаты",
        "74 ves menda",
        "Massa olmoqchiman, lekin erektsiya ham sust",
        "o'g'lim massa olmoqchi",
        "16 yoshman massa olmoqchiman",
    ],
)
def test_other_conversations_are_not(wrote: str) -> None:
    assert not weight_gain.in_conversation([], wrote)


def test_no_anamnesis_of_an_illness_for_it() -> None:
    assert not_for_them(ABDULLOX, "Ves olgani") == {"age", "since", "treated"}
    assert not_for_them([], "Bu holat 2 yildan beri") == set()


# --- the first reply: the doctor's line and the name ---------------------------------------


def test_the_one_word_massa_gets_the_line_and_the_name() -> None:
    answer = Answer(messages=[INTRO, "Sizga qanday yordam bera olamiz?"])
    weight_gain.keep_to_it(answer, [], "Massa", "uz-latn")
    assert answer.messages == [INTRO, LINE, NAME]


def test_asads_case_gets_the_line_not_the_questionnaire() -> None:
    """Asad: after "Ves olgani" -- the doctor gives the advice in an online or
    offline consultation, then the name."""
    answer = Answer(
        messages=[
            "Tushunarli. Bunday holatlar doktorda davolanadi.",
            "Hozir biror gormon yoki dori ichyapsizmi?",
        ]
    )
    weight_gain.keep_to_it(answer, ABDULLOX, "Ves olgani", "uz-latn")
    assert answer.messages == [LINE, NAME]


def test_the_line_goes_before_the_name_question() -> None:
    answer = Answer(messages=[NAME])
    weight_gain.keep_to_it(answer, ABDULLOX, "Ves olgani", "uz-latn")
    assert answer.messages == [LINE, NAME]


def test_in_cyrillic() -> None:
    answer = Answer(messages=["Сизга қандай ёрдам бера оламиз?"])
    weight_gain.keep_to_it(answer, [], "Масса олмоқчиман", "uz-cyrl")
    assert answer.messages == [weight_gain.LINE["uz-cyrl"], weight_gain.NAME["uz-cyrl"]]


def test_the_name_question_is_the_next_step_not_the_age() -> None:
    answer = Answer(messages=["Yoshingiz nechada?"])
    problems = step_problems(answer, ABDULLOX, [], False, False, "Ves olgani")
    assert "not_for_them" in problems and "name" in problems["not_for_them"]


# --- then the place, then Asad's offer -------------------------------------------------------

NAMED = [
    *ABDULLOX,
    {"role": "user", "content": "Ves olgani"},
    {"role": "assistant", "content": f"{LINE}\n\n{NAME}"},
    {"role": "user", "content": "Abdullox"},
    {"role": "assistant", "content": "Abdullox, qayerdansiz?"},
]


def test_after_the_name_comes_the_place() -> None:
    answer = Answer(messages=["Tushunarli."], known={"name": "Abdullox"})
    assert next_step(answer, NAMED[:-1], "Abdullox") == "place"


def test_after_the_place_the_offer_in_asads_words() -> None:
    answer = Answer(messages=["Tushunarli. Bunday holatlar doktorda davolanadi.", FAR_AWAY])
    weight_gain.keep_to_it(answer, NAMED, "Namangandan", "uz-latn")
    assert answer.messages == [OFFER]


def test_a_tashkent_patient_gets_the_same_offer() -> None:
    invite = (
        "Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz — ko'rikda doktor hammasini"
        " aniq ko'rib, to'g'ri davolash rejasini tuzadi. Kela olasizmi?"
    )
    answer = Answer(messages=[invite])
    weight_gain.keep_to_it(answer, NAMED, "Toshkentdan", "uz-latn")
    assert answer.messages == [OFFER]


def test_once_offered_the_next_steps_are_left_alone() -> None:
    offered = [
        *NAMED,
        {"role": "user", "content": "Namangan"},
        {"role": "assistant", "content": OFFER},
    ]
    day_or_evening = (
        "Bizda kunduzgi (09:00–16:00) va kechki (19:00–22:00) onlayn konsultatsiya bor. Sizga"
        " qaysi biri qulay?"
    )
    answer = Answer(messages=[day_or_evening])
    weight_gain.keep_to_it(answer, offered, "Onlayn", "uz-latn")
    assert answer.messages == [day_or_evening]


async def test_the_whole_reply_to_massa() -> None:
    model = Scripted({"messages": ["Sizga qanday yordam bera olamiz?"]})
    answer = await answer_to(model, "Massa", first=True)
    assert answer is not None and answer.messages == [INTRO, LINE, NAME]
    assert "MASSA" in model.systems[0]


async def test_the_whole_reply_after_the_place() -> None:
    model = Scripted({"messages": [FAR_AWAY], "known": {"name": "Abdullox", "place": "Namangan"}})
    answer = await answer_to(model, "Namangandan", NAMED)
    assert answer is not None and answer.messages == [OFFER]


def test_the_rules_tell_it_too() -> None:
    rules, services = load_profile("sultonbek")
    assert "Massa" in rules and "Telegramda video qo'ng'iroq" in rules
    assert "набор мышц" in services


# --- the offer sent twice, the second time behind "Tushunarli." ---------------------------


def test_a_line_behind_an_acknowledgement_is_said_before() -> None:
    """Live, 2026-12-18 16:17: the clinic-or-online offer word for word again."""
    first = "Tushunarli. Bunday holatlar doktorda davolanadi.\n\n" + FAR_AWAY
    answer = Answer(messages=["Tushunarli. " + FAR_AWAY])
    assert _said_before(answer, [first]) == answer.messages


# --- a Latin word opening a Cyrillic sentence ---------------------------------------------


@pytest.mark.parametrize(
    ("wrote", "fixed"),
    [
        ("Videodagi қайси масала бўйича ёзяпсиз?", "Видеодаги қайси масала бўйича ёзяпсиз?"),
        ("Тушунарли. Operatsiya керак бўлса", "Тушунарли. Операция керак бўлса"),
    ],
)
def test_a_latin_opening_is_made_cyrillic(wrote: str, fixed: str) -> None:
    assert latin_slips_to_cyrillic(wrote) == fixed


@pytest.mark.parametrize(
    "kept",
    [
        "Раҳмат, Giyosbek. Администраторимиз боғланади.",
        "Манзил: Тошкент шаҳри, Шайхонтоҳур тумани, City Med | Ferti Centr. Беруний яқин.",
        "Telegram каналида бор.",
        "Тўлов учун карта: 9860 1501 1048 3446 (Sultonbek Norkuziev).",
        "Micro-TESE операцияси бор.",
    ],
)
def test_names_and_services_stay_in_latin(kept: str) -> None:
    assert latin_slips_to_cyrillic(kept) == kept


# --- the local model's slips, 2026-12-19 ------------------------------------------------


def test_the_latin_o_and_g_in_cyrillic_are_made_cyrillic() -> None:
    from app.services.agent.wording import tidy_cyrillic

    wrote = "Доктор Султонбекнинг о'злари билан, о'зингизга, бо'лади, тог'ри"
    assert tidy_cyrillic(wrote) == "Доктор Султонбекнинг ўзлари билан, ўзингизга, бўлади, тоғри"


async def test_the_name_in_brackets_loses_them() -> None:
    model = Scripted({"messages": ["<Abdullox>, qayerdansiz?"]})
    answer = await answer_to(model, "Abdullox", NAMED[:-1])
    assert answer is not None and answer.messages == ["Abdullox, qayerdansiz?"]


def test_the_note_gives_the_lines_in_the_patients_alphabet() -> None:
    note = weight_gain.note([], "Масса", "uz-cyrl")
    assert weight_gain.LINE["uz-cyrl"] in note and weight_gain.OFFER["uz-cyrl"] in note
