"""The agent (app.services.agent): the model's answer, and the guards around it."""

import json
from datetime import datetime
from typing import Any

from app.rag.llm import ChatMessage, LLMProvider
from app.services import agent, callbacks, handoff, promo_images
from app.services.appointment import CLINIC_TIMEZONE

NOW = datetime(2026, 11, 21, 14, 0, tzinfo=CLINIC_TIMEZONE)
SLOTS = [datetime(2026, 11, 23, h, 0, tzinfo=CLINIC_TIMEZONE) for h in (9, 10, 11)]
IMAGES = [
    {"topic": "day", "url": "https://x/day.jpg", "title": "Kunduzgi konsultatsiya: narx va tartib"},
    {"topic": "op:falloprotez", "url": "https://x/fp.jpg", "title": "Falloprotez: narx va paket"},
    {"topic": "op:falloprotez-uch", "url": "https://x/fp3.jpg", "title": "3 komponentli implant"},
    {
        "topic": "op:gidrotsele",
        "url": "https://x/gt.jpg",
        "title": "Gidrotsele (vodyanka) operatsiyasi: narx va paket",
    },
    {
        "topic": "op:denervatsiya",
        "url": "https://x/dn.jpg",
        "title": "Selektiv denervatsiya: narx va paket",
    },
]


class Scripted(LLMProvider):
    """Answers in turn; records what it was asked."""

    def __init__(self, *answers: dict[str, Any] | str) -> None:
        self.answers = list(answers)
        self.systems: list[str] = []
        self.seen: list[list[ChatMessage]] = []

    async def generate(self, system_prompt: str, messages: list[ChatMessage]) -> str:
        self.systems.append(system_prompt)
        self.seen.append(messages)
        answer = self.answers.pop(0)
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)


async def _decide(
    provider: LLMProvider,
    message: str,
    history: list[Any] | None = None,
    script: str = "uz-latn",
    first: bool = False,
) -> Any:
    # A test about a later reply starts after the introduction; first=True
    # is a conversation's first reply.
    if history is None and not first:
        history = [
            {"role": "user", "content": "salom"},
            {"role": "assistant", "content": "Va alaykum assalom. Men administratorman."},
        ]
    return await agent.decide(
        provider,
        profile="sultonbek",
        user_message=message,
        history=history,
        now_local=NOW,
        slots=SLOTS,
        images=IMAGES,
        script=script,
    )


def test_the_profile_is_named_by_the_settings_and_must_exist() -> None:
    assert agent.profile_of({"agent_profile": "sultonbek"}) == "sultonbek"
    assert agent.profile_of({"agent_profile": "../etc"}) is None
    assert agent.profile_of({"agent_profile": "nobody"}) is None
    assert agent.profile_of({}) is None


def test_the_prompt_carries_the_rules_services_book_and_script() -> None:
    prompt = agent.system_prompt("sultonbek", now_local=NOW, slots=SLOTS, cards_sent=["day"])
    assert "Qachondan beri" in prompt or "qachondan beri" in prompt
    assert "30 000 000 so'm" in prompt
    assert "Today is full" in prompt and "09:00" in prompt
    assert "CARDS SENT in this conversation\nday" in prompt


def test_each_card_knows_its_own_price() -> None:
    prices = agent.card_prices("sultonbek")
    assert prices[30_000_000] == "op:falloprotez"
    assert prices[330_000] == "day"
    assert prices[9_000_000] == "op:denervatsiya"


async def test_an_operation_price_said_brings_its_card_even_if_forgotten() -> None:
    model = Scripted(
        {"messages": ["Falloprotez narxi 30 000 000 so'm."], "cards": [], "lead": None}
    )
    answer = await _decide(model, "inplant narxi qancha")
    assert answer is not None and answer.cards == ["op:falloprotez"]
    assert "THE PATIENT WRITES IN: Uzbek in LATIN" in model.systems[0]


async def test_a_made_up_sum_is_corrected_once() -> None:
    model = Scripted(
        {"messages": ["Narxi 25 000 000 so'm."], "cards": []},
        {"messages": ["Falloprotez narxi 30 000 000 so'm."], "cards": ["op:falloprotez"]},
    )
    answer = await _decide(model, "protez narxi")
    assert answer is not None and answer.messages == ["Falloprotez narxi 30 000 000 so'm."]
    assert "25 000 000" in str(model.seen[1][-1]["content"])


async def test_a_sum_in_words_is_corrected_too() -> None:
    model = Scripted(
        {"messages": ["Narxi o'ttiz million so'm."]},
        {"messages": ["Narxi 30 000 000 so'm."]},
    )
    answer = await _decide(model, "protez narxi")
    assert answer is not None and answer.messages == ["Narxi 30 000 000 so'm."]


async def test_a_sum_still_wrong_after_the_correction_is_not_sent() -> None:
    model = Scripted(
        {"messages": ["Narxi 25 000 000 so'm.", "Qachondan beri bor?"]},
        {"messages": ["Narxi 26 000 000 so'm.", "Qachondan beri bor?"]},
    )
    answer = await _decide(model, "protez narxi")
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
    answer = await _decide(model, "qancha edi", history)
    assert answer is not None and answer.cards == []
    assert "CARDS SENT in this conversation\nday" in model.systems[0]


async def test_not_json_is_asked_again_then_given_up() -> None:
    assert await _decide(Scripted("salom", "hali ham matn"), "salom") is None
    answer = await _decide(Scripted("salom", {"messages": ["Va alaykum assalom."]}), "salom")
    assert answer is not None and answer.messages == ["Va alaykum assalom."]


def test_the_reply_carries_bubbles_cards_and_the_lead() -> None:
    answer = agent.Answer(
        messages=["Rahmat, Aziz.", "Chek tekshirilgach yozilasiz."],
        cards=["op:falloprotez"],
        lead={
            "phone": "+998 90 123 45 67",
            "note": "ONLAYN dushanba 09:00",
            "when": "dushanba 09:00",
        },
    )
    reply = agent.render(
        answer,
        images=IMAGES,
        clinic_phone_numbers="+998 77 690 60 06",
        patient_texts=["+998 90 123 45 67"],
    )
    text, lead = callbacks.extract(reply)
    text, flagged = handoff.extract(text)
    assert lead is not None and lead.phone == "+998901234567" and lead.when == "dushanba 09:00"
    assert not flagged
    assert "|||" in text
    assert [m.group("title") for m in promo_images.MARKER.finditer(text)] == [
        "Falloprotez: narx va paket"
    ]


