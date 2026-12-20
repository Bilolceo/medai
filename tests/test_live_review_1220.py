"""The doctor's side, 2026-12-20 13:58 (forwarded by Asad): a family from
Khorezm asked for Tuesday after lunch and was told "сешанба куни 15:00 да
қабул йўқ" while the afternoon was free ("joy bor yoki joy yo'q deb yozadi,
konsultatsiya olmayapti"); and a patient asking for a number must get it at
once ("operatorimiz bilan gaplashishingiz mumkin"), never "bera olmayman"."""

from datetime import datetime, timedelta

import pytest

from app.services import agent
from app.services.agent.contact import asks_our_number
from app.services.agent.model import Answer, _book
from app.services.agent.steps import _too_early
from app.services.agent.wishes import names_a_day, wanted_visit, wish_notes
from app.services.appointment import CLINIC_TIMEZONE
from tests.agent_support import IMAGES, Scripted

# Sunday, when the family wrote.
NOW = datetime(2026, 12, 20, 13, 38, tzinfo=CLINIC_TIMEZONE)
TUESDAY = datetime(2026, 12, 22, tzinfo=CLINIC_TIMEZONE)


def _day(day: datetime, start: str = "09:00", end: str = "15:30") -> list[datetime]:
    h, m = map(int, start.split(":"))
    t = day.replace(hour=h, minute=m)
    last = day.replace(hour=int(end[:2]), minute=int(end[3:]))
    out = []
    while t <= last:
        out.append(t)
        t += timedelta(minutes=30)
    return out


# Monday to Saturday of the coming week, every 30 minutes, 09:00–15:30.
SLOTS = [s for n in range(1, 7) for s in _day(NOW + timedelta(days=n))]

FIRST = (
    "Ассалому алайкум, ку́рикка фарзандларимни олиб бормокчи эдим, шунга сешанба кунига абеддан"
    " кейинги вактга кабул кила оласизми, агар имкони бу́лса манзил локация берсангиз,"
)
SECOND = (
    "Валайкум ассалом, биз Хоразмдан сешанба куни абеддан кейин соат 15.00 да Тошкентга келамиз,"
    " шунга абеддан кейинга бормокчи эдик, фарзандларим, 2012 - 2013 йилларда тугилган"
)


# --- the book ------------------------------------------------------------------------------


def test_the_book_shows_every_free_time_of_every_day() -> None:
    book = _book(SLOTS, NOW)
    assert "- TOMORROW (ertaga): 09:00–15:30" in book
    assert "- Tuesday 2026-12-22: 09:00–15:30" in book
    assert "- Saturday 2026-12-26: 09:00–15:30" in book
    assert "every 30 minutes" in book


def test_a_taken_time_splits_the_range() -> None:
    slots = [s for s in _day(TUESDAY) if f"{s:%H:%M}" not in ("11:00", "11:30")]
    book = _book(slots, NOW)
    assert "- Tuesday 2026-12-22: 09:00–10:30, 12:00–15:30" in book


def test_a_lone_time_is_said_alone() -> None:
    slots = [TUESDAY.replace(hour=9), TUESDAY.replace(hour=15, minute=30)]
    assert "- Tuesday 2026-12-22: 09:00, 15:30" in _book(slots, NOW)


# --- a day named ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("wrote", "after"),
    [
        (FIRST, "13:00"),
        (SECOND, "15:00"),
        ("seshanba kuni kelsam bo'ladimi", None),
        ("Seshanba bo'sh joy bormi?", None),
        ("Можно во вторник прийти после обеда?", "13:00"),
    ],
)
def test_a_weekday_with_coming_is_a_day_asked(wrote: str, after: str | None) -> None:
    assert names_a_day(wrote)
    found = wanted_visit(wrote, NOW)
    assert found is not None
    day, hour = found
    assert day.date() == TUESDAY.date()
    assert hour == after


@pytest.mark.parametrize(
    "wrote",
    [
        "seshanba kuni kela olmayman",
        "Seshanba kuni ishim bor",
        "dushanba kuni keldim, hech kim yo'q edi",
        "shanba kuni operatsiya qildirdim",
        "Assalomu alaykum, ereksiya muammosi bor",
    ],
)
def test_other_weekday_words_are_not(wrote: str) -> None:
    assert not names_a_day(wrote)


