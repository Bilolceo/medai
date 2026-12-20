"""The full audit of the agent's live chats, 2026-12-14..20 (328
conversations, the owner's request of 2026-12-20): what the bot still got
wrong after the last deploys."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.message import MessageSender
from app.services import agent
from app.services.agent.contact import no_number_thanked
from app.services.agent.model import Answer, load_profile
from app.services.agent.moment import CROSSED, crossed_in_flight
from app.services.agent.offered_times import far_not_soon, no_false_tomorrow, wrong_times
from app.services.agent.said_again import not_said_again
from app.services.agent.wording import tidy_cyrillic, with_introduction
from app.services.appointment import CLINIC_TIMEZONE
from app.services.conversation import without_crossed
from tests.agent_support import IMAGES, Scripted

# Sunday the 20th, the afternoon of the chats.
NOW = datetime(2026, 12, 20, 14, 15, tzinfo=CLINIC_TIMEZONE)
WEDNESDAY = datetime(2026, 12, 23, tzinfo=CLINIC_TIMEZONE)


def _at(day: datetime, *times: str) -> list[datetime]:
    return [day.replace(hour=int(t[:2]), minute=int(t[3:])) for t in times]


# The 23rd as the book had it: 09:00, 11:00 and 12:30 free.
SLOTS = [
    *_at(NOW + timedelta(days=1), "09:00", "10:00"),
    *_at(NOW + timedelta(days=2), "09:30"),
    *_at(WEDNESDAY, "09:00", "11:00", "12:30"),
]


# --- the alphabet and spelling ---------------------------------------------------------------


def test_a_latin_syllable_before_cyrillic_is_made_cyrillic() -> None:
    fixed = tidy_cyrillic("Москвада филиалимиз бор-yo'қлигини администраторимиз аниқ айтади.")
    assert "бор-йўқлигини" in fixed
    assert "yo" not in fixed


@pytest.mark.parametrize(
    ("wrote", "fixed"),
    [
        ("Масквада филиалимиз йўқ.", "Москвада филиалимиз йўқ."),
        ("Кундизги консультация нархи", "Кундузги консультация нархи"),
        ("Ва алейкум ассалом.", "Ва алайкум ассалом."),
        ("Va aleykum assalom.", "Va alaykum assalom."),
        ("12 000 АҚШ долари", "12 000 АҚШ доллари"),
        ("чек расмини юбурсангиз", "чек расмини юборсангиз"),
        ("Олчамни доктор кўрикда баҳолайди.", "Ўлчамни доктор кўрикда баҳолайди."),
    ],
)
def test_the_models_misspellings_are_corrected(wrote: str, fixed: str) -> None:
    assert tidy_cyrillic(wrote) == fixed


# --- the greeting ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("wrote", "script", "hello"),
    [
        ("Ассалам алейкум", "uz-cyrl", "Ва алайкум ассалом."),
        ("Ассаламу алейкум", "uz-cyrl", "Ва алайкум ассалом."),
        ("Ассалоому алейкум", "uz-cyrl", "Ва алайкум ассалом."),
        ("Ва алейкум ассолом ёшим 56", "uz-cyrl", "Ва алайкум ассалом."),
        ("Asalom aleykum doktor", "uz-latn", "Va alaykum assalom."),
        ("Asalomalekum aka", "uz-latn", "Va alaykum assalom."),
        ("Slm narxi qancha", "uz-latn", "Va alaykum assalom."),
        ("Salomatligim yaxshi emas", "uz-latn", "Assalomu alaykum."),
        ("Импилант неча пул екан", "uz-cyrl", "Ассалому алайкум."),
    ],
)
def test_every_spelling_of_a_greeting_is_answered_as_one(
    wrote: str, script: str, hello: str
) -> None:
    answer = Answer(messages=["Қачондан бери бор?" if script == "uz-cyrl" else "Narxi qancha?"])
    with_introduction(answer, "sultonbek", wrote, script)
    assert answer.messages[0].startswith(hello)


# --- a number that is not one ----------------------------------------------------------------

NOT_WHOLE = "Рақам тўлиқ эмасга ўхшайди. Илтимос, текшириб, тўлиқ ёзиб юборинг."


def test_four_digits_are_not_thanked_for() -> None:
    answer = Answer(messages=["Раҳмат, рақамингизни олдим. Администраторимиз шу рақамга ёзади."])
    no_number_thanked(answer, [], "0660 шу номер Билан богланса боладми", "uz-cyrl")
    assert answer.messages == [NOT_WHOLE]
    assert answer.lead is None


def test_four_digits_thanked_by_their_digits_are_not() -> None:
    answer = Answer(messages=["Rahmat, 0660 ni oldim. Jasur, qayerdansiz?"])
    no_number_thanked(answer, [], "0660", "uz-latn")
    assert answer.messages == [
        "Raqam to'liq emasga o'xshaydi. Iltimos, tekshirib, to'liq yozib yuboring."
    ]


@pytest.mark.parametrize(
    "said",
    ["Dushanba 09:00 ga yozib qo'ydim.", "23-чи 10:00 га ёзиб қўйдим.", "Narxi 330 000 so'm."],
)
def test_a_time_or_a_price_is_not_a_number_thanked_for(said: str) -> None:
    answer = Answer(messages=[said])
    no_number_thanked(answer, [], "0660", "uz-latn")
    assert answer.messages == [said]


def test_a_whole_number_is_thanked_for() -> None:
    said = "Раҳмат, рақамингизни олдим. Администраторимиз шу рақамга ёзади."
    answer = Answer(messages=[said])
    no_number_thanked(answer, [], "94 844 73 70 шу номер", "uz-cyrl")
    assert answer.messages == [said]


def test_a_number_given_before_is_thanked_for() -> None:
    said = "Рақамингизни олдим. Чек расмини юборсангиз, 10:00 га ёзиб қўяман."
    answer = Answer(messages=[said])
    history: list[Any] = [{"role": "user", "content": "+998 94 844 73 70"}]
    no_number_thanked(answer, history, "10 ларда", "uz-cyrl")
    assert answer.messages == [said]


# --- days and times --------------------------------------------------------------------------


def test_ertaga_beside_another_date_goes() -> None:
    said = "Чек расмини юборсангиз, 23-чи эртага 10:00 га ёзиб қўяман."
    answer = Answer(messages=[said])
    no_false_tomorrow(answer, NOW)
    assert answer.messages == ["Чек расмини юборсангиз, 23-чи 10:00 га ёзиб қўяман."]


@pytest.mark.parametrize(
    "said",
    [
        "Ertaga 21-dekabr 09:00 da bo'sh vaqt bor.",
        "Эртага душанба 09:00 да бўш вақт бор.",
        "Эртага 09:00 да бўш вақт бор.",
    ],
)
def test_ertaga_that_is_tomorrow_stays(said: str) -> None:
    answer = Answer(messages=[said])
    no_false_tomorrow(answer, NOW)
    assert answer.messages == [said]


def test_ertaga_beside_another_weekday_goes() -> None:
    answer = Answer(messages=["Ertaga seshanba 09:30 da bo'sh vaqt bor."])
    no_false_tomorrow(answer, NOW)
    assert answer.messages == ["seshanba 09:30 da bo'sh vaqt bor."]


def test_a_time_the_book_does_not_have_is_caught() -> None:
    said = "Тўлаб, чек расмини юборсангиз, сизни 23-чи 10:00 га ёзиб қўяман."
    assert wrong_times(Answer(messages=[said]), NOW, SLOTS, booked=False) == [
        "Wednesday 23.12 10:00"
    ]


@pytest.mark.parametrize(
    "said",
    [
        "23-чига бўш вақт бор: 09:00, 11:00 ва 12:30. Қайси бири қулай?",
        "Эртага 09:00 ва 10:00 да бўш вақт бор.",
        "09:16 бўш эмас, душанба куни 09:00 ёки 10:00 бўш.",
        "Сешанба 15:00 да бўш жой йўқ.",
        "Administratorimiz 09:00–16:00 oralig'ida qo'ng'iroq qiladi.",
        "Kechki konsultatsiya 19:00–22:00, 20:00 ga yozib qo'yaman.",
    ],
)
def test_times_the_book_has_or_not_offered_are_left(said: str) -> None:
    assert wrong_times(Answer(messages=[said]), NOW, SLOTS, booked=False) == []


def test_a_booked_patients_own_time_is_left() -> None:
    answer = Answer(messages=["Сиз 23-чи 10:00 га ёзилгансиз."])
    assert wrong_times(answer, NOW, SLOTS, booked=True) == []


async def test_a_time_not_free_is_corrected_by_the_model() -> None:
    model = Scripted(
        {"messages": ["Яхши, 23-чи 10:00 га ёзиб қўйишим мумкин."]},
        {"messages": ["23-чи 10:00 банд экан. 11:00 да бўш вақт бор, шу вақтга кела оласизми?"]},
    )
    history: list[Any] = [
        {"role": "user", "content": "23 чига мужал киляпман"},
        {
            "role": "assistant",
            "content": "23-чига бўш вақт бор: 09:00, 11:00 ва 12:30. Қайси бири қулай?",
        },
    ]
    answer = await agent.decide(
        model,
        profile="sultonbek",
        user_message="Уйдан соати6 тиларга чиесам 10 ларда кабулда буламан",
        history=history,
        now_local=NOW,
        slots=SLOTS,
        images=IMAGES,
        script="uz-cyrl",
    )
    assert answer is not None
    assert "11:00" in " ".join(answer.messages)
    correction = str(model.seen[-1][-1]["content"])
    assert "Wednesday 23.12 10:00" in correction
    assert "09:00, 11:00, 12:30" in correction


# --- a patient who is far ---------------------------------------------------------------------

FAR = (
    "Понял. Вы далеко, поэтому доктору лучше сначала посмотреть вас на месте."
    " Когда сможете приехать в Ташкент?"
)


def test_far_away_gets_no_tomorrow() -> None:
    answer = Answer(
        messages=[
            "Завтра есть 09:00 и 10:00, во вторник 09:30 тоже свободно. Во сколько вам удобно?"
        ]
    )
    far_not_soon(answer, [FAR], ["Ноокенский район", "На сколько это хорошо"], NOW, "ru")
    assert answer.messages == ["В какой день сможете быть в Ташкенте?"]


def test_far_away_keeps_what_came_before_the_times() -> None:
    answer = Answer(
        messages=[
            "Усулни доктор кўрикда айтади.",
            "Эртага 09:00 да бўш вақт бор. Шу вақтга кела оласизми?",
        ]
    )
    far_not_soon(answer, ["Сиз узоқда экансиз. Доктор кўригига…"], ["3 соатча"], NOW, "uz-cyrl")
    assert answer.messages == ["Усулни доктор кўрикда айтади.", "Тошкентга қайси куни кела оласиз?"]


@pytest.mark.parametrize(
    "patient",
    [
        ["23 чига мужал киляпман"],
        ["Ertaga kela olaman"],
        ["onlayn qulay"],
    ],
)
def test_far_away_who_named_a_day_or_chose_online_gets_the_times(patient: list[str]) -> None:
    said = "Эртага 09:00 да бўш вақт бор. Шу вақтга кела оласизми?"
    answer = Answer(messages=[said])
    far_not_soon(answer, ["Сиз узоқда экансиз."], patient, NOW, "uz-cyrl")
    assert answer.messages == [said]


def test_near_gets_the_times() -> None:
    said = "Ertaga 09:00 da bo'sh vaqt bor."
    answer = Answer(messages=[said])
    far_not_soon(answer, ["Ism, qayerdansiz?"], ["Toshkentdan"], NOW, "uz-latn")
    assert answer.messages == [said]


# --- a message that crossed the reply in flight -----------------------------------------------

ASKED = "Тушунарли. Исмингиз нима, сизга қандай мурожаат қилсам бўлади?"


def test_the_crossed_message_moves_after_the_reply() -> None:
    turns: list[Any] = [
        {"role": "user", "content": "Олчам бойча"},
        {"role": "user", "content": "Хозирги узинлги 15"},
        {"role": "assistant", "content": ASKED},
    ]
    assert without_crossed(turns, "Хозирги узинлги 15") == [turns[0], turns[2]]


def test_history_is_left_when_nothing_crossed() -> None:
    turns: list[Any] = [
        {"role": "user", "content": "Олчам бойча"},
        {"role": "assistant", "content": ASKED},
    ]
    assert without_crossed(turns, "Хозирги узинлги 15") == turns


def _row(sender: MessageSender, seconds: int) -> Any:
    return SimpleNamespace(sender=sender, created_at=NOW + timedelta(seconds=seconds))


def test_a_message_older_than_the_last_reply_crossed_it() -> None:
    rows = [
        _row(MessageSender.BOT, 12),
        _row(MessageSender.PATIENT, 11),
        _row(MessageSender.PATIENT, -7),
    ]
    assert CROSSED in crossed_in_flight(rows)


@pytest.mark.parametrize(
    "rows",
    [
        [_row(MessageSender.PATIENT, 30), _row(MessageSender.BOT, 12)],
        [_row(MessageSender.BOT, 600), _row(MessageSender.PATIENT, 0)],
        [_row(MessageSender.PATIENT, 0)],
    ],
)
def test_a_message_after_the_reply_did_not(rows: list[Any]) -> None:
    assert crossed_in_flight(rows) == ""


SIZE = "Ўлчамни доктор кўрикда баҳолаб, қайси усул тўғри келишини айтади."


def test_a_crossed_question_is_not_asked_again() -> None:
    answer = Answer(messages=[f"{SIZE} Исмингиз нима, сизга қандай мурожаат қилсам бўлади?"])
    not_said_again(answer, [ASKED], "Хозирги узинлги 15", crossed=True)
    assert answer.messages == [SIZE]


def test_an_unanswered_question_may_be_asked_again_otherwise() -> None:
    said = f"{SIZE} Исмингиз нима, сизга қандай мурожаат қилсам бўлади?"
    answer = Answer(messages=[said])
    not_said_again(answer, [ASKED], "Хозирги узинлги 15")
    assert answer.messages == [said]


def test_a_crossed_time_offer_is_kept() -> None:
    said = "Эртага 09:00 да бўш вақт бор. Шу вақтга кела оласизми?"
    answer = Answer(messages=[said])
    not_said_again(answer, [said], "Ha", crossed=True)
    assert answer.messages[0].startswith("Эртага 09:00 да бўш вақт бор.")


# --- the rules ---------------------------------------------------------------------------------


def test_the_rules_forbid_promises_and_keep_enlargement_priced() -> None:
    rules = load_profile("sultonbek")[0]
    assert "Буни доктор кўрикда сизни кўриб айтади." in rules
    assert 'never "kattalashtirish narxini doktor ko\'rikda aytadi"' in rules
    assert "unda nimaga reklama qilgan?" in rules
    assert "it holds for the whole conversation" in rules


def test_far_away_keeps_the_answer_in_the_same_bubble() -> None:
    answer = Answer(
        messages=[
            "Метод доктор на осмотре скажет. Завтра есть 09:00 и 10:00. Во сколько вам удобно?"
        ]
    )
    far_not_soon(answer, [FAR], ["Хотел спросить каким методом"], NOW, "ru")
    assert answer.messages == [
        "Метод доктор на осмотре скажет.",
        "В какой день сможете быть в Ташкенте?",
    ]


def test_far_away_cut_starts_at_the_day_word() -> None:
    answer = Answer(messages=["Яхши. Эртага бўш вақтлар бор. 09:00 ёки 10:00 қулайми?"])
    far_not_soon(answer, ["Сиз узоқда экансиз."], ["Хоп"], NOW, "uz-cyrl")
    assert answer.messages == ["Яхши.", "Тошкентга қайси куни кела оласиз?"]


def test_a_list_of_days_keeps_its_ertaga() -> None:
    said = "Hozirgi bo'sh vaqtlar bugun, ertaga, shanba va dushanba kuni bor."
    answer = Answer(messages=[said])
    no_false_tomorrow(answer, NOW)
    assert answer.messages == [said]


def test_a_dotted_time_is_one_time() -> None:
    said = "Чоршанба 12.30 да бўш вақт бор."
    assert wrong_times(Answer(messages=[said]), NOW, SLOTS, booked=False) == []
    said = "Чоршанба 10.00 да бўш вақт бор."
    assert wrong_times(Answer(messages=[said]), NOW, SLOTS, booked=False) == [
        "Wednesday 23.12 10:00"
    ]