def test_the_patients_own_number_is_said_back_and_a_stranger_is_not() -> None:
    answer = agent.Answer(messages=["+998 93 555 44 33 ga qo'ng'iroq qilamiz. +998 90 000 00 01"])
    reply = agent.render(
        answer,
        images=IMAGES,
        clinic_phone_numbers="+998 77 690 60 06",
        patient_texts=["raqamim +998 93 555 44 33"],
    )
    assert "+998 93 555 44 33" in reply
    assert "+998 90 000 00 01" not in reply


async def test_an_emergency_the_model_missed_gets_the_doctors_line() -> None:
    model = Scripted(
        {"messages": ["Moyagim birdan qattiq og'rib shishib ketdi"]},
        {"messages": ["Qachondan beri?"]},
    )
    answer = await _decide(model, "Moyagim birdan qattiq og'rib shishib ketdi, isitmam bor")
    assert answer is not None and answer.handoff
    assert answer.messages[0].startswith("Bu kechiktirib bo'lmaydigan holat")


async def test_an_emergency_answered_well_is_left_alone() -> None:
    line = "Bu kechiktirib bo'lmaydigan holat, bugunoq keling. Qayerdasiz?"
    answer = await _decide(
        Scripted({"messages": [line]}), "Siya olmayapman, qorin qattiq og'riyapti"
    )
    assert answer is not None and answer.messages == [line]


def test_one_sign_is_no_emergency() -> None:
    assert not agent.is_emergency("Birdan boshlandi")
    assert agent.is_emergency("qon ketyapti")
    assert agent.is_emergency("shishib ketdi, isitma bor")


async def test_an_echo_of_the_patient_is_asked_again() -> None:
    model = Scripted({"messages": ["Inplant narxi qancha"]}, {"messages": ["30 000 000 so'm."]})
    answer = await _decide(model, "Inplant narxi qancha")
    assert answer is not None and answer.messages == ["30 000 000 so'm."]


async def test_the_same_reply_twice_is_asked_again() -> None:
    history = [
        {"role": "user", "content": "Ereksiya muammosi bor"},
        {"role": "assistant", "content": "Bu holat qachondan beri bor?"},
    ]
    model = Scripted(
        {"messages": ["Bu holat qachondan beri bor?"]}, {"messages": ["Davolanganmisiz?"]}
    )
    answer = await _decide(model, "2 yil", history)
    assert answer is not None and answer.messages == ["Davolanganmisiz?"]


async def test_an_operation_card_needs_a_price_asked_or_said() -> None:
    model = Scripted({"messages": ["Ha, qilinadi."], "cards": ["op:denervatsiya"]})
    answer = await _decide(model, "Tez bo'shanishga operatsiya qilasizlarmi?")
    assert answer is not None and answer.cards == []
    model = Scripted({"messages": ["Narxi rasmda."], "cards": ["op:denervatsiya"]})
    answer = await _decide(model, "denervatsiya narxi qancha")
    assert answer is not None and answer.cards == ["op:denervatsiya"]


async def test_a_lead_with_half_a_number_is_not_sent() -> None:
    model = Scripted(
        {"messages": ["Raqam to'liq emas."], "lead": {"phone": "+998 90 12", "note": "x"}}
    )
    answer = await _decide(model, "+998 90 12")
    assert answer is not None and answer.lead is None


async def test_a_complaint_about_the_clinic_goes_to_a_person() -> None:
    model = Scripted({"messages": ["Tushunarli, tekshiramiz."]})
    answer = await _decide(model, "Pulimni qaytaring, aldadinglar!")
    assert answer is not None and answer.handoff


async def test_stuck_twice_on_the_same_reply_gives_up() -> None:
    history = [
        {"role": "user", "content": "Varikotsele bor"},
        {"role": "assistant", "content": "Bu holat qachondan beri bor?"},
    ]
    model = Scripted(
        {"messages": ["Bu holat qachondan beri bor?"]},
        {"messages": ["Bu holat qachondan beri bor?"]},
    )
    assert await _decide(model, "1 yil", history) is None


def test_latin_letters_in_a_cyrillic_word_are_made_cyrillic() -> None:
    assert agent._tidy_cyrillic("Oldин бу бўйича") == "Олдин бу бўйича"
    for slip in ("администраторииман", "администраторман", "администратори ман"):
        assert agent._tidy_cyrillic(f"Мен {slip}") == "Мен администраториман"
    assert agent._tidy_cyrillic("Oldin bu bo'yicha") == "Oldin bu bo'yicha"


async def test_the_same_question_asked_again_may_get_the_same_answer() -> None:
    history = [
        {"role": "user", "content": "konsultatsiya narxi qancha"},
        {"role": "assistant", "content": "Narxi 330 000 so'm."},
    ]
    answer = await _decide(
        Scripted({"messages": ["Narxi 330 000 so'm."]}), "konsultatsiya narxi qancha", history
    )
    assert answer is not None and answer.messages == ["Narxi 330 000 so'm."]


async def test_a_reply_in_the_wrong_alphabet_is_written_again() -> None:
    model = Scripted(
        {"messages": ["Bu holat qachondan beri bor?"]},
        {"messages": ["Бу ҳолат қачондан бери бор?"]},
    )
    answer = await agent.decide(
        model,
        profile="sultonbek",
        user_message="Тез бўшаниш бор",
        history=None,
        now_local=NOW,
        slots=SLOTS,
        images=IMAGES,
        script="uz-cyrl",
    )
    # The conversation's first reply: the introduction in the patient's alphabet too.
    assert answer is not None and answer.messages == [
        "Ассалому алайкум. Мен доктор Султонбекнинг администраториман, исмим D.",
        "Бу ҳолат қачондан бери бор?",
    ]


