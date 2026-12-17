"""What the doctor's side marked as wrong on 2026-12-15/16, and what the read of
every chat of those two days found."""

import re

import pytest

from app.rag.llm import ChatMessage
from app.services import agent, handoff, promo_images
from app.services.agent.address import address_note, from_dashboard, typed_address
from app.services.agent.model import load_profile
from app.services.agent.promises import NOBODY_CALLED
from app.services.agent.wishes import agreed_time, cannot_pay, day_asked
from app.services.agent.wording import tidy_cyrillic, without_card_text
from app.services.language import conversation_script
from app.workers.tasks import ATTACHMENT_GREETINGS
from tests.agent_support import IMAGES, NOW, SLOTS, Scripted, answer_to

CLOSING = "Savollaringiz bo'lsa, yozib qoldirishingiz mumkin."
ADDRESS = (
    "Manzil: Toshkent shahri, Shayxontohur tumani, City Med | Ferti Centr."
    " Beruniy metrosiga yaqin."
)
NOTE = (
    "Operatsiya kerakligi va usulini doktor ko'rikda aniqlaydi — avval doktor bilan konsultatsiya."
)


def render(answer: agent.Answer) -> str:
    return agent.render(answer, images=IMAGES, clinic_phone_numbers=None)


# --- after an operation's price -----------------------------------------------------


async def test_a_price_is_the_price_its_picture_and_one_closing_line() -> None:
    model = Scripted(
        {
            "messages": [
                f"Vodyanka (gidrotsele) operatsiyasi narxi 5 000 000 so'm. {NOTE}",
                "Konsultatsiyaga yozib qo'yaymi?",
            ],
            "cards": ["op:gidrotsele"],
        }
    )
    answer = await answer_to(model, "vodyanka narxi qancha")
    assert answer is not None
    assert answer.messages == ["Vodyanka (gidrotsele) operatsiyasi narxi 5 000 000 so'm."]
    assert promo_images.in_order(render(answer)) == [
        ("text", "Vodyanka (gidrotsele) operatsiyasi narxi 5 000 000 so'm."),
        ("image", "https://x/gt.jpg"),
        ("text", CLOSING),
    ]


async def test_what_the_price_includes_and_the_patients_own_question_stay() -> None:
    model = Scripted(
        {
            "messages": [
                "Falloprotez narxi 30 000 000 so'm. Bu narxga tahlillar va narkoz kiradi.",
                "Necha sm bo'lishini doktor ko'rikda aytadi. Yoshingiz nechada?",
            ],
            "cards": ["op:falloprotez"],
        }
    )
    answer = await answer_to(model, "protez narxi, necha sm bo'ladi?")
    assert answer is not None
    assert answer.messages == [
        "Falloprotez narxi 30 000 000 so'm. Bu narxga tahlillar va narkoz kiradi.",
        "Necha sm bo'lishini doktor ko'rikda aytadi.",
    ]


async def test_the_closing_line_is_not_said_twice_running() -> None:
    history = [
        {"role": "user", "content": "vodyanka narxi"},
        {"role": "assistant", "content": f"5 000 000 so'm.\n\n📎 Gidrotsele\n\n{CLOSING}"},
    ]
    model = Scripted({"messages": ["Denervatsiya narxi 9 000 000 so'm."], "cards": []})
    answer = await answer_to(model, "denervatsiya narxi-chi", history)
    assert answer is not None and answer.closing is None


async def test_a_consultations_price_keeps_its_question() -> None:
    model = Scripted(
        {"messages": ["Konsultatsiya narxi 330 000 so'm.", "Yoshingiz nechada?"], "cards": ["day"]}
    )
    answer = await answer_to(model, "konsultatsiya narxi qancha")
    assert answer is not None and answer.closing is None
    assert answer.messages[-1] == "Yoshingiz nechada?"


async def test_the_closing_line_is_in_the_patients_alphabet() -> None:
    model = Scripted({"messages": ["Фаллопротез нархи 30 000 000 сўм. Қайси бири керак?"]})
    answer = await answer_to(model, "протез нархи", script="uz-cyrl")
    assert answer is not None
    assert answer.closing == "Саволларингиз бўлса, ёзиб қолдиришингиз мумкин."


