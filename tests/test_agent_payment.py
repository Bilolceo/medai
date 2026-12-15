"""The card and the prices (app.services.agent.payment)."""

from app.services import agent
from app.services.agent.wording import tidy_cyrillic
from tests.agent_support import CARD, Scripted, answer_to


def test_each_card_knows_its_own_price() -> None:
    prices = agent.card_prices("sultonbek")
    assert prices[30_000_000] == "op:falloprotez"
    assert prices[330_000] == "day"
    assert prices[9_000_000] == "op:denervatsiya"


async def test_an_operation_price_said_brings_its_card_even_if_forgotten() -> None:
    model = Scripted(
        {"messages": ["Falloprotez narxi 30 000 000 so'm."], "cards": [], "lead": None}
    )
    answer = await answer_to(model, "inplant narxi qancha")
    assert answer is not None and answer.cards == ["op:falloprotez"]
    assert "THE PATIENT WRITES IN: Uzbek in LATIN" in model.systems[0]


async def test_a_made_up_sum_is_corrected_once() -> None:
    model = Scripted(
        {"messages": ["Narxi 25 000 000 so'm."], "cards": []},
        {"messages": ["Falloprotez narxi 30 000 000 so'm."], "cards": ["op:falloprotez"]},
    )
    answer = await answer_to(model, "protez narxi")
    assert answer is not None and answer.messages == ["Falloprotez narxi 30 000 000 so'm."]
    assert "25 000 000" in str(model.seen[1][-1]["content"])


async def test_a_sum_in_words_is_corrected_too() -> None:
    model = Scripted(
        {"messages": ["Narxi o'ttiz million so'm."]},
        {"messages": ["Narxi 30 000 000 so'm."]},
    )
    answer = await answer_to(model, "protez narxi")
    assert answer is not None and answer.messages == ["Narxi 30 000 000 so'm."]


async def test_a_sum_still_wrong_after_the_correction_is_not_sent() -> None:
    model = Scripted(
        {"messages": ["Narxi 25 000 000 so'm.", "Qachondan beri bor?"]},
        {"messages": ["Narxi 26 000 000 so'm.", "Qachondan beri bor?"]},
    )
    answer = await answer_to(model, "protez narxi")
    assert answer is not None and answer.messages == ["Qachondan beri bor?"]


async def test_a_card_already_sent_or_unknown_is_dropped() -> None:
    history = [
        {"role": "user", "content": "konsultatsiya narxi"},
        {
            "role": "assistant",
            "content": "Narxi rasmda.\n\n📎 Kunduzgi konsultatsiya: narx va tartib",
        },
    ]
    model = Scripted({"messages": ["Yana bir bor."], "cards": ["day", "op:heart"]})
    answer = await answer_to(model, "qancha edi", history)
    assert answer is not None and answer.cards == []
    assert "CARDS SENT in this conversation\nday" in model.systems[0]


async def test_an_operation_card_needs_a_price_asked_or_said() -> None:
    model = Scripted({"messages": ["Ha, qilinadi."], "cards": ["op:denervatsiya"]})
    answer = await answer_to(model, "Tez bo'shanishga operatsiya qilasizlarmi?")
    assert answer is not None and answer.cards == []
    model = Scripted({"messages": ["Narxi rasmda."], "cards": ["op:denervatsiya"]})
    answer = await answer_to(model, "denervatsiya narxi qancha")
    assert answer is not None and answer.cards == ["op:denervatsiya"]


async def test_a_lead_with_half_a_number_is_not_sent() -> None:
    model = Scripted(
        {"messages": ["Raqam to'liq emas."], "lead": {"phone": "+998 90 12", "note": "x"}}
    )
    answer = await answer_to(model, "+998 90 12")
    assert answer is not None and answer.lead is None


async def test_a_receipt_asked_for_without_the_card_gets_the_card_line() -> None:
    """2026-11-22: the time changed, "to'lab, chek yuboring" came without the card."""
    history = [
        {"role": "user", "content": "kunduzi kelsam bo'ladimi"},
        {"role": "assistant", "content": "Ertaga 09:00 yoki 10:00 da bo'sh vaqt bor."},
    ]
    model = Scripted(
        {
            "messages": [
                "Yaxshi, ertaga 10:00 ga yozib qo'yishim mumkin.",
                "To'lab, chek rasmini va telefon raqamingizni yuboring.",
            ]
        }
    )
    answer = await answer_to(model, "10 00", history)
    assert answer is not None
    assert answer.messages[1] == "To'lov uchun karta: 9860 1501 1048 3446 (Sultonbek Norkuziev)"
    assert answer.messages[2].startswith("To'lab, chek")


async def test_the_card_line_is_not_repeated_right_after_it_was_given() -> None:
    history = [
        {"role": "user", "content": "10:00"},
        {"role": "assistant", "content": "To'lov uchun karta: 9860 1501 1048 3446."},
    ]
    model = Scripted({"messages": ["Ha, chek rasmini yuboring."]})
    answer = await answer_to(model, "chekni tashlaymi?", history)
    assert answer is not None and answer.messages == ["Ha, chek rasmini yuboring."]