async def test_a_card_written_into_the_text_is_taken_out() -> None:
    model = Scripted(
        {
            "messages": ["Narxi 9 000 000 so'm.\n\n📎 op:denervatsiya\n\nAvval konsultatsiya."],
            "cards": ["op:denervatsiya"],
        }
    )
    answer = await _decide(model, "denervatsiya narxi qancha")
    assert answer is not None
    assert answer.messages == ["Narxi 9 000 000 so'm.\n\nAvval konsultatsiya."]
    assert answer.cards == ["op:denervatsiya"]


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
    answer = await _decide(model, "10 00", history)
    assert answer is not None
    assert answer.messages[1] == "To'lov uchun karta: 9860 1501 1048 3446 (Sultonbek Norkuziev)"
    assert answer.messages[2].startswith("To'lab, chek")


async def test_the_card_line_is_not_repeated_right_after_it_was_given() -> None:
    history = [
        {"role": "user", "content": "10:00"},
        {"role": "assistant", "content": "To'lov uchun karta: 9860 1501 1048 3446."},
    ]
    model = Scripted({"messages": ["Ha, chek rasmini yuboring."]})
    answer = await _decide(model, "chekni tashlaymi?", history)
    assert answer is not None and answer.messages == ["Ha, chek rasmini yuboring."]


def test_tsiya_is_written_the_cyrillic_way() -> None:
    assert agent._tidy_cyrillic("аввал консультатсия") == "аввал консультация"
    assert agent._tidy_cyrillic("аввал консултация") == "аввал консультация"


async def test_the_name_given_earlier_is_not_asked_again() -> None:
    """2026-11-24, the doctor: "yana savolim bor" after the card, and the
    name Ayub gave earlier was asked again."""
    history = [
        {"role": "assistant", "content": "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"},
        {"role": "user", "content": "ayub"},
        {"role": "assistant", "content": "Ayub, qayerdansiz?"},
        {"role": "user", "content": "jizzahdan"},
        {"role": "assistant", "content": "To'lov uchun karta: 9860 1501 1048 3446."},
    ]
    model = Scripted(
        {"messages": ["Buni ko'rikda doktor baholaydi.", "Ismingiz nima?"]},
        {"messages": ["Buni ko'rikda doktor baholaydi.", "Ayub, chekni kutamiz."]},
    )
    answer = await _decide(model, "testosteron olsam bo'ladimi", history)
    assert answer is not None and answer.messages[1] == "Ayub, chekni kutamiz."
    assert "already told" in model.systems[1]


async def test_a_known_question_asked_twice_is_cut_out() -> None:
    history = [
        {"role": "assistant", "content": "Ayub, qayerdansiz?"},
        {"role": "user", "content": "jizzahdan"},
    ]
    model = Scripted(
        {"messages": ["Tushunarli. Qayerdansiz?"]},
        {"messages": ["Yaxshi. Qayerdansiz?"]},
        # The cut left "Tushunarli." and no next step: written once more.
        {"messages": ["Tushunarli. Jizzax yaqin.", "Doktor ko'rigiga kela olasizmi?"]},
    )
    answer = await _decide(model, "ha", history)
    assert answer is not None
    assert answer.messages == ["Tushunarli. Jizzax yaqin.", "Doktor ko'rigiga kela olasizmi?"]


async def test_the_cut_reply_stays_when_the_last_try_asks_it_again_too() -> None:
    history = [
        {"role": "assistant", "content": "Ayub, qayerdansiz?"},
        {"role": "user", "content": "jizzahdan"},
    ]
    model = Scripted(
        {"messages": ["Tushunarli. Qayerdansiz?"]},
        {"messages": ["Yaxshi. Qayerdansiz?"]},
        {"messages": ["Mayli. Qayerdansiz?"]},
    )
    answer = await _decide(model, "ha", history)
    assert answer is not None and answer.messages == ["Tushunarli."]


async def test_a_placeholder_copied_from_the_rules_is_taken_out() -> None:
    answer = await _decide(Scripted({"messages": ["<Name>, qayerdansiz?"]}), "ayub")
    assert answer is not None and answer.messages == ["Qayerdansiz?"]


async def test_a_line_already_said_is_not_said_again() -> None:
    """2026-11-25, bilolceo: the testosterone line three replies running."""
    line = "Testosteronni qayerdan va qanday olishni doktor konsultatsiyada tushuntirib beradi."
    history = [
        {"role": "user", "content": "Menga testesterton kerak szda bormi"},
        {"role": "assistant", "content": f"{line}\n\nQanday masala bo'yicha yozyapsiz?"},
    ]
    model = Scripted({"messages": [line, "Bu holat qachondan beri bor?"]})
    answer = await _decide(model, "Shu testesteron boyicha kerak", history)
    assert answer is not None and answer.messages == ["Bu holat qachondan beri bor?"]


async def test_a_reply_that_only_repeats_is_written_again() -> None:
    line = "Testosteronni qayerdan va qanday olishni doktor konsultatsiyada tushuntirib beradi."
    history = [
        {"role": "user", "content": "testosteron kerak"},
        {"role": "assistant", "content": line},
    ]
    model = Scripted({"messages": [line]}, {"messages": ["Sport bilan shug'ullanasizmi?"]})
    answer = await _decide(model, "sportchiman", history)
    assert answer is not None and answer.messages == ["Sport bilan shug'ullanasizmi?"]


async def test_no_times_before_the_place_and_the_choice() -> None:
    """2026-11-25, med.uz.ai: "Качонга борсам болади?" with the name, and the
    times came before the place was ever asked."""
    model = Scripted(
        {
            "messages": ["Sardor, ertaga 09:00 yoki 10:00 da bo'sh vaqt bor."],
            "known": {"name": "Sardor", "place": None, "visit": None},
        },
        {
            "messages": ["Ertaga bo'sh vaqtlar bor. Sardor, qayerdansiz?"],
            "known": {"name": "Sardor", "place": None, "visit": None},
        },
    )
    answer = await _decide(model, "Qachon borsam bo'ladi? Sardor")
    assert answer is not None and answer.messages == [
        "Ertaga bo'sh vaqtlar bor. Sardor, qayerdansiz?"
    ]
    assert "has not yet told where they are from" in model.systems[1]