def test_the_transcript_keeps_the_picture_where_it_was_sent() -> None:
    kept = promo_images.for_transcript(
        "Narxi 1. [[IMAGE:https://x/a.jpg|A: narx]] [[IMAGE:https://x/b.jpg|B]] Savol?"
    )
    assert kept == "Narxi 1.\n\n📎 A: narx\n\n📎 B\n\nSavol?"


# --- the operation already named ---------------------------------------------------


async def test_an_operation_named_is_not_asked_about_again() -> None:
    listing = {
        "messages": [
            "Қайси операция: варикоцеле, скротопластика, лигаментотомия, фаллопротез, денервация?"
        ]
    }
    model = Scripted(listing, {"messages": ["Варикоцеле операцияси нархи 4 500 000 сўм."]})
    answer = await answer_to(
        model, "Varikasele operatsiyasi narxi ?\nАператса\nКанча нархи", script="uz-cyrl"
    )
    assert answer is not None and answer.messages == ["Варикоцеле операцияси нархи 4 500 000 сўм."]
    assert "already named one" in model.systems[1]


async def test_no_operation_named_is_still_asked_which() -> None:
    model = Scripted(
        {"messages": ["Qaysi biri: varikosele, skrotoplastika, ligamentotomiya, falloprotez?"]}
    )
    answer = await answer_to(model, "operatsiya narxi qancha")
    assert answer is not None and len(model.systems) == 1


# --- the address -------------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "Manzil: CityMed klinikasi, Toshkent, Farobiy ko'chasi 415-uy, Novza metro yonida."
        " Qanaqa shikoyat bo'yicha murojaat qilmoqchisiz?",
        f"{ADDRESS} Qanaqa shikoyat bo'yicha murojaat qilmoqchisiz?",
    ],
)
async def test_the_right_address_alone_and_the_question_after_it(said: str) -> None:
    answer = await answer_to(Scripted({"messages": [said]}), "manzil qayerda?")
    assert answer is not None
    assert answer.messages == [ADDRESS, "Qanaqa shikoyat bo'yicha murojaat qilmoqchisiz?"]


async def test_the_address_in_cyrillic() -> None:
    model = Scripted({"messages": ["CityMed клиникаси, Фаробий кўчаси 415-уй, Новза метро ёнида."]})
    answer = await answer_to(model, "манзил каерда", script="uz-cyrl")
    assert answer is not None and answer.messages == [
        "Манзил: Тошкент шаҳри, Шайхонтоҳур тумани, City Med | Ferti Centr."
        " Беруний метросига яқин."
    ]


# --- calls promised ----------------------------------------------------------------


async def test_a_call_is_never_promised_now_and_a_missed_one_goes_to_a_person() -> None:
    model = Scripted({"messages": ["Uzr. Administratorimiz hozir qo'ng'iroq qiladi."]})
    answer = await answer_to(model, "Nima bold tel qlishmadi")
    assert answer is not None and answer.messages == ["Uzr. Administratorimiz qo'ng'iroq qiladi."]
    assert answer.handoff


@pytest.mark.parametrize(
    ("text", "missed"),
    [
        ("Kutvoma hich kim qmadi lekn", True),
        ("nmaga aloqa cqmadi hali hec km", True),
        ("хеч ким тел килмади", True),
        ("никто не звонил", True),
        ("jinsiy aloqa bo'lmadi", False),
        ("doktorga tel qilmadim", False),
    ],
)
def test_a_call_that_never_came(text: str, missed: bool) -> None:
    assert bool(NOBODY_CALLED.search(text)) is missed


# --- small slips seen live ---------------------------------------------------------


def test_a_card_id_before_its_price_is_the_operations_name() -> None:
    assert without_card_text("op:varikosele — 4 500 000 so'm.") == "Varikosele — 4 500 000 so'm."
    assert without_card_text("Narxi rasmda. op:varikosele") == "Narxi rasmda."


