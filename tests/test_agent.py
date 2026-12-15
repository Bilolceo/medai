"""The agent (app.services.agent): the profile, the prompt, the stages of
decide() -- the draft, the alphabet, safety -- and the reply as rendered."""

from app.services import agent, callbacks, handoff, language, promo_images
from tests.agent_support import CARD, IMAGES, NOW, SLOTS, Scripted, answer_to


def test_the_profile_is_named_by_the_settings_and_must_exist() -> None:
    assert agent.profile_of({"agent_profile": "sultonbek"}) == "sultonbek"
    assert agent.profile_of({"agent_profile": "../etc"}) is None
    assert agent.profile_of({"agent_profile": "nobody"}) is None
    assert agent.profile_of({}) is None


def test_the_prompt_carries_the_rules_services_book_and_script() -> None:
    prompt = agent.system_prompt("sultonbek", now_local=NOW, slots=SLOTS, cards_sent=["day"])
    assert "Qachondan beri" in prompt or "qachondan beri" in prompt
    assert "30 000 000 so'm" in prompt
    assert "Nothing is left today" in prompt and "09:00" in prompt
    assert "CARDS SENT in this conversation\nday" in prompt


async def test_not_json_is_asked_again_then_given_up() -> None:
    assert await answer_to(Scripted("salom", "hali ham matn"), "salom") is None
    answer = await answer_to(Scripted("salom", {"messages": ["Va alaykum assalom."]}), "salom")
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
    answer = await answer_to(model, "Moyagim birdan qattiq og'rib shishib ketdi, isitmam bor")
    assert answer is not None and answer.handoff
    assert answer.messages[0].startswith("Bu kechiktirib bo'lmaydigan holat")


async def test_an_emergency_answered_well_is_left_alone() -> None:
    line = "Bu kechiktirib bo'lmaydigan holat, bugunoq keling. Qayerdasiz?"
    answer = await answer_to(
        Scripted({"messages": [line]}), "Siya olmayapman, qorin qattiq og'riyapti"
    )
    assert answer is not None and answer.messages == [line]


def test_one_sign_is_no_emergency() -> None:
    assert not agent.is_emergency("Birdan boshlandi")
    assert agent.is_emergency("qon ketyapti")
    assert agent.is_emergency("shishib ketdi, isitma bor")


async def test_an_echo_of_the_patient_is_asked_again() -> None:
    model = Scripted({"messages": ["Inplant narxi qancha"]}, {"messages": ["30 000 000 so'm."]})
    answer = await answer_to(model, "Inplant narxi qancha")
    assert answer is not None and answer.messages == ["30 000 000 so'm."]


async def test_the_same_reply_twice_is_asked_again() -> None:
    history = [
        {"role": "user", "content": "Ereksiya muammosi bor"},
        {"role": "assistant", "content": "Bu holat qachondan beri bor?"},
    ]
    model = Scripted(
        {"messages": ["Bu holat qachondan beri bor?"]}, {"messages": ["Davolanganmisiz?"]}
    )
    answer = await answer_to(model, "2 yil", history)
    assert answer is not None and answer.messages == ["Davolanganmisiz?"]


async def test_a_complaint_about_the_clinic_goes_to_a_person() -> None:
    model = Scripted({"messages": ["Tushunarli, tekshiramiz."]})
    answer = await answer_to(model, "Pulimni qaytaring, aldadinglar!")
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
    assert await answer_to(model, "1 yil", history) is None


async def test_the_same_question_asked_again_may_get_the_same_answer() -> None:
    history = [
        {"role": "user", "content": "konsultatsiya narxi qancha"},
        {"role": "assistant", "content": "Narxi 330 000 so'm."},
    ]
    answer = await answer_to(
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


def test_the_rules_invite_to_the_clinic_and_offer_online_only_when_asked() -> None:
    rules, services = agent.load_profile("sultonbek")
    assert "Invite to the clinic" in rules
    assert "Online for a Tashkent patient only when they bring it up" in rules
    assert "Klinikaga kelasizmi yoki" not in rules  # the old either-or question is gone
    assert "Uzoqda bo'lsangiz" not in rules


def test_the_rules_carry_the_doctors_notes_of_12_08() -> None:
    rules, services = agent.load_profile("sultonbek")
    assert "https://t.me/sultonbekdr" in rules and "rasm yubora olmaymiz" in rules
    assert "Doktor bolalarni faqat 10 yoshdan boshlab qabul qiladi." in rules
    assert "Yoshingiz nechada?" in rules and "birinchi ko'rik klinikada bo'lishi kerak" in rules
    assert "99% kafolat" in services and "3–4 weeks" in services


async def test_a_latin_bubble_in_a_cyrillic_conversation_is_written_again() -> None:
    model = Scripted(
        {"messages": ["Тушунарли.", "Yoshingiz nechada?"]},
        {"messages": ["Тушунарли.", "Ёшингиз нечада?"]},
    )
    answer = await answer_to(model, "асбоб яхши ишламебди", script="uz-cyrl")
    assert answer is not None and answer.messages == ["Тушунарли.", "Ёшингиз нечада?"]


async def test_a_latin_bubble_written_again_in_latin_is_put_in_cyrillic() -> None:
    model = Scripted(
        {"messages": ["Тушунарли.", "Yoshingiz nechada?"]},
        {"messages": ["Тушунарли.", "Yoshingiz nechada?"]},
    )
    answer = await answer_to(model, "асбоб яхши ишламебди", script="uz-cyrl")
    assert answer is not None and answer.messages == ["Тушунарли.", "Ёшингиз нечада?"]


async def test_the_card_holders_latin_name_is_not_a_latin_bubble() -> None:
    assert not language.foreign_alphabet(
        f"Тўлов учун карта: {CARD} (Sultonbek Norkuziev).", "uz-cyrl"
    )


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


def test_rules_carry_somebody_else_and_the_minor_writing() -> None:
    rules, _ = agent.load_profile("sultonbek")
    assert "Somebody else to be seen too" in rules
    assert "Вояга етмаганлар учун доктор кўриги" in rules
    assert "Sizni birinchi marta" in rules