async def test_times_are_fine_once_place_and_choice_are_known() -> None:
    model = Scripted(
        {
            "messages": ["Ertaga 09:00 yoki 10:00 da bo'sh vaqt bor."],
            "known": {"name": "Sardor", "place": "Jizzax", "visit": "online"},
        }
    )
    answer = await _decide(model, "kunduzi")
    assert answer is not None and answer.messages == ["Ertaga 09:00 yoki 10:00 da bo'sh vaqt bor."]


async def test_one_retry_for_all_step_problems_and_no_new_one_taken() -> None:
    """The checks run together: a retry that drops the times but asks the
    name again is not taken, and the times and the known question both go."""
    history = [
        {"role": "assistant", "content": "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"},
        {"role": "user", "content": "Sardor"},
    ]
    model = Scripted(
        {
            "messages": ["Ertaga 09:00 da bo'sh vaqt bor.", "Sardor, qayerdansiz?"],
            "known": {"name": "Sardor", "place": None, "visit": None},
        },
        {
            "messages": ["Bo'sh vaqtlar bor.", "Ismingiz nima?"],
            "known": {"name": "Sardor", "place": None, "visit": None},
        },
    )
    answer = await _decide(model, "qachon borsam bo'ladi", history)
    assert len(model.systems) == 2  # one retry, not one per check
    assert "has not yet told where they are from" in model.systems[1]
    assert answer is not None and answer.messages == ["Sardor, qayerdansiz?"]


async def test_no_offer_before_the_name_and_the_place() -> None:
    """2026-11-27, docsultonbek: a parent about their son of 14, and straight
    to "klinikaga kelasizmi yoki onlayn?" with no name and no place."""
    model = Scripted(
        {
            "messages": [
                "Aniq bahoni doktor ko'rikda aytadi.",
                "Klinikaga kelasizmi yoki doktor bilan video qo'ng'iroq orqali maslahatlashasizmi?",
            ],
            "known": {"name": None, "place": None, "visit": None},
        },
        {
            "messages": [
                "Aniq bahoni doktor ko'rikda aytadi.",
                "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?",
            ],
            "known": {"name": None, "place": None, "visit": None},
        },
    )
    answer = await _decide(model, "ug'lim 14 yosh jinsiy olati 7cm normami?")
    assert answer is not None and answer.messages[1].startswith("Ismingiz")
    assert "their name (step 4)" in model.systems[1]


async def test_working_hours_are_not_an_offered_time() -> None:
    model = Scripted(
        {
            "messages": ["Doktor 09:00–16:00 da qabul qiladi. Ismingiz nima?"],
            "known": {"name": None, "place": None, "visit": None},
        }
    )
    answer = await _decide(model, "ish vaqtingiz qanaqa")
    assert answer is not None and len(answer.messages) == 1


async def test_the_first_reply_introduces_even_without_a_greeting() -> None:
    """2026-11-27, med.uz.ai: "Кабулга кемокчийдм" and no introduction."""
    model = Scripted({"messages": ["Қандай масала ёки шикоят бўйича қабулга келмоқчисиз?"]})
    answer = await _decide(model, "Кабулга кемокчийдм", script="uz-cyrl", first=True)
    assert answer is not None and answer.messages == [
        "Ассалому алайкум. Мен доктор Султонбекнинг администраториман, исмим D.",
        "Қандай масала ёки шикоят бўйича қабулга келмоқчисиз?",
    ]


async def test_a_greeting_without_the_introduction_gets_it() -> None:
    model = Scripted({"messages": ["Va alaykum assalom. Sizga qanday yordam bera olamiz?"]})
    answer = await _decide(model, "assalomu alaykum", first=True)
    assert answer is not None and answer.messages == [
        "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D.",
        "Sizga qanday yordam bera olamiz?",
    ]


async def test_no_second_introduction_later_in_the_conversation() -> None:
    history = [
        {"role": "user", "content": "salom"},
        {"role": "assistant", "content": "Va alaykum assalom. Men doktor ... ismim D."},
    ]
    answer = await _decide(
        Scripted({"messages": ["Bu holat qachondan beri bor?"]}), "og'riq", history
    )
    assert answer is not None and answer.messages == ["Bu holat qachondan beri bor?"]


async def test_a_booking_promise_with_no_next_step_is_written_again() -> None:
    """2026-11-27, med.uz.ai: "Хоп, ёзиб қўяман." and the conversation stood still."""
    model = Scripted(
        {"messages": ["Хоп, ёзиб қўяман."]},
        {"messages": ["Хоп, ёзиб қўяман. Исмингиз нима, сизга қандай мурожаат қилсам бўлади?"]},
    )
    answer = await _decide(model, "Хоп йозиб койн", script="uz-cyrl")
    assert answer is not None and answer.messages[0].endswith("бўлади?")
    assert "book them and asks nothing" in model.systems[1]


async def test_a_booking_with_the_time_and_card_is_not_a_stall() -> None:
    model = Scripted(
        {
            "messages": ["Yaxshi, ertaga 09:00 ga yozib qo'yaman."],
            "known": {"name": "Ayub", "place": "Jizzax", "visit": "online"},
        }
    )
    answer = await _decide(model, "09:00")
    assert answer is not None and len(model.systems) == 1


async def test_an_introduction_without_a_greeting_gets_the_greeting() -> None:
    model = Scripted(
        {"messages": ["Мен доктор Султонбекнинг администраториман, исмим D.", "Қандай масала?"]}
    )
    answer = await _decide(model, "Кабулга кемокчийдм", script="uz-cyrl", first=True)
    assert answer is not None and answer.messages[0] == (
        "Ассалому алайкум. Мен доктор Султонбекнинг администраториман, исмим D."
    )


def test_the_three_component_prosthesis_card_has_its_dollar_price() -> None:
    assert agent.card_prices("sultonbek")[12_000] == "op:falloprotez-uch"


async def test_the_dollar_price_is_allowed_and_brings_its_card() -> None:
    """2026-12-06: the three-component implant, a package in US dollars."""
    model = Scripted(
        {"messages": ["3 komponentli implant narxi $12 000 (12 000 AQSh dollari)."], "cards": []}
    )
    answer = await _decide(model, "3 komponentli protez narxi qancha?")
    assert answer is not None and answer.messages[0].startswith(
        "3 komponentli implant narxi $12 000"
    )
    assert answer.cards == ["op:falloprotez-uch"]