async def test_the_same_question_twice_in_one_reply_is_sent_once() -> None:
    again = "Bu holat qachondan beri bor?"
    answer = await answer_to(Scripted({"messages": [again, again]}), "varikosele bor")
    assert answer is not None and answer.messages == [again]


def test_a_second_bubbles_echo_is_ours() -> None:
    """Five written replies were dropped in two days as "the clinic took
    over": the echo was the assistant's own second bubble."""
    kept = "Varikotsele — tomirlar kengayishi.\n\nBu holat qachondan beri bor?"
    assert not handoff.same_message("Bu holat qachondan beri bor?", kept)
    assert handoff.one_of_ours("Bu holat qachondan beri bor?", kept)


def test_the_greeting_under_a_shared_reel() -> None:
    assert ATTACHMENT_GREETINGS["uz-latn"].endswith(CLOSING)


# --- what Asad wrote on 2026-12-17 --------------------------------------------------

KNOWS_NOTHING = {"name": None, "place": None, "visit": None}


async def test_asked_to_come_tomorrow_a_free_time_is_offered_at_any_step() -> None:
    offer = "Dushanba kuni 09:00 da bo'sh joy bor ekan, shu vaqtga kela olasizmi?"
    model = Scripted({"messages": [offer], "known": KNOWS_NOTHING})
    answer = await answer_to(model, "Bugun kelib tekshirilsam bo'ladimi?")
    assert answer is not None and answer.messages == [offer]
    assert "That day has no free time" in model.systems[0]  # the book's first is Monday


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("Bugun kelib tekshirilsam bo'ladimi?", 0),
        ("эртага борсам буладими", 1),
        ("можно сегодня приехать?", 0),
        ("Bugun dori ichsam bo'ladimi?", None),
        ("qachon kelsam bo'ladi", None),
    ],
)
def test_the_day_a_patient_asks_to_come_on(text: str, days: int | None) -> None:
    day = day_asked(text, NOW)
    assert (None if day is None else (day.date() - NOW.date()).days) == days


CARD = "To'lov uchun karta: 9860 1501 1048 3446 (Sultonbek Norkuziev)."


async def test_a_patient_with_no_card_is_invited_to_the_clinic() -> None:
    history = [
        {"role": "user", "content": "ertaga 10:00"},
        {"role": "assistant", "content": CARD},
        {"role": "user", "content": "Kartam yode aka"},
        {"role": "assistant", "content": "Tushunarli."},
    ]
    model = Scripted(
        {
            "messages": [CARD, "To'lab, chek rasmini yuborsangiz, 10:00 ga yozib qo'yaman."],
            "known": KNOWS_NOTHING,
        }
    )
    answer = await answer_to(model, "Uzbga tashomima turkiyada", history)
    assert answer is not None and answer.messages == [
        "Unda klinikaga, offline konsultatsiyaga keling. Qaysi kuni kela olasiz?"
    ]
    assert "CANNOT PAY BY CARD" in model.systems[0]


@pytest.mark.parametrize(
    ("said", "cannot"),
    [
        (["Kartam yo'q"], True),
        (["Картам йук"], True),
        (["pul tashlay olmayman"], True),
        (["у меня нет карты"], True),
        (["Kartam yo'q", "mayli, karta raqamini bering"], False),
        (["karta raqamingiz qanaqa"], False),
        (["to'lov qancha"], False),
        (["pulim yetadi"], False),
        (["kela olmayman"], False),
    ],
)
def test_who_cannot_pay(said: list[str], cannot: bool) -> None:
    assert cannot_pay(said) is cannot


def test_the_dashboards_address_comes_first_but_never_the_wrong_one() -> None:
    assert typed_address("sultonbek", "Farobiy ko'chasi 415, Novza metro") == ""
    assert typed_address("sultonbek", ADDRESS) == ""  # the rules' own, in three languages
    assert typed_address("sultonbek", "Manzil: Chilonzor 5, 12-uy") == "Chilonzor 5, 12-uy."
    assert address_note("sultonbek", "") == ""


