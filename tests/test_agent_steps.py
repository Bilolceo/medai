"""The doctor's order of questions (app.services.agent.steps)."""

from app.services.agent import steps
from tests.agent_support import KNOWN, REX, Scripted, answer_to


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
    answer = await answer_to(model, "testosteron olsam bo'ladimi", history)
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
    answer = await answer_to(model, "ha", history)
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
    answer = await answer_to(model, "ha", history)
    assert answer is not None and answer.messages == ["Tushunarli."]


async def test_a_line_already_said_is_not_said_again() -> None:
    """2026-11-25, bilolceo: the testosterone line three replies running."""
    line = "Testosteronni qayerdan va qanday olishni doktor konsultatsiyada tushuntirib beradi."
    history = [
        {"role": "user", "content": "Menga testesterton kerak szda bormi"},
        {"role": "assistant", "content": f"{line}\n\nQanday masala bo'yicha yozyapsiz?"},
    ]
    model = Scripted({"messages": [line, "Bu holat qachondan beri bor?"]})
    answer = await answer_to(model, "Shu testesteron boyicha kerak", history)
    assert answer is not None and answer.messages == ["Bu holat qachondan beri bor?"]


async def test_a_reply_that_only_repeats_is_written_again() -> None:
    line = "Testosteronni qayerdan va qanday olishni doktor konsultatsiyada tushuntirib beradi."
    history = [
        {"role": "user", "content": "testosteron kerak"},
        {"role": "assistant", "content": line},
    ]
    model = Scripted({"messages": [line]}, {"messages": ["Sport bilan shug'ullanasizmi?"]})
    answer = await answer_to(model, "sportchiman", history)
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
    answer = await answer_to(model, "Qachon borsam bo'ladi? Sardor")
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
    answer = await answer_to(model, "kunduzi")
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
    answer = await answer_to(model, "qachon borsam bo'ladi", history)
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
    answer = await answer_to(model, "ug'lim 14 yosh jinsiy olati 7cm normami?")
    assert answer is not None and answer.messages[1].startswith("Ismingiz")
    assert "their name (step 4)" in model.systems[1]


async def test_working_hours_are_not_an_offered_time() -> None:
    model = Scripted(
        {
            "messages": ["Doktor 09:00–16:00 da qabul qiladi. Ismingiz nima?"],
            "known": {"name": None, "place": None, "visit": None},
        }
    )
    answer = await answer_to(model, "ish vaqtingiz qanaqa")
    assert answer is not None and len(answer.messages) == 1


async def test_a_booking_promise_with_no_next_step_is_written_again() -> None:
    """2026-11-27, med.uz.ai: "Хоп, ёзиб қўяман." and the conversation stood still."""
    model = Scripted(
        {"messages": ["Хоп, ёзиб қўяман."]},
        {"messages": ["Хоп, ёзиб қўяман. Исмингиз нима, сизга қандай мурожаат қилсам бўлади?"]},
    )
    answer = await answer_to(model, "Хоп йозиб койн", script="uz-cyrl")
    assert answer is not None and answer.messages[0].endswith("бўлади?")
    assert "book them and asks nothing" in model.systems[1]


async def test_a_booking_with_the_time_and_card_is_not_a_stall() -> None:
    model = Scripted(
        {
            "messages": ["Yaxshi, ertaga 09:00 ga yozib qo'yaman."],
            "known": {"name": "Ayub", "place": "Jizzax", "visit": "online"},
        }
    )
    answer = await answer_to(model, "09:00")
    assert answer is not None and len(model.systems) == 1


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
    answer = await answer_to(model, "yo'q davolanmaganman")
    assert answer is not None and answer.messages[0].startswith("Ismingiz")
    assert "will come to the clinic" not in model.systems[1]  # name and place first
    assert "their name (step 4)" in model.systems[1]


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
    answer = await answer_to(model, "Qachon borsam bo'ladi? Sardor")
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
    answer = await answer_to(model, "onlayn bormi?")
    assert answer is not None and len(model.systems) == 1