async def test_the_clinic_invitation_waits_for_the_name_and_the_place() -> None:
    """2026-12-06: the doctor wants the clinic first -- the invitation is the
    offer of step 7a and comes after the name and the place like any offer."""
    model = Scripted(
        {
            "messages": [
                "Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz. Kela olasizmi?"
            ],
            "known": {"name": None, "place": None, "visit": None},
        },
        {
            "messages": ["Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"],
            "known": {"name": None, "place": None, "visit": None},
        },
    )
    answer = await _decide(model, "yo'q davolanmaganman")
    assert answer is not None and answer.messages[0].startswith("Ismingiz")
    assert "will come to the clinic" not in model.systems[1]  # name and place first
    assert "their name (step 4)" in model.systems[1]


def test_the_rules_invite_to_the_clinic_and_offer_online_only_when_asked() -> None:
    rules, services = agent.load_profile("sultonbek")
    assert "Invite to the clinic" in rules
    assert "Online for a Tashkent patient only when they bring it up" in rules
    assert "Klinikaga kelasizmi yoki" not in rules  # the old either-or question is gone
    assert "Uzoqda bo'lsangiz" not in rules


async def test_the_clinic_invitation_counts_without_a_question_mark() -> None:
    """2026-12-06, real model: "Qachon borsam bo'ladi? Sardor" -> the invitation
    first, "Sardor, qayerdansiz?" in the next bubble."""
    model = Scripted(
        {
            "messages": [
                "Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz.",
                "Sardor, qayerdansiz?",
            ],
            "known": {"name": "Sardor", "place": None, "visit": None},
        },
        {
            "messages": ["Bo'sh vaqtlar bor.", "Sardor, qayerdansiz?"],
            "known": {"name": "Sardor", "place": None, "visit": None},
        },
    )
    answer = await _decide(model, "Qachon borsam bo'ladi? Sardor")
    assert answer is not None and answer.messages == ["Bo'sh vaqtlar bor.", "Sardor, qayerdansiz?"]


async def test_an_answer_to_the_patients_own_online_question_is_not_an_offer() -> None:
    model = Scripted(
        {
            "messages": [
                "Ha, doktor bilan video qo'ng'iroq orqali onlayn maslahat ham bor.",
                "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?",
            ],
            "known": {"name": None, "place": None, "visit": None},
        }
    )
    answer = await _decide(model, "onlayn bormi?")
    assert answer is not None and len(model.systems) == 1


async def test_a_greeting_is_answered_with_va_alaykum_assalom() -> None:
    model = Scripted(
        {
            "messages": [
                "Assalomu alaykum. Men doktor Sultonbekning administratoriman, ismim D.",
                "Sizga qanday yordam bera olamiz?",
            ]
        }
    )
    answer = await _decide(model, "assalomu alekum", first=True)
    assert answer is not None and answer.messages[0] == (
        "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D."
    )


# The doctor's notes on Humoyun's test chats, 2026-12-08.


async def test_half_an_introduction_is_completed_in_its_alphabet() -> None:
    model = Scripted(
        {"messages": ["Ва алайкум ассалом. Исмим D.", "Қандай масала бўйича ёздингиз?"]}
    )
    answer = await _decide(model, "ассалому алекум", script="uz-cyrl")
    assert answer is not None and answer.messages[0] == (
        "Ва алайкум ассалом. Мен доктор Султонбекнинг администраториман, исмим D."
    )


async def test_a_whole_introduction_is_left_as_it_is() -> None:
    line = "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D."
    answer = await _decide(
        Scripted({"messages": [line, "Sizga qanday yordam bera olamiz?"]}), "salom"
    )
    assert answer is not None and answer.messages[0] == line


async def test_no_talk_of_the_visit_as_the_answer_to_the_complaint() -> None:
    model = Scripted(
        {
            "messages": [
                "Тушунарли. Бундай ҳолатлар докторда даволанади, қабулда доктор ҳаммасини батафсил"
                " тушунтиради.",
                "Ёшингиз нечада?",
            ],
            "known": {"name": None, "place": None, "visit": None},
        }
    )
    answer = await _decide(model, "асбоб яхши ишламебди", script="uz-cyrl")
    assert answer is not None and answer.messages == ["Ёшингиз нечада?"]


async def test_the_reassurance_stays_once_the_place_is_known() -> None:
    line = (
        "Tushunarli. Bunday holatlar doktorda davolanadi,"
        " qabulda doktor hammasini batafsil tushuntiradi."
    )
    model = Scripted(
        {
            "messages": [
                line,
                "Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz. Kela olasizmi?",
            ],
            "known": {"name": "Bahrom", "place": "Xorazm", "visit": None},
        }
    )
    answer = await _decide(model, "Xorazmdan")
    assert answer is not None and answer.messages[0] == line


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
    answer = await _decide(model, "uzim 48 yoshman asbob yaxshi turmebdi", history=_CARD_GIVEN)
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
    answer = await _decide(
        Scripted({"messages": ["Sog' bo'ling!", line]}), "rahmat", history=history
    )
    assert answer is not None and answer.messages == ["Sog' bo'ling!", line]


async def test_a_payment_question_still_gets_the_card() -> None:
    line = "To'lov uchun karta: 9860 1501 1048 3446 (Sultonbek Norkuziev)"
    answer = await _decide(
        Scripted({"messages": [line, "Chekni yuborsangiz, yozib qo'yaman."]}),
        "karta raqami qaysi?",
        history=_CARD_GIVEN,
    )
    assert answer is not None and answer.messages[0] == line


def test_the_rules_carry_the_doctors_notes_of_12_08() -> None:
    rules, services = agent.load_profile("sultonbek")
    assert "https://t.me/sultonbekdr" in rules and "rasm yubora olmaymiz" in rules
    assert "Doktor bolalarni faqat 10 yoshdan boshlab qabul qiladi." in rules
    assert "Yoshingiz nechada?" in rules and "birinchi ko'rik klinikada bo'lishi kerak" in rules
    assert "99% kafolat" in services and "3–4 weeks" in services


