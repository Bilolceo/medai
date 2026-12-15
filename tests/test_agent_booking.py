"""The visit and its time (app.services.agent.booking)."""

from app.rag.llm import ChatMessage
from app.services.agent import booking
from app.services.agent.model import Answer
from app.services.agent.moment import has_visit
from tests.agent_support import KNOWN, REX, Scripted, answer_to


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
    answer = await answer_to(model, "ertaga 10:00", history=history)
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
    answer = await answer_to(model, "yo'q, klinikaga kelaman, ertaga 10:00", history=history)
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
    answer = await answer_to(model, "ertaga 10 da bo'ladimi?")
    assert answer is not None and answer.messages[:2] == [
        "Sababini doktor aytadi.",
        "Yaxshi, ertaga 10:00 ga klinikaga qabulga yozib qo'yishim mumkin."
        " Kunduzgi konsultatsiya narxi 330 000 so'm.",
    ]


async def test_the_card_lines_time_is_the_booking_said_once() -> None:
    """ "Ҳа, эртага 10:00 га …", "Яхши, эртага 10:00 га клиникага қабулга ёзиб
    қўйишим мумкин." and "… сизни эртага 10:00 га ёзиб қўяман." in one reply."""
    card_line = (
        "Кундузги консультация нархи 330 000 сўм. Қабулга ёзилиш учун 50% — 165 000 сўм"
        " олдиндан тўланади. Тўлов учун карта: 9860 1501 1048 3446 (Sultonbek Norkuziev)."
        " Тўлаб, чек расмини ва телефон рақамингизни юборсангиз, сизни эртага 10:00 га ёзиб"
        " қўяман."
    )
    model = Scripted(
        {
            "messages": [
                "Ҳа, эртага 10:00 га боришингиз мумкин.",
                "Яхши, эртага 10:00 га клиникага қабулга ёзиб қўйишим мумкин.",
                card_line,
            ],
            "known": KNOWN,
        }
    )
    answer = await answer_to(model, "Эртага 10 га борми?", history=REX, script="uz-cyrl")
    assert answer is not None
    assert answer.messages[0] == "Ҳа, эртага 10:00 га боришингиз мумкин."
    assert not any("қўйишим мумкин" in m for m in answer.messages)
    assert "сизни эртага 10:00 га ёзиб қўяман" in answer.messages[-1]


def test_the_writers_own_age_is_the_last_one_they_gave() -> None:
    assert booking.writer_age(REX, "Качон борй") == 10
    assert booking.writer_age(REX[:3], "ок") == 7
    assert booking.writer_age([], "мне 15, болит") == 15
    assert booking.writer_age([], "35 yoshdaman") == 35
    assert booking.writer_age([], "salom") is None


async def test_a_minor_writing_themselves_is_told_a_parent_comes() -> None:
    model = Scripted(
        {
            "messages": [
                "Тушунарли.",
                "Сиз узоқда экансиз. Болани биринчи марта доктор клиникада ўзи кўриши шарт —"
                " онлайн кўриб бўлмайди. Кела оласизми?",
            ],
            "known": {"name": "Рекс", "place": "Сирдарё"},
        }
    )
    answer = await answer_to(model, "Сырдаре", history=REX[:-1], script="uz-cyrl")
    assert answer is not None
    assert answer.messages[-1] == (
        "Сиз узоқда экансиз. Сизни биринчи марта доктор клиникада ўзи кўриши шарт — онлайн"
        " кўриб бўлмайди. Вояга етмаганлар учун доктор кўриги ота-онангиздан бири билан"
        " бўлади. Кела оласизми?"
    )
    # Said once: not again with the booking.
    history = [*REX, {"role": "assistant", "content": answer.messages[-1]}]
    model = Scripted(
        {"messages": ["Ҳа, эртага 10:00 га клиникага қабулга ёзиб қўяман."], "known": KNOWN}
    )
    again = await answer_to(model, "Эртага 10 га борми?", history=history, script="uz-cyrl")
    assert again is not None and not any("ота-она" in m for m in again.messages)