async def test_another_answer_to_the_age_question_is_not_the_age() -> None:
    history = [
        {"role": "user", "content": "moyagimda og'riq bor"},
        {"role": "assistant", "content": "Tushunarli.\n\nYoshingiz nechada?"},
        {"role": "user", "content": "bir oydan beri"},
        {"role": "assistant", "content": "Bir oydan beri ekan. Oldin davolanganmisiz?"},
    ]
    # Asked once, answered with something else: asking it once more is fine.
    model = Scripted({"messages": ["Tushunarli. Yoshingiz nechada?"]})
    answer = await answer_to(model, "yo'q davolanmaganman", history=history)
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
    answer = await answer_to(model, "ha", history=history)
    assert answer is not None and answer.messages == ["Tushunarli.", "Bu holat qachondan beri bor?"]
    assert "told so far: age" in model.systems[-1]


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
    answer = await answer_to(model, "Toshkentdan", history=history)
    assert answer is not None and answer.messages == [
        "Doktor ko'rigiga klinikaga kelishingizni tavsiya qilamiz. Kela olasizmi?"
    ]
    assert "already asked twice without an answer (age)" in model.systems[1]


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
    answer = await answer_to(Scripted(reply), "Bugun soat 20:00 da klinikaga borsam bo'ladimi?")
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
    answer = await answer_to(model, "ayub", history=history)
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
    answer = await answer_to(model, "ha ko'p dorilar ichganman", history=history)
    assert answer is not None
    assert answer.messages[-1] == "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"
    assert "The next step is their name" in model.systems[-1]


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
    answer = await answer_to(model, "bu ham qimmat, chegirma qiling", history=history)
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
    answer = await answer_to(model, "tug'ilgandan beri, doktorga ko'rsatmaganmiz", history=history)
    assert answer is not None
    assert answer.messages == ["Tushunarli. Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?"]


def test_a_question_about_seeing_the_doctor_is_not_treated_before() -> None:
    assert steps.told_unasked(None, "doktorga ko'rinsam bo'ladimi? dori ichsam bo'ladimi?") == set()
    assert steps.told_unasked(None, "мне 35 лет") == {"age"}


def test_somebody_else_brought_in_is_told_from_the_patient_talking() -> None:
    for message in (
        "Амакимми огли хам шунака огрик боляпти",
        "Уни хам обкесам боладми",
        "akamni ham olib kelsam bo'ladimi",
        "do'stim ham kelmoqchi",
        "брат тоже хочет записаться",
    ):
        assert steps.someone_else(message), message
    for message in (
        "men ham kelaman",
        "aka, narxi qancha?",
        "ham og'riq ham shish bor",
        "o'g'riq kuchaygan, ham qizil dog' bor",
        "Kunduzi ham bo'ladimi?",
        "ertaga birga borsam bo'ladimi",
    ):
        assert not steps.someone_else(message), message


async def test_somebody_elses_age_and_duration_are_not_the_patients_asked_again() -> None:
    """The cousin's age and how long were cut as asked again, and the reply
    was left with no question."""
    model = Scripted(
        {"messages": ["Ҳа, олиб келсангиз бўлади.", "Унинг ёши нечада? Неча ёшда?"]},
        {"messages": ["Бу ҳолат унда қачондан бери бор?"], "known": KNOWN},
    )
    answer = await answer_to(
        model,
        "Хоп\nАмакимми огли хам шунака огрик боляпти\nУни хам обкесам боладми",
        history=REX,
        script="uz-cyrl",
    )
    assert answer is not None
    assert answer.messages == ["Ҳа, олиб келсангиз бўлади.", "Унинг ёши нечада? Неча ёшда?"]
    later = [
        *REX,
        {"role": "user", "content": "Амакимми огли хам шунака огрик боляпти"},
        {"role": "assistant", "content": "Ҳа, 30 ёшли киши қабулга келса бўлади. Унинг исми нима?"},
    ]
    answer = await answer_to(model, "Плутон", history=later, script="uz-cyrl")
    assert answer is not None and answer.messages == ["Бу ҳолат унда қачондан бери бор?"]


async def test_what_is_left_after_a_cut_said_before_is_written_again() -> None:
    """ "Ҳа, 30 ёшли киши қабулга келса бўлади." twice running: its question
    cut, the line before it was all that went -- a line with a question mark
    of its own is no next step either when it was sent before."""
    history = [
        {"role": "user", "content": "og'riq bor"},
        {"role": "assistant", "content": "Yoshingiz nechada?"},
        {"role": "user", "content": "35"},
        {"role": "assistant", "content": "Og'riq qayerda, aniqroq yozib bera olasizmi?"},
    ]
    draft = {"messages": ["Yoshingiz nechada?", "Og'riq qayerda, aniqroq yozib bera olasizmi?"]}
    model = Scripted(draft, draft, {"messages": ["Bu holat qachondan beri bor?"]})
    answer = await answer_to(model, "ha", history=history)
    assert answer is not None and answer.messages == ["Bu holat qachondan beri bor?"]
    assert len(model.systems) == 3