async def test_the_booked_time_repeated_is_still_a_nag() -> None:
    model = Scripted(
        {
            "messages": [
                "Qabulda doktor protezning turi va ko'rinishini tushuntiradi.",
                "10:00 ga yozish uchun chekni yuborasizmi?",
            ]
        }
    )
    answer = await _decide(model, "protez rasmlarini ko'rsam bo'ladimi?", history=_CARD_GIVEN)
    assert answer is not None and answer.messages == [
        "Qabulda doktor protezning turi va ko'rinishini tushuntiradi."
    ]


async def test_another_answer_to_the_age_question_is_not_the_age() -> None:
    history = [
        {"role": "user", "content": "moyagimda og'riq bor"},
        {"role": "assistant", "content": "Tushunarli.\n\nYoshingiz nechada?"},
        {"role": "user", "content": "bir oydan beri"},
        {"role": "assistant", "content": "Bir oydan beri ekan. Oldin davolanganmisiz?"},
    ]
    # Asked once, answered with something else: asking it once more is fine.
    model = Scripted({"messages": ["Tushunarli. Yoshingiz nechada?"]})
    answer = await _decide(model, "yo'q davolanmaganman", history=history)
    assert answer is not None and answer.messages == ["Tushunarli. Yoshingiz nechada?"]
    assert len(model.systems) == 1


async def test_a_cut_that_leaves_no_question_is_written_again() -> None:
    history = [
        {"role": "user", "content": "og'riq bor"},
        {"role": "assistant", "content": "Yoshingiz nechada?"},
        {"role": "user", "content": "35"},
    ]
    model = Scripted(
        {"messages": ["Tushunarli. Yoshingiz nechada?"]},
        {"messages": ["Tushunarli. Yoshingiz nechada?"]},
        {"messages": ["Tushunarli.", "Bu holat qachondan beri bor?"]},
    )
    answer = await _decide(model, "ha", history=history)
    assert answer is not None and answer.messages == ["Tushunarli.", "Bu holat qachondan beri bor?"]
    assert "told so far: age" in model.systems[-1]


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
    answer = await _decide(model, "denervatsiya nechpul")
    assert answer is not None and not any("9860" in m for m in answer.messages)
    assert answer.messages[0] == "Selektiv denervatsiya narxi 9 000 000 so'm."
    assert answer.cards == ["op:denervatsiya"]


async def test_a_question_asked_twice_without_an_answer_is_not_asked_a_third_time() -> None:
    history = [
        {"role": "user", "content": "tez bo'shanish bor, 1 yildan beri, davolanmaganman"},
        {"role": "assistant", "content": "Tushunarli.\n\nYoshingiz nechada?"},
        {"role": "user", "content": "Akmal"},
        {"role": "assistant", "content": "Akmal, tushunarli. Necha yoshdasiz?"},
    ]
    model = Scripted(
        {"messages": ["Toshkentdan ekansiz.", "Yoshingiz nechada?"]},
        {"messages": ["Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz. Kela olasizmi?"]},
    )
    answer = await _decide(model, "Toshkentdan", history=history)
    assert answer is not None and answer.messages == [
        "Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz. Kela olasizmi?"
    ]
    assert "already asked twice without an answer (age)" in model.systems[1]


async def test_tushunarli_once_per_reply() -> None:
    model = Scripted(
        {
            "messages": [
                "Tushunarli. Sababi irsiy bo'lishi mumkin.",
                "Tushunarli. Bunday holatlar doktorda ko'riladi.",
                "Kela olasizmi?",
            ],
            "known": {"name": "Dilshod", "place": "Namangan", "visit": None},
        }
    )
    answer = await _decide(model, "Namangandan")
    assert answer is not None and answer.messages == [
        "Tushunarli. Sababi irsiy bo'lishi mumkin.",
        "Bunday holatlar doktorda ko'riladi.",
        "Kela olasizmi?",
    ]


async def test_a_greeting_spelled_otherwise_is_not_said_twice() -> None:
    model = Scripted(
        {
            "messages": [
                "Ва алейкум ассалом. Мен доктор Султонбекнинг администраториман, исмим D.",
                "Сизга қандай ёрдам бера оламиз?",
            ]
        }
    )
    answer = await _decide(model, "ассалому алекум", script="uz-cyrl", first=True)
    assert answer is not None and answer.messages[0] == (
        "Ва алайкум ассалом. Мен доктор Султонбекнинг администраториман, исмим D."
    )


CARD = "9860 1501 1048 3446"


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
    answer = await _decide(
        model,
        "Сизлар фирибгарсизлар, пул тўладим ҳеч ким қўнғироқ қилмади, пулимни қайтаринглар!",
        script="uz-cyrl",
    )
    assert answer is not None and not any(CARD in m for m in answer.messages)
    assert answer.messages[-1] == "Чек расмини ва ёзилган вақтингизни юборинг."


async def test_i_have_paid_gets_the_receipt_asked_without_the_card() -> None:
    model = Scripted({"messages": ["Chek rasmini va qaysi vaqtga yozilganingizni yuboring."]})
    answer = await _decide(model, "To'ladim")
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
    answer = await _decide(model, "konsultatsiya narxi qancha?")
    assert answer is not None and not any(CARD in m for m in answer.messages)
    assert answer.messages[-1] == "Qanday masala bo'yicha yozyapsiz?"


async def test_the_card_number_stays_when_the_patient_asks_how_to_pay() -> None:
    model = Scripted({"messages": [f"To'lov uchun karta: {CARD} (Sultonbek Norkuziev)."]})
    answer = await _decide(model, "qaysi kartaga to'lasam bo'ladi?")
    assert answer is not None and any(CARD in m for m in answer.messages)


async def test_the_patients_own_time_answered_is_not_an_offer() -> None:
    """2026-12-09: "Bugun soat 20:00 da klinikaga borsam bo'ladimi?" -- the
    hours were cut as too early and the question left unanswered."""
    reply = {
        "messages": [
            "Klinikada qabul 09:00–16:00 gacha, 20:00 da klinika ishlamaydi.",
            "Qanday masala bo'yicha yozyapsiz?",
        ],
        "known": {"name": "", "place": "", "visit": ""},
    }
    answer = await _decide(Scripted(reply), "Bugun soat 20:00 da klinikaga borsam bo'ladimi?")
    assert answer is not None and answer.messages == reply["messages"]