@pytest.mark.parametrize("said", [ADDRESS, "Manzil: Chilonzor 5, 12-uy.", "Novza metro yonida."])
async def test_a_new_address_typed_in_the_dashboard_is_the_one_told(said: str) -> None:
    answer = await agent.decide(
        Scripted({"messages": [f"{said} Qanaqa shikoyat bo'yicha murojaat qilmoqchisiz?"]}),
        profile="sultonbek",
        user_message="manzil qayerda",
        history=[{"role": "assistant", "content": "Men administratorman."}],
        now_local=NOW,
        slots=SLOTS,
        images=IMAGES,
        script="uz-latn",
        address="Chilonzor 5, 12-uy",
    )
    assert answer is not None and answer.messages == [
        "Manzil: Chilonzor 5, 12-uy.",
        "Qanaqa shikoyat bo'yicha murojaat qilmoqchisiz?",
    ]


def test_the_address_and_landmark_boxes_of_the_dashboard() -> None:
    live = "Toshkent shaxar  Shayhontohur tumani     City med|Ferti Centr"
    # As typed live on 2026-12-17: the rules' own place, told in three languages.
    assert typed_address("sultonbek", from_dashboard(live, "Beruniy Metro yaqinida ")) == ""
    moved = from_dashboard("Chilonzor 5, 12-uy", "Mirzo Ulug'bek metrosi")
    assert moved == "Chilonzor 5, 12-uy. Mo'ljal: Mirzo Ulug'bek metrosi"
    assert typed_address("sultonbek", moved) == moved + "."
    assert typed_address("sultonbek", from_dashboard(live, "Chorsu bozori")).endswith("bozori.")
    assert from_dashboard("Chilonzor 5", "Novza metro") == "Chilonzor 5"


async def test_an_address_with_a_landmark_is_told_whole() -> None:
    place = "Chilonzor 5, 12-uy. Mo'ljal: Chorsu bozori"
    for said in (f"Manzil: {place}.", "Novza metro yonida."):
        answer = await agent.decide(
            Scripted({"messages": [said]}),
            profile="sultonbek",
            user_message="manzil qayerda",
            history=[{"role": "assistant", "content": "Men administratorman."}],
            now_local=NOW,
            slots=SLOTS,
            images=IMAGES,
            script="uz-latn",
            address=place,
        )
        assert answer is not None and answer.messages == [f"Manzil: {place}."]


OFFERED = [
    {"role": "user", "content": "Bugun kelib tekshirilsam bo'ladimi?"},
    {
        "role": "assistant",
        "content": "Bugun 15:00 da bo'sh joy bor ekan, shu vaqtga kela olasizmi?",
    },
]


async def test_a_yes_to_the_time_offered_gets_the_price_and_the_card() -> None:
    booking = [
        "Yaxshi, bugun 15:00 ga klinikaga qabulga yozib qo'yishim mumkin.",
        "Kunduzgi konsultatsiya narxi 330 000 so'm.",
        f"{CARD} To'lab, chek rasmini, ismingiz va telefon raqamingizni yuboring.",
    ]
    model = Scripted({"messages": booking, "cards": ["day"], "known": KNOWS_NOTHING})
    answer = await answer_to(model, "ha boraman", OFFERED)
    assert answer is not None and answer.messages == booking
    assert len(model.systems) == 1 and "AGREED TO 15:00" in model.systems[0]


@pytest.mark.parametrize(
    ("text", "time"),
    [
        ("ha boraman", "15:00"),
        ("хоп", "15:00"),
        ("ha lekin kechroq", None),
        ("yo'q", None),
        ("ha, narxi qancha?", None),
        ("qayerda joylashgan", None),
    ],
)
def test_what_is_a_yes_to_the_time(text: str, time: str | None) -> None:
    assert agreed_time(OFFERED, text) == time
    two = [{"role": "assistant", "content": "Bugun 15:00 yoki 15:30 da. Qaysi biri qulay?"}]
    assert agreed_time(two, text) is None