def test_yakshanba_is_not_shanba() -> None:
    found = wanted_visit("shanba kuni kelaman", NOW)
    assert found is not None and found[0].weekday() == 5
    assert wanted_visit("yakshanba kuni dam olasizlarmi", NOW) is None


def test_the_free_afternoon_is_offered_not_refused() -> None:
    # They reach Tashkent at 15:00, so 15:00 itself is too early (real model
    # offered it, 2026-12-20).
    note = wish_notes([], SECOND, NOW, SLOTS, booked=False)
    assert "Tuesday 2026-12-22, arriving in Tashkent at 15:00" in note
    assert "Free then: 15:30." in note
    assert "Never say that day has no free time" in note


@pytest.mark.parametrize(
    "wrote",
    [
        "seshanba kuni soat 15:00 da Toshkentga yetib kelaman, o'sha kuni qabulga yozib qo'ysangiz",
        "во вторник приедем в 15:00, можно записаться?",
    ],
)
def test_an_arrival_hour_is_not_offered(wrote: str) -> None:
    note = wish_notes([], wrote, NOW, SLOTS, booked=False)
    assert "arriving in Tashkent at 15:00" in note
    assert "Free then: 15:30." in note


def test_coming_to_the_clinic_at_an_hour_keeps_that_hour() -> None:
    note = wish_notes([], "seshanba kuni soat 15:00 da kelsam bo'ladimi?", NOW, SLOTS, booked=False)
    assert "Tuesday 2026-12-22 from 15:00" in note
    assert "Free then: 15:00, 15:30." in note


def test_nothing_free_after_their_hour_brings_the_next_day() -> None:
    slots = [s for s in SLOTS if not (s.date() == TUESDAY.date() and s.hour >= 13)]
    note = wish_notes([], SECOND, NOW, slots, booked=False)
    assert "Nothing is free then" in note
    assert "Wednesday 23.12 09:00" in note and "Wednesday 23.12 09:30" in note
    assert "Never only" in note


def test_a_booked_patient_gets_no_day_note() -> None:
    assert wish_notes([], SECOND, NOW, SLOTS, booked=True) == ""


def test_a_named_day_may_get_a_time_before_the_questionnaire() -> None:
    answer = Answer(
        messages=["Сешанба 15:30 да бўш жой бор экан, шу вақтга кела оласизми?"],
        known={"name": None, "place": None, "visit": None},
    )
    assert _too_early(answer, SECOND, []) == []
    # Without a day named, the order holds.
    assert _too_early(answer, "фарзандларимни олиб бормокчи эдим", []) != []


async def test_the_family_is_offered_tuesday_afternoon() -> None:
    model = Scripted(
        {
            "messages": [
                "Тушунарли. Сешанба 15:30 да бўш жой бор экан, шу вақтга кела оласизми?",
            ]
        }
    )
    history = [
        {"role": "user", "content": FIRST},
        {
            "role": "assistant",
            "content": "Ва алайкум ассалом. Мен доктор Султонбекнинг администраториман, исмим D.",
        },
    ]
    answer = await agent.decide(
        model,
        profile="sultonbek",
        user_message=SECOND,
        history=history,
        now_local=NOW,
        slots=SLOTS,
        images=IMAGES,
        script="uz-cyrl",
    )
    assert answer is not None
    assert "15:30" in " ".join(answer.messages)
    prompt = model.systems[0]
    assert "- Tuesday 2026-12-22: 09:00–15:30" in prompt
    named = "(Tuesday 2026-12-22, arriving in Tashkent at 15:00)"
    assert f"THE PATIENT ASKS TO COME ON A DAY THEY NAMED {named}" in prompt


# --- the phone number -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "wrote",
    [
        "Telefon raqamingizni bering",
        "raqam bering",
        "Nomer tashlang",
        "Doktor bilan qanday bog'lansam bo'ladi?",
        "Admin raqami bormi?",
        "Телефон рақамингиз борми",
        "рақам беринг",
        "Қандай боғлансам бўлади",
        "Дайте номер телефона",
        "Как с вами связаться?",
        "номер телефона клиники",
    ],
)
def test_asking_for_our_number(wrote: str) -> None:
    assert asks_our_number(wrote)