async def test_the_age_asked_in_other_words_is_still_the_age() -> None:
    history = [
        {"role": "user", "content": "asbob yaxshi ishlamaydi"},
        {"role": "assistant", "content": "Yoshingiz nechada?"},
        {"role": "user", "content": "1 yil bo'ldi"},
        {"role": "assistant", "content": "Yoshingizni ham yozing: necha yoshdasiz?"},
        {"role": "user", "content": "ha ko'p dorilar ichganman"},
        {"role": "assistant", "content": "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"},
    ]
    model = Scripted(
        {"messages": ["Tushunarli, Ayub. Nechchi yoshdasiz?"]},
        {"messages": ["Ayub, qayerdansiz?"]},
    )
    answer = await _decide(model, "ayub", history=history)
    assert answer is not None and answer.messages == ["Ayub, qayerdansiz?"]


async def test_no_next_step_twice_gets_the_doctors_question_for_it() -> None:
    """2026-12-09, T1: "Tushunarli, dorilar ichgansiz." and nothing more."""
    history = [
        {"role": "user", "content": "asbob yaxshi ishlamaydi"},
        {"role": "assistant", "content": "Yoshingiz nechada?"},
        {"role": "user", "content": "1 yil bo'ldi"},
        {"role": "assistant", "content": "Yoshingizni ham yozing: necha yoshdasiz?"},
    ]
    model = Scripted(
        {"messages": ["Tushunarli, dorilar ichgansiz. Yoshingiz nechada?"]},
        {"messages": ["Tushunarli, dorilar ichgansiz. Yoshingiz nechada?"]},
        {"messages": ["Tushunarli. Yoshingiz nechada?"]},
    )
    answer = await _decide(model, "ha ko'p dorilar ichganman", history=history)
    assert answer is not None
    assert answer.messages[-1] == "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"
    assert "The next step is their name" in model.systems[-1]


async def test_a_latin_bubble_in_a_cyrillic_conversation_is_written_again() -> None:
    model = Scripted(
        {"messages": ["Тушунарли.", "Yoshingiz nechada?"]},
        {"messages": ["Тушунарли.", "Ёшингиз нечада?"]},
    )
    answer = await _decide(model, "асбоб яхши ишламебди", script="uz-cyrl")
    assert answer is not None and answer.messages == ["Тушунарли.", "Ёшингиз нечада?"]


async def test_a_latin_bubble_written_again_in_latin_is_put_in_cyrillic() -> None:
    model = Scripted(
        {"messages": ["Тушунарли.", "Yoshingiz nechada?"]},
        {"messages": ["Тушунарли.", "Yoshingiz nechada?"]},
    )
    answer = await _decide(model, "асбоб яхши ишламебди", script="uz-cyrl")
    assert answer is not None and answer.messages == ["Тушунарли.", "Ёшингиз нечада?"]


async def test_the_card_holders_latin_name_is_not_a_latin_bubble() -> None:
    assert not agent.language.foreign_alphabet(
        f"Тўлов учун карта: {CARD} (Sultonbek Norkuziev).", "uz-cyrl"
    )


async def test_the_introduction_is_its_own_bubble() -> None:
    model = Scripted(
        {
            "messages": [
                "Assalomu alaykum. Men doktor Sultonbekning administratoriman, ismim D.\n"
                "Biz bunday takliflar bilan shug'ullanmaymiz."
            ]
        }
    )
    answer = await _decide(model, "arzon kredit taklif qilamiz", first=True)
    assert answer is not None and answer.messages == [
        "Assalomu alaykum. Men doktor Sultonbekning administratoriman, ismim D.",
        "Biz bunday takliflar bilan shug'ullanmaymiz.",
    ]


def test_rules_carry_the_12_09_cases() -> None:
    rules = agent.load_profile("sultonbek")[0]
    for line in (
        "Never\n  say you are a person",
        "erkaklar shifokori (urolog-androlog)",
        "Kechikib javob berganim uchun uzr.",
        "NEVER\n  the card number",
        "Narxlar hamma bemorlar uchun bir xil, chegirma qilinmaydi.",
        "**Will not give the name or the place**",
        "**Answer every direct question first**",
    ):
        assert line in rules, line


async def test_a_receipt_asked_to_check_a_complaint_gets_no_card() -> None:
    """2026-12-09: "это развод какой-то?" -- "пришлите чек" and the card."""
    model = Scripted({"messages": ["Извините за задержку.", "Пришлите, пожалуйста, чек."]})
    answer = await _decide(model, "Вы вообще отвечаете?! Это развод какой-то?", script="ru")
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
    answer = await _decide(model, "ertaga 10:00")
    assert answer is not None and answer.messages[-1].startswith(f"To'lov uchun karta: {CARD}")
    assert "chek rasmini" in answer.messages[-1]


async def test_tushunarli_in_the_middle_of_a_bubble_is_dropped() -> None:
    model = Scripted(
        {"messages": ["Ertaga 10:00 bo'sh. Tushunarli. Bunday holatlar davolanadi.", "Kelasizmi?"]}
    )
    answer = await _decide(model, "ertaga 10 da bo'ladimi")
    assert answer is not None
    assert answer.messages[0] == "Ertaga 10:00 bo'sh. Bunday holatlar davolanadi."


async def test_salom_said_back_is_not_a_second_greeting() -> None:
    model = Scripted(
        {
            "messages": [
                "Salom. Men doktor Sultonbekning administratoriman, ismim D.",
                "Yoshingiz nechada?",
            ]
        }
    )
    answer = await _decide(model, "Salom. Varikotsele bor, 6 oy", first=True)
    assert answer is not None and answer.messages[0] == (
        "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D."
    )