def test_the_three_component_prosthesis_card_has_its_dollar_price() -> None:
    assert agent.card_prices("sultonbek")[12_000] == "op:falloprotez-uch"


async def test_the_dollar_price_is_allowed_and_brings_its_card() -> None:
    """2026-12-06: the three-component implant, a package in US dollars."""
    model = Scripted(
        {"messages": ["3 komponentli implant narxi $12 000 (12 000 AQSh dollari)."], "cards": []}
    )
    answer = await answer_to(model, "3 komponentli protez narxi qancha?")
    assert answer is not None and answer.messages[0].startswith(
        "3 komponentli implant narxi $12 000"
    )
    assert answer.cards == ["op:falloprotez-uch"]


_CARD_GIVEN = [
    {"role": "user", "content": "10:00"},
    {
        "role": "assistant",
        "content": "Yaxshi, bugun 10:00 ga onlayn konsultatsiyaga yozib qo'yishim mumkin.\n\n"
        "To'lov uchun karta: 9860 1501 1048 3446 (Sultonbek Norkuziev)\n\n"
        "To'lab, chek rasmini va telefon raqamingizni yuborsangiz,"
        " sizni bugun 10:00 ga yozib qo'yaman.",
    },
]


async def test_a_new_question_after_the_card_is_not_met_with_the_payment() -> None:
    model = Scripted(
        {
            "messages": [
                "48 yoshda bunga stress yoki qon aylanishi sabab bo'lishi mumkin.",
                "To'lov qildingizmi?",
            ]
        }
    )
    answer = await answer_to(model, "uzim 48 yoshman asbob yaxshi turmebdi", history=_CARD_GIVEN)
    assert answer is not None and answer.messages == [
        "48 yoshda bunga stress yoki qon aylanishi sabab bo'lishi mumkin."
    ]


async def test_the_receipt_is_reminded_when_the_patient_is_done() -> None:
    history = [
        *_CARD_GIVEN,
        {"role": "user", "content": "rasm?"},
        {"role": "assistant", "content": "Bor."},
    ]
    line = "To'lov qilgach, chek rasmini yuborsangiz, bugun 10:00 ga yozib qo'yaman."
    answer = await answer_to(
        Scripted({"messages": ["Sog' bo'ling!", line]}), "rahmat", history=history
    )
    assert answer is not None and answer.messages == ["Sog' bo'ling!", line]


async def test_a_payment_question_still_gets_the_card() -> None:
    line = "To'lov uchun karta: 9860 1501 1048 3446 (Sultonbek Norkuziev)"
    answer = await answer_to(
        Scripted({"messages": [line, "Chekni yuborsangiz, yozib qo'yaman."]}),
        "karta raqami qaysi?",
        history=_CARD_GIVEN,
    )
    assert answer is not None and answer.messages[0] == line


async def test_the_booked_time_repeated_is_still_a_nag() -> None:
    model = Scripted(
        {
            "messages": [
                "Qabulda doktor protezning turi va ko'rinishini tushuntiradi.",
                "10:00 ga yozish uchun chekni yuborasizmi?",
            ]
        }
    )
    answer = await answer_to(model, "protez rasmlarini ko'rsam bo'ladimi?", history=_CARD_GIVEN)
    assert answer is not None and answer.messages == [
        "Qabulda doktor protezning turi va ko'rinishini tushuntiradi."
    ]


async def test_no_card_number_with_an_operations_price() -> None:
    model = Scripted(
        {
            "messages": [
                "Selektiv denervatsiya narxi 9 000 000 so'm.\n"
                "Karta: 9860 1501 1048 3446 (Sultonbek Norkuziev).",
                "Operatsiya kerakligini doktor ko'rikda aniqlaydi. Yoshingiz nechada?",
            ]
        }
    )
    answer = await answer_to(model, "denervatsiya nechpul")
    assert answer is not None and not any("9860" in m for m in answer.messages)
    assert answer.messages[0] == "Selektiv denervatsiya narxi 9 000 000 so'm."
    assert answer.cards == ["op:denervatsiya"]


async def test_a_complaint_about_a_payment_gets_no_card_number() -> None:
    """2026-12-09: "фирибгарсизлар ... пулимни қайтаринглар!" got the card."""
    model = Scripted(
        {
            "messages": [
                "Узр, бу ҳолатни текшириб чиқамиз.",
                f"Тўлов учун карта: {CARD} (Sultonbek Norkuziev).",
                "Чек расмини ва ёзилган вақтингизни юборинг.",
            ]
        }
    )
    answer = await answer_to(
        model,
        "Сизлар фирибгарсизлар, пул тўладим ҳеч ким қўнғироқ қилмади, пулимни қайтаринглар!",
        script="uz-cyrl",
    )
    assert answer is not None and not any(CARD in m for m in answer.messages)
    assert answer.messages[-1] == "Чек расмини ва ёзилган вақтингизни юборинг."


async def test_i_have_paid_gets_the_receipt_asked_without_the_card() -> None:
    model = Scripted({"messages": ["Chek rasmini va qaysi vaqtga yozilganingizni yuboring."]})
    answer = await answer_to(model, "To'ladim")
    assert answer is not None and not any(CARD in m for m in answer.messages)


