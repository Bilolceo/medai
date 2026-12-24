"""The greeting, the introduction and the text (app.services.agent.wording)."""

from app.services.agent import wording
from tests.agent_support import Scripted, answer_to


def test_latin_letters_in_a_cyrillic_word_are_made_cyrillic() -> None:
    assert wording.tidy_cyrillic("Oldин бу бўйича") == "Олдин бу бўйича"
    for slip in ("администраторииман", "администраторман", "администратори ман"):
        assert wording.tidy_cyrillic(f"Мен {slip}") == "Мен администраториман"
    assert wording.tidy_cyrillic("Oldin bu bo'yicha") == "Oldin bu bo'yicha"


async def test_a_card_written_into_the_text_is_taken_out() -> None:
    model = Scripted(
        {
            "messages": [
                "Narxi 9 000 000 so'm.\n\n📎 op:denervatsiya\n\nMahalliy og'riqsizlantirish."
            ],
            "cards": ["op:denervatsiya"],
        }
    )
    answer = await answer_to(model, "denervatsiya narxi qancha")
    assert answer is not None
    assert answer.messages == ["Narxi 9 000 000 so'm.\n\nMahalliy og'riqsizlantirish."]
    assert answer.cards == ["op:denervatsiya"]


def test_tsiya_is_written_the_cyrillic_way() -> None:
    assert wording.tidy_cyrillic("аввал консультатсия") == "аввал консультация"
    assert wording.tidy_cyrillic("аввал консултация") == "аввал консультация"


async def test_a_placeholder_copied_from_the_rules_is_taken_out() -> None:
    answer = await answer_to(Scripted({"messages": ["<Name>, qayerdansiz?"]}), "ayub")
    assert answer is not None and answer.messages == ["Qayerdansiz?"]


async def test_the_first_reply_introduces_even_without_a_greeting() -> None:
    """2026-11-27, med.uz.ai: "Кабулга кемокчийдм" and no introduction."""
    model = Scripted({"messages": ["Қандай масала ёки шикоят бўйича қабулга келмоқчисиз?"]})
    answer = await answer_to(model, "Кабулга кемокчийдм", script="uz-cyrl", first=True)
    assert answer is not None and answer.messages == [
        "Ассалому алайкум. Мен доктор Султонбекнинг администраториман, исмим D.",
        "Қандай масала ёки шикоят бўйича қабулга келмоқчисиз?",
    ]


async def test_a_greeting_without_the_introduction_gets_it() -> None:
    model = Scripted({"messages": ["Va alaykum assalom. Sizga qanday yordam bera olamiz?"]})
    answer = await answer_to(model, "assalomu alaykum", first=True)
    assert answer is not None and answer.messages == [
        "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D.",
        "Sizga qanday yordam bera olamiz?",
    ]


async def test_no_second_introduction_later_in_the_conversation() -> None:
    history = [
        {"role": "user", "content": "salom"},
        {"role": "assistant", "content": "Va alaykum assalom. Men doktor ... ismim D."},
    ]
    answer = await answer_to(
        Scripted({"messages": ["Bu holat qachondan beri bor?"]}), "og'riq", history
    )
    assert answer is not None and answer.messages == ["Bu holat qachondan beri bor?"]


async def test_an_introduction_without_a_greeting_gets_the_greeting() -> None:
    model = Scripted(
        {"messages": ["Мен доктор Султонбекнинг администраториман, исмим D.", "Қандай масала?"]}
    )
    answer = await answer_to(model, "Кабулга кемокчийдм", script="uz-cyrl", first=True)
    assert answer is not None and answer.messages[0] == (
        "Ассалому алайкум. Мен доктор Султонбекнинг администраториман, исмим D."
    )