async def test_a_visit_with_nothing_paid_is_not_booked() -> None:
    model = Scripted(
        {
            "messages": [
                "Rahmat, Jasur. Bugun 15:00 ga kelishingiz mumkin.",
                "Administratorimiz sizni shu vaqtga qayd etdi.",
            ],
            "lead": {"phone": "901234567", "note": "kartasi yo'q", "at": "2026-11-23T09:00"},
        }
    )
    history = [*OFFERED, {"role": "user", "content": "ha"}, {"role": "assistant", "content": CARD}]
    history += [
        {"role": "user", "content": "kartam yo'q lekin"},
        {"role": "assistant", "content": "Telefon raqamingizni yozing."},
    ]
    answer = await answer_to(model, "901234567, Jasur", history)
    assert answer is not None
    assert answer.messages[-1] == "Administratorimiz bog'lanib, vaqtni tasdiqlaydi."
    assert "qayd" not in " ".join(answer.messages)
    reply = render(answer)
    assert "[[BOOK" not in reply and "[[CALLBACK:901234567" in reply


@pytest.mark.parametrize(
    ("said", "sent"),
    [
        (
            "Umumiy holatda zarari bo'lmaydi. Yoshingiz nechada?",
            "Xavfi va zarari haqida doktor ko'rikda, sizni ko'rib aytadi. Yoshingiz nechada?",
        ),
        (
            "Zarari bor-yo'qligini doktor ko'rikda aytadi.",
            "Zarari bor-yo'qligini doktor ko'rikda aytadi.",
        ),
    ],
)
async def test_an_operation_is_never_called_harmless(said: str, sent: str) -> None:
    answer = await answer_to(Scripted({"messages": [said]}), "implant zarari yo'qmi")
    assert answer is not None and answer.messages == [sent]


def test_an_uzbek_patient_asking_for_the_address_is_not_taken_for_russian() -> None:
    history = [ChatMessage(role="user", content="Менга урологик касаллик бор")]
    assert conversation_script(history, "Адрес каерга бормокчиман") == "uz-cyrl"
    assert conversation_script(history, "Адрес") == "uz-cyrl"
    assert conversation_script(None, "Какой адрес?") == "ru"


async def test_the_receipt_sent_does_not_get_the_card_number_again() -> None:
    model = Scripted({"messages": ["Rahmat. Chek rasmini oldim.", "Telefon raqamingizni yozing."]})
    answer = await answer_to(model, "📷 Rasm yubordi\nChek")
    assert answer is not None and "9860" not in " ".join(answer.messages)


def test_the_names_of_operations_in_cyrillic() -> None:
    assert tidy_cyrillic("гидротселе ва варикотселе") == "гидроцеле ва варикоцеле"


async def test_a_message_keeps_its_paragraphs_around_the_harm_line() -> None:
    model = Scripted({"messages": ["Tushunarli.\n\nZarari yo'q.\n\nUyga ertasi kuni chiqasiz."]})
    answer = await answer_to(model, "zarari bormi")
    assert answer is not None and answer.messages[0].endswith("\n\nUyga ertasi kuni chiqasiz.")
    assert "Zarari yo'q" not in answer.messages[0]


# --- the old guards and the new ones in one reply -------------------------------------

PAYING = [{"role": "user", "content": "9:00"}, {"role": "assistant", "content": CARD}]


async def test_a_complaint_outranks_having_no_card() -> None:
    model = Scripted({"messages": ["Noqulaylik uchun uzr.", CARD]})
    answer = await answer_to(model, "firibgarsizlar, kartam yo'q", PAYING)
    assert answer is not None and answer.messages == ["Noqulaylik uchun uzr."]
    assert answer.handoff and "CANNOT PAY" not in model.systems[0]


async def test_not_booked_is_not_said_booked_beside_the_card() -> None:
    said = ["Siz dushanba 09:00 ga yozildingiz.", CARD]
    answer = await answer_to(Scripted({"messages": said}), "ha", OFFERED)
    assert answer is not None
    assert answer.messages == ["Siz dushanba 09:00 ga yozilishingiz mumkin.", CARD]