async def test_the_card_number_waits_for_a_booking() -> None:
    model = Scripted(
        {
            "messages": [
                "Kunduzgi konsultatsiya narxi 330 000 so'm, 50% — 165 000 so'm oldindan.",
                f"To'lov uchun karta: {CARD} (Sultonbek Norkuziev).",
                "Qanday masala bo'yicha yozyapsiz?",
            ]
        }
    )
    answer = await answer_to(model, "konsultatsiya narxi qancha?")
    assert answer is not None and not any(CARD in m for m in answer.messages)
    assert answer.messages[-1] == "Qanday masala bo'yicha yozyapsiz?"


async def test_the_card_number_stays_when_the_patient_asks_how_to_pay() -> None:
    model = Scripted({"messages": [f"To'lov uchun karta: {CARD} (Sultonbek Norkuziev)."]})
    answer = await answer_to(model, "qaysi kartaga to'lasam bo'ladi?")
    assert answer is not None and any(CARD in m for m in answer.messages)


async def test_a_receipt_asked_to_check_a_complaint_gets_no_card() -> None:
    """2026-12-09: "это развод какой-то?" -- "пришлите чек" and the card."""
    model = Scripted({"messages": ["Извините за задержку.", "Пришлите, пожалуйста, чек."]})
    answer = await answer_to(model, "Вы вообще отвечаете?! Это развод какой-то?", script="ru")
    assert answer is not None and not any(CARD in m for m in answer.messages)


async def test_a_booking_with_no_word_of_paying_gets_the_card_and_the_receipt() -> None:
    model = Scripted(
        {
            "messages": [
                "Yaxshi, ertaga 10:00 ga yozib qo'yishim mumkin.",
                "Kunduzgi konsultatsiya narxi 330 000 so'm, 50% — 165 000 so'm oldindan.",
            ]
        }
    )
    answer = await answer_to(model, "ertaga 10:00")
    assert answer is not None and answer.messages[-1].startswith(f"To'lov uchun karta: {CARD}")
    assert "chek rasmini" in answer.messages[-1]


def test_the_hydrocele_card_has_its_price_and_the_anaesthesia_sum_is_no_card() -> None:
    """2026-12-10, Dr Sultonbek's card: hydrocele 5 000 000 so'm, narkoz +2 000 000."""
    prices = agent.card_prices("sultonbek")
    assert prices[5_000_000] == "op:gidrotsele"
    assert 2_000_000 not in prices


async def test_the_hydrocele_price_with_anaesthesia_is_not_added_up() -> None:
    """The card says "+2 000 000 so'm qo'shiladi" and no total: a 7 000 000
    the model adds up is not the clinic's (the owner, 2026-12-12)."""
    added_up = "Narkoz kerak bo'lsa, jami 7 000 000 so'm bo'ladi."
    as_on_the_card = "Narkoz va unga tahlillar kerak bo'lsa, +2 000 000 so'm qo'shiladi."
    model = Scripted(
        {"messages": [added_up], "cards": []}, {"messages": [as_on_the_card], "cards": []}
    )
    answer = await answer_to(model, "Narkoz bilan qancha bo'ladi?")
    assert answer is not None and answer.messages == [as_on_the_card]
    assert len(model.systems) == 2


async def test_the_hydrocele_price_is_allowed_and_brings_its_card() -> None:
    said = (
        "Vodyanka (gidrotsele) operatsiyasi narxi 5 000 000 so'm, barcha xarajatlar narx ichida. "
        "Narkoz va unga tahlillar kerak bo'lsa, +2 000 000 so'm qo'shiladi."
    )
    model = Scripted({"messages": [said], "cards": []})
    answer = await answer_to(model, "Vodyanka operatsiyasi narxi qancha?")
    assert answer is not None and answer.messages[0] == said
    assert answer.cards == ["op:gidrotsele"]
    assert len(model.systems) == 1


async def test_sums_in_a_cyrillic_reply_are_written_in_cyrillic() -> None:
    """Live, 2026-12-14: a Cyrillic chat got "30 000 000 so'm" and "12 000 AQSh
    dollari" copied in Latin from SERVICES."""
    said = "1 компонентли имплант — 30 000 000 so'm. 3 компонентли — $12 000 (12 000 AQSh dollari)."
    model = Scripted({"messages": [said], "cards": []})
    answer = await answer_to(model, "Имплант нархи қанча?", script="uz-cyrl")
    assert answer is not None and answer.messages == [
        "1 компонентли имплант — 30 000 000 сўм. 3 компонентли — $12 000 (12 000 АҚШ доллари)."
    ]
    assert answer.cards == ["op:falloprotez", "op:falloprotez-uch"]


def test_the_patients_misspelling_is_not_echoed_in_cyrillic() -> None:
    """Live, 2026-12-14: "Агар сиз импилантни..." and "Муроджон, қаердандсиз?"."""
    assert tidy_cyrillic("Импилант (протез) икки хил. Муроджон, қаердандсиз?") == (
        "Имплант (протез) икки хил. Муроджон, қаердансиз?"
    )