async def test_a_parent_writing_for_their_child_is_not_told_to_bring_a_parent() -> None:
    history = [
        {"role": "user", "content": "o'g'lim 14 yosh, moyagida og'riq bor"},
        {"role": "assistant", "content": "Bu holat qachondan beri bor?"},
        {"role": "user", "content": "1 oy"},
    ]
    model = Scripted(
        {
            "messages": [
                "Bolani birinchi marta doktor klinikada o'zi ko'rishi shart — onlayn ko'rib"
                " bo'lmaydi. Kela olasizmi?"
            ],
            "known": {"name": "Aziz", "place": "Toshkent"},
        }
    )
    answer = await answer_to(model, "Toshkentdan", history=history)
    assert answer is not None and answer.messages == [
        "Bolani birinchi marta doktor klinikada o'zi ko'rishi shart — onlayn ko'rib bo'lmaydi."
        " Kela olasizmi?"
    ]


def _seven_then_ten() -> list[ChatMessage]:
    return [
        ChatMessage(role="user", content="Chek"),
        ChatMessage(role="assistant", content="Qaysi vaqtga yozilmoqchisiz?"),
    ]


async def test_a_bare_hour_is_answered_with_its_day() -> None:
    """Live, 2026-12-15: "10" -- "10:00 ga yozib qo'yamiz", no day said."""
    model = Scripted({"messages": ["10:00 ga yozib qo'yamiz.", "Ismingiz nima?"]})
    answer = await answer_to(model, "10", history=_seven_then_ten())
    # Saturday afternoon: ten o'clock is next free on Monday.
    assert answer.messages == ["Dushanba kuni 10:00 ga yozib qo'yamiz.", "Ismingiz nima?"]


async def test_the_day_is_said_in_the_patients_alphabet_and_before_the_hour_word() -> None:
    model = Scripted({"messages": ["Яхши, соат 10:00 га ёзиб қўйишим мумкин."]})
    answer = await answer_to(model, "10 да", history=_seven_then_ten(), script="uz-cyrl")
    assert answer.messages[0] == "Яхши, душанба куни соат 10:00 га ёзиб қўйишим мумкин."


async def test_a_day_already_named_is_left_alone() -> None:
    for history, message in (
        ([ChatMessage(role="assistant", content="Seshanba kuni soat nechada?")], "10"),
        (_seven_then_ten(), "juma 10 da"),
    ):
        model = Scripted({"messages": ["10:00 ga yozib qo'yishim mumkin."]})
        answer = await answer_to(model, message, history=history)
        assert answer.messages[0] == "10:00 ga yozib qo'yishim mumkin."


async def test_nobody_is_told_they_are_booked_before_they_are() -> None:
    """Live, 2026-12-15: "Ha, 10:00 ga yozib qo'ydim." -- unpaid, in no book."""
    history = [ChatMessage(role="assistant", content="Ertaga 10:00 bo'sh. Qayerdansiz?")]
    model = Scripted({"messages": ["Ha, 10:00 ga yozib qo'ydim.", "Telefon raqamingizni yozing."]})
    answer = await answer_to(model, "Toshkent", history=history)
    assert answer.messages[0] == "Ha, 10:00 ga yozib qo'yishim mumkin."


def test_booked_is_said_to_whoever_is_and_a_number_may_be_written_down() -> None:
    def after(text: str, *, booked: bool = False, lead: dict[str, str] | None = None) -> str:
        answer = Answer(messages=[text], lead=lead)
        booking.not_booked_yet(answer, booked)
        return answer.messages[0]

    said = "Ha, ertaga 10:00 ga yozib qo'ydim."
    assert after(said, booked=True) == said
    assert after(said, lead={"phone": "+998901234567"}) == said
    assert after("Raqamingizni yozib qo'ydim.") == "Raqamingizni yozib qo'ydim."
    assert after("Эртага 10:00 га ёзиб қўйдим.") == "Эртага 10:00 га ёзиб қўйишим мумкин."
    assert after("Я записала вас на завтра.") == "Могу записать вас на завтра."


def test_only_a_visit_still_to_come_counts_as_booked() -> None:
    line = "- This patient's visit in the appointment book: Monday 2026-11-23 10:00"
    assert has_visit(f"## X\n{line} (the receipt is not checked yet): tomorrow.")
    assert not has_visit(f"{line} (CANCELLED): tomorrow.")
    assert not has_visit(f"{line} (payment confirmed): ALREADY PASSED.")
    assert not has_visit("")