async def test_the_price_and_the_address_asked_together() -> None:
    said = [
        "Gidrotsele narxi 5 000 000 so'm. Avval konsultatsiya.",
        "CityMed, Novza metro yonida. Yoshingiz nechada?",
    ]
    model = Scripted({"messages": said, "cards": ["op:gidrotsele"]})
    answer = await answer_to(model, "vodyanka narxi va manzil")
    assert answer is not None
    assert answer.messages == ["Gidrotsele narxi 5 000 000 so'm.", ADDRESS]
    assert answer.closing == CLOSING


async def test_an_emergency_outranks_a_price() -> None:
    model = Scripted({"messages": ["Narxi 5 000 000 so'm."], "cards": ["op:gidrotsele"]})
    answer = await answer_to(
        model, "moyagim qattiq shishib ketdi, chidab bo'lmayapti, operatsiya narxi qancha"
    )
    assert answer is not None and answer.handoff
    assert answer.closing is None and not answer.cards


async def test_nobody_called_gets_no_card_and_a_person() -> None:
    said = ["Uzr. Administratorimiz hozir qo'ng'iroq qiladi.", CARD]
    answer = await answer_to(Scripted({"messages": said}), "hech kim tel qilmadi", PAYING)
    assert answer is not None and answer.handoff
    assert answer.messages == ["Uzr. Administratorimiz qo'ng'iroq qiladi."]


# --- the old data must not come back -------------------------------------------------

OLD_ADDRESS = (
    "Manzil: CityMed klinikasi, Toshkent shahri, Farobiy ko'chasi 415-uy, Novza metro yonida."
)
TOLD_WRONG = [
    {"role": "user", "content": "manzil qayerda"},
    {"role": "assistant", "content": f"{OLD_ADDRESS}\n\nYoshingiz nechada?"},
]


async def test_the_model_never_reads_the_old_address_in_our_own_replies() -> None:
    model = Scripted({"messages": ["Tushunarli.", "Bu holat qachondan beri bor?"]})
    answer = await answer_to(model, "35", TOLD_WRONG)
    read = " ".join(str(t["content"]) for t in model.seen[0])
    assert "Novza" not in read and "Farobiy" not in read
    assert ADDRESS in read and "Yoshingiz nechada?" in read
    # And the patient who was given it is told the right one, before the question.
    assert answer is not None
    assert answer.messages == ["Tushunarli.", ADDRESS, "Bu holat qachondan beri bor?"]


async def test_the_right_address_is_sent_once() -> None:
    told = [
        *TOLD_WRONG,
        {"role": "user", "content": "35"},
        {"role": "assistant", "content": ADDRESS},
    ]
    model = Scripted({"messages": ["Bu holat qachondan beri bor?"]})
    answer = await answer_to(model, "ha", told)
    assert answer is not None and answer.messages == ["Bu holat qachondan beri bor?"]


async def test_asked_again_after_the_old_address_the_right_one_goes_out() -> None:
    model = Scripted({"messages": [ADDRESS]})
    answer = await answer_to(model, "manzil qayerda", TOLD_WRONG)
    assert answer is not None and answer.messages == [ADDRESS]


def test_no_old_text_in_the_rules_the_model_reads() -> None:
    rules = " ".join(load_profile("sultonbek"))
    assert not re.search(r"(?i)novza|farobiy|новза|фаробий", rules)


@pytest.mark.parametrize("wrote", ["firibgarsizlar, kartam yo'q", "to'ladim, hech kim yozmadi"])
async def test_a_complaint_is_not_told_to_pay(wrote: str) -> None:
    said = ["Noqulaylik uchun uzr.", "To'lab, chek rasmini yuboring."]
    answer = await answer_to(Scripted({"messages": said}), wrote, PAYING)
    assert answer is not None
    assert answer.messages == ["Noqulaylik uchun uzr.", "Chek rasmini yuboring."]