@pytest.mark.parametrize(
    "wrote",
    [
        "Raqamimni yozib qo'ying",
        "Телеграм номер+99893922-59-70",
        "Karta raqamini yuboring",
        "Карта рақамини беринг",
        "Raqam qoldiraymi?",
        "Onlayn telefon orqali bo'ladimi?",
        "Мой номер 90 123 45 67",
        "Ereksiya muammosi bor",
    ],
)
def test_not_asking_for_our_number(wrote: str) -> None:
    assert not asks_our_number(wrote)


LINE = "Operatorimiz bilan gaplashishingiz mumkin: +998 77 690 60 06."


async def _reply(model_says: list[str], wrote: str, script: str = "uz-latn") -> Answer:
    history = [
        {"role": "user", "content": "salom"},
        {
            "role": "assistant",
            "content": "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D.",
        },
        {"role": "user", "content": "Prostatit"},
        {"role": "assistant", "content": "Tushunarli. Qachondan beri bor?"},
    ]
    answer = await agent.decide(
        Scripted({"messages": model_says}),
        profile="sultonbek",
        user_message=wrote,
        history=history,
        now_local=NOW,
        slots=SLOTS,
        images=IMAGES,
        script=script,
    )
    assert answer is not None
    return answer


async def test_a_refusal_becomes_the_operators_number() -> None:
    answer = await _reply(
        ["Sizga telefon raqam bera olmayman.", "Qachondan beri bor?"], "Telefon raqamingizni bering"
    )
    text = " ".join(answer.messages)
    assert LINE in answer.messages
    assert "bera olmayman" not in text
    assert answer.messages[-1].endswith("?")


async def test_the_number_given_by_the_model_is_not_added_again() -> None:
    answer = await _reply([LINE, "Qachondan beri bor?"], "raqam bering")
    assert " ".join(answer.messages).count("690 60 06") == 1


async def test_the_number_in_cyrillic() -> None:
    answer = await _reply(["Қачондан бери бор?"], "Рақамингизни беринг", script="uz-cyrl")
    assert "Операторимиз билан гаплашишингиз мумкин: +998 77 690 60 06." in answer.messages


async def test_the_number_survives_the_phone_guard() -> None:
    answer = await _reply(["Qachondan beri bor?"], "Telefon raqamingizni bering")
    reply = agent.render(
        answer, images=IMAGES, clinic_phone_numbers="+998 77 690 60 06, +998 99 561 60 06"
    )
    assert "+998 77 690 60 06" in reply


async def test_no_number_unasked() -> None:
    answer = await _reply(["Oldin davolanganmisiz?"], "2 yildan beri")
    assert "690 60 06" not in " ".join(answer.messages)


def test_the_rules_give_the_number_and_book_named_days() -> None:
    rules = agent.load_profile("sultonbek")[0]
    assert LINE in rules
    assert "This is the ONLY case you give a phone number" not in rules
    assert "**The patient asks to come on a day they name**" in rules


def test_asked_if_it_is_a_bot_it_says_ai() -> None:
    """Asked "botmisiz?", the assistant does not hide behind "administrator"."""
    rules = agent.load_profile("sultonbek")[0]
    assert "Men doktor Sultonbekning AI yordamchisiman." in rules
    assert '**"Who am I talking to? Is this a bot?"**' not in rules
    assert "You are a real front-desk" not in rules


# --- the same day's other chat (Jizzakh, 14:02–14:22) -----------------------------------


def test_karta_before_a_colon_is_cyrillic() -> None:
    from app.services.agent.wording import latin_slips_to_cyrillic

    fixed = latin_slips_to_cyrillic("Тўлов учун karta: 9860 1501 1048 3446 (Sultonbek Norkuziev).")
    assert fixed.startswith("Тўлов учун карта: 9860")
    assert "https://t.me/sultonbekdr" in latin_slips_to_cyrillic("Канал: https://t.me/sultonbekdr")


def test_a_date_named_gets_no_ertaga() -> None:
    from app.services.agent.booking import time_with_its_day

    history = [
        {"role": "user", "content": "23 чига мужал киляпман"},
        {
            "role": "assistant",
            "content": "23-чига бўш вақт бор: 09:00, 11:00 ва 12:30. Қайси бири қулай?",
        },
    ]
    said = "Рақамингизни олдим. Чек расмини юборсангиз, 10:00 га ёзиб қўяман."
    answer = Answer(messages=[said])
    time_with_its_day(answer, history, "948447370", SLOTS, NOW, "uz-cyrl")
    assert answer.messages == [said]