async def test_a_greeting_is_answered_with_va_alaykum_assalom() -> None:
    model = Scripted(
        {
            "messages": [
                "Assalomu alaykum. Men doktor Sultonbekning administratoriman, ismim D.",
                "Sizga qanday yordam bera olamiz?",
            ]
        }
    )
    answer = await answer_to(model, "assalomu alekum", first=True)
    assert answer is not None and answer.messages[0] == (
        "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D."
    )


async def test_half_an_introduction_is_completed_in_its_alphabet() -> None:
    model = Scripted(
        {"messages": ["Ва алайкум ассалом. Исмим D.", "Қандай масала бўйича ёздингиз?"]}
    )
    answer = await answer_to(model, "ассалому алекум", script="uz-cyrl")
    assert answer is not None and answer.messages[0] == (
        "Ва алайкум ассалом. Мен доктор Султонбекнинг администраториман, исмим D."
    )


async def test_a_whole_introduction_is_left_as_it_is() -> None:
    line = "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D."
    answer = await answer_to(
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
    answer = await answer_to(model, "асбоб яхши ишламебди", script="uz-cyrl")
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
    answer = await answer_to(model, "Xorazmdan")
    assert answer is not None and answer.messages[0] == line


async def test_tushunarli_once_per_reply() -> None:
    model = Scripted(
        {
            "messages": [
                "Tushunarli. Sababi irsiy bo'lishi mumkin.",
                "Tushunarli. Bunday holatlar doktorda ko'riladi.",
                "Kela olasizmi?",
            ],
            "known": {"name": "Dilshod", "place": "Toshkent", "visit": None},
        }
    )
    answer = await answer_to(model, "Toshkentdan")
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
    answer = await answer_to(model, "ассалому алекум", script="uz-cyrl", first=True)
    assert answer is not None and answer.messages[0] == (
        "Ва алайкум ассалом. Мен доктор Султонбекнинг администраториман, исмим D."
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
    answer = await answer_to(model, "arzon kredit taklif qilamiz", first=True)
    assert answer is not None and answer.messages == [
        "Assalomu alaykum. Men doktor Sultonbekning administratoriman, ismim D.",
        "Biz bunday takliflar bilan shug'ullanmaymiz.",
    ]


async def test_tushunarli_in_the_middle_of_a_bubble_is_dropped() -> None:
    model = Scripted(
        {"messages": ["Ertaga 10:00 bo'sh. Tushunarli. Bunday holatlar davolanadi.", "Kelasizmi?"]}
    )
    answer = await answer_to(model, "ertaga 10 da bo'ladimi")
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
    answer = await answer_to(model, "Salom. Varikotsele bor, 6 oy", first=True)
    assert answer is not None and answer.messages[0] == (
        "Va alaykum assalom. Men doktor Sultonbekning administratoriman, ismim D."
    )


def test_kazakh_letters_are_written_in_uzbek_cyrillic() -> None:
    assert wording.tidy_cyrillic("Кундүзги консультация") == "Кундузги консультация"
    assert wording.tidy_cyrillic("Өзингиз") == "Ўзингиз"
    assert wording.tidy_cyrillic("Kunduzgi konsultatsiya") == "Kunduzgi konsultatsiya"


def test_an_acknowledgement_is_the_agents_to_answer_unless_the_exchange_is_closed() -> None:
    said = [
        {"role": "user", "content": "narxi qancha"},
        {"role": "assistant", "content": "Kunduzgi konsultatsiya narxi 330 000 so'm."},
    ]
    assert not wording.stays_silent("rahmat", said)
    assert not wording.stays_silent("narxi qancha", said)
    assert not wording.stays_silent("👍", [])
    farewell = [*said, {"role": "user", "content": "rahmat"}]
    farewell.append({"role": "assistant", "content": "Sog' bo'ling!"})
    assert wording.stays_silent("👍", farewell)
    assert wording.stays_silent("ok", farewell)
    again = [*said, {"role": "user", "content": "ok"}, {"role": "assistant", "content": "Mayli."}]
    assert wording.stays_silent("xop", again)
    assert not wording.stays_silent("yana savolim bor", again)