async def test_the_name_asked_once_and_not_answered_is_the_next_step_still() -> None:
    history = [
        {"role": "user", "content": "varikotsele operatsiyasi qancha?"},
        {
            "role": "assistant",
            "content": "Narxi 4 500 000 so'm.\n\n"
            "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?",
        },
    ]
    model = Scripted(
        {
            "messages": [
                "Chegirma qilinmaydi.",
                "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?",
            ]
        },
        {"messages": ["Chegirma qilinmaydi.", "Qulay murojaat uchun ismingizni yozing."]},
    )
    answer = await _decide(model, "bu ham qimmat, chegirma qiling", history=history)
    assert answer is not None
    assert answer.messages == ["Chegirma qilinmaydi.", "Qulay murojaat uchun ismingizni yozing."]
    assert "The next step is their name" in model.systems[-1]


async def test_what_the_patient_told_unasked_is_not_asked() -> None:
    """2026-12-09, T26: "tug'ilgandan beri, doktorga ko'rsatmaganmiz" -- then
    "Oldin boshqa doktorlarga ko'rsatganmisiz?"."""
    history = [
        {"role": "user", "content": "o'g'lim 12 yoshda, ortiqcha vazni bor"},
        {"role": "assistant", "content": "Tug'ilgandan beri shundaymi yoki keyinroq semirdimi?"},
    ]
    model = Scripted(
        {"messages": ["Tushunarli. Oldin boshqa doktorlarga ko'rsatganmisiz?"]},
        {"messages": ["Tushunarli. Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"]},
    )
    answer = await _decide(model, "tug'ilgandan beri, doktorga ko'rsatmaganmiz", history=history)
    assert answer is not None
    assert answer.messages == ["Tushunarli. Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"]


def test_a_question_about_seeing_the_doctor_is_not_treated_before() -> None:
    assert agent._told(None, "doktorga ko'rinsam bo'ladimi? dori ichsam bo'ladimi?") == set()
    assert agent._told(None, "мне 35 лет") == {"age"}


async def test_a_new_time_for_an_online_booking_stays_online() -> None:
    history = [
        {"role": "user", "content": "ertaga 20:00"},
        {
            "role": "assistant",
            "content": "Yaxshi, ertaga 20:00 ga onlayn konsultatsiyaga yozib qo'yishim mumkin.",
        },
        {"role": "user", "content": "qimmat ekan, kunduzi qancha?"},
        {"role": "assistant", "content": "Kunduzgi konsultatsiya 330 000 so'm."},
    ]
    model = Scripted(
        {"messages": ["Yaxshi, ertaga 10:00 ga klinikaga qabulga yozib qo'yishim mumkin."]}
    )
    answer = await _decide(model, "ertaga 10:00", history=history)
    assert answer is not None
    assert answer.messages[0] == (
        "Yaxshi, ertaga 10:00 ga onlayn konsultatsiyaga yozib qo'yishim mumkin."
    )


async def test_a_patient_who_now_comes_to_the_clinic_is_booked_at_the_clinic() -> None:
    history = [
        {
            "role": "assistant",
            "content": "Yaxshi, ertaga 20:00 ga onlayn konsultatsiyaga yozib qo'yishim mumkin.",
        },
    ]
    model = Scripted(
        {"messages": ["Yaxshi, ertaga 10:00 ga klinikaga qabulga yozib qo'yishim mumkin."]}
    )
    answer = await _decide(model, "yo'q, klinikaga kelaman, ertaga 10:00", history=history)
    assert answer is not None and "klinikaga qabulga" in answer.messages[0]


async def test_the_booked_time_is_said_once_per_reply() -> None:
    model = Scripted(
        {
            "messages": [
                "Ha, ertaga 10:00 ga klinikaga qabulga yozishim mumkin. Sababini doktor aytadi.",
                "Yaxshi, ertaga 10:00 ga klinikaga qabulga yozib qo'yishim mumkin."
                " Kunduzgi konsultatsiya narxi 330 000 so'm.",
            ]
        }
    )
    answer = await _decide(model, "ertaga 10 da bo'ladimi?")
    assert answer is not None and answer.messages[:2] == [
        "Sababini doktor aytadi.",
        "Yaxshi, ertaga 10:00 ga klinikaga qabulga yozib qo'yishim mumkin."
        " Kunduzgi konsultatsiya narxi 330 000 so'm.",
    ]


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
    answer = await _decide(model, "Narkoz bilan qancha bo'ladi?")
    assert answer is not None and answer.messages == [as_on_the_card]
    assert len(model.systems) == 2


async def test_the_hydrocele_price_is_allowed_and_brings_its_card() -> None:
    said = (
        "Vodyanka (gidrotsele) operatsiyasi narxi 5 000 000 so'm, barcha xarajatlar narx ichida. "
        "Narkoz va unga tahlillar kerak bo'lsa, +2 000 000 so'm qo'shiladi."
    )
    model = Scripted({"messages": [said], "cards": []})
    answer = await _decide(model, "Vodyanka operatsiyasi narxi qancha?")
    assert answer is not None and answer.messages[0] == said
    assert answer.cards == ["op:gidrotsele"]
    assert len(model.systems) == 1


async def test_sums_in_a_cyrillic_reply_are_written_in_cyrillic() -> None:
    """Live, 2026-12-14: a Cyrillic chat got "30 000 000 so'm" and "12 000 AQSh
    dollari" copied in Latin from SERVICES."""
    said = "1 компонентли имплант — 30 000 000 so'm. 3 компонентли — $12 000 (12 000 AQSh dollari)."
    model = Scripted({"messages": [said], "cards": []})
    answer = await _decide(model, "Имплант нархи қанча?", script="uz-cyrl")
    assert answer is not None and answer.messages == [
        "1 компонентли имплант — 30 000 000 сўм. 3 компонентли — $12 000 (12 000 АҚШ доллари)."
    ]
    assert answer.cards == ["op:falloprotez", "op:falloprotez-uch"]


def test_the_patients_misspelling_is_not_echoed_in_cyrillic() -> None:
    """Live, 2026-12-14: "Агар сиз импилантни..." and "Муроджон, қаердандсиз?"."""
    assert agent._tidy_cyrillic("Импилант (протез) икки хил. Муроджон, қаердандсиз?") == (
        "Имплант (протез) икки хил. Муроджон, қаердансиз?"
    )
