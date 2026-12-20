"""The chats of the evening of 2026-12-17, on the version deployed that day."""

import pytest

from app.services.agent.address import ASKS_ADDRESS
from app.services.agent.contact import given_number, left_contact
from app.services.agent.model import load_profile
from app.services.agent.private_life import told_privately
from app.services.agent.promises import ASKS_HARM
from app.services.agent.wishes import PAYS_ON_ARRIVAL, day_asked
from tests.agent_support import CARD, NOW, Scripted, answer_to

REFUSED = "Doktorning shaxsiy raqamini bera olmayman."
ASKED_NUMBER = [
    {"role": "user", "content": "Telefon raqam berolaszmi?"},
    {"role": "assistant", "content": "Qanaqa shikoyat bo'yicha murojaat qilmoqchisiz?"},
    {"role": "user", "content": "Shikoyat yoq\nMaslahat kere"},
    {"role": "assistant", "content": "Tushunarli."},
]


# --- the patient's own number --------------------------------------------------------


async def test_a_number_left_to_write_to_is_a_lead_and_never_refused() -> None:
    model = Scripted(
        {"messages": [REFUSED, "Videodagi qaysi masala bo'yicha yozyapsiz?"], "known": {}}
    )
    answer = await answer_to(model, "Unda 998959494 telegramdan yozvoring unda", ASKED_NUMBER)
    assert answer is not None
    assert answer.lead is not None and answer.lead["phone"] == "+998 99 895 94 94"
    assert answer.messages == ["Rahmat, raqamingizni oldim. Administratorimiz shu raqamga yozadi."]
    assert "THEIR OWN NUMBER, +998 99 895 94 94" in model.systems[0]


async def test_the_models_own_good_answer_is_kept() -> None:
    said = ["Rahmat. Administratorimiz sizga Telegramdan yozadi."]
    model = Scripted({"messages": said})
    answer = await answer_to(model, "90 123 45 67 telegramdan yozing", ASKED_NUMBER)
    assert answer is not None and answer.messages == said and answer.lead is not None


async def test_the_first_message_still_gets_the_introduction() -> None:
    model = Scripted({"messages": ["Доктор рақамини бера олмайман."]})
    answer = await answer_to(model, "Шу рақамга тел қилинг 901234567", script="uz-cyrl", first=True)
    assert answer is not None and answer.lead is not None
    assert "администраториман" in answer.messages[0]
    assert "қўнғироқ қилади" in answer.messages[1]


@pytest.mark.parametrize(
    ("wrote", "call"),
    [
        ("Unda 998959494 telegramdan yozvoring unda", False),
        ("+998901234567 vatsap", False),
        ("901234567 tel qilinglar", True),
        ("90 123 45 67 ga qo'ng'iroq qilsin", True),
        ("901234567 ёзиб юборинг", False),
        ("позвоните мне 90 123 45 67", True),
        ("+905518534938 watsapdan yozing", False),
    ],
)
def test_asks_to_be_reached(wrote: str, call: bool) -> None:
    found = left_contact([], wrote)
    assert found is not None and found.number and found.call is call


@pytest.mark.parametrize(
    "wrote",
    [
        "Telefon raqam berolaszmi?",
        "Telefon qilsam bo'ladimi",
        "947286701",
        "901234567 qabulga yozvoring",
        "ertaga 10:00 ga yozing 901234567",
        "990 000 so'm to'ladim, yozing",
        "chek yubordim 901234567 yozing",
        "telegram kanalingiz bormi?",
        "pulimni qaytaring 901234567 tel qiling",
        "hech kim tel qilmadi 901234567",
    ],
)
def test_does_not_ask_to_be_reached(wrote: str) -> None:
    assert left_contact([], wrote) is None


def test_a_booking_under_way_keeps_its_own_steps() -> None:
    paying = [{"role": "assistant", "content": f"To'lov uchun karta: {CARD}."}]
    assert left_contact(paying, "901234567 yozing") is None


async def test_a_number_cut_short_is_no_lead() -> None:
    model = Scripted({"messages": ["Raqamingizni tekshirib, to'liq yozing."]})
    answer = await answer_to(model, "90 123 45 telegramdan yozing", ASKED_NUMBER)
    assert answer is not None and answer.lead is None
    assert answer.messages[0].startswith("Raqam to'liq emasga")
    assert "NOT WHOLE" in model.systems[0]


async def test_the_doctors_number_asked_is_answered_with_the_way_on() -> None:
    model = Scripted({"messages": [f"{REFUSED} Yoshingiz nechada?"]})
    answer = await answer_to(model, "doktor raqamini bering")
    assert answer is not None and answer.lead is None
    # And the operator's number (the doctor's side, 2026-12-20).
    assert answer.messages == [
        "Operatorimiz bilan gaplashishingiz mumkin: +998 77 690 60 06.",
        "Doktor bilan konsultatsiyaga shu yerning o'zida yozib qo'yaman. Yoshingiz nechada?",
    ]


def test_a_number_given_early_is_known_later() -> None:
    told = [{"role": "user", "content": "Bahrom ismim\n947286701"}]
    assert given_number(told, "ha boraolaman") == "+998 94 728 67 01"
    assert given_number([], "narxi 4 500 000 so'mmi") is None


# --- both sides ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("wrote", "script", "line"),
    [
        (
            "ikki tomonlama operatsiyaa nechchi pul boʻladi",
            "uz-latn",
            "Ikki tomonlama varikosele operatsiyasi 7 000 000 so'm.",
        ),
        (
            "2 томонлама варикоцеле нархи канча",
            "uz-cyrl",
            "Икки томонлама варикоцеле операцияси 7 000 000 сўм.",
        ),
    ],
)
async def test_both_sides_of_a_varicocele_has_the_doctors_price(
    wrote: str, script: str, line: str
) -> None:
    """The doctor, 2026-12-18: varicocele on both sides is 7 000 000 so'm."""
    price = {"uz-latn": "Varikosele operatsiyasi 4 500 000 so'm."}.get(
        script, "Варикоцеле операцияси 4 500 000 сўм."
    )
    answer = await answer_to(Scripted({"messages": [price]}), wrote, script=script)
    assert answer is not None and answer.messages == [f"{price} {line}"]


async def test_the_one_price_is_not_called_the_price_of_both() -> None:
    said = ["Ikki tomonlama varikosele operatsiyasi 4 500 000 so'm."]
    answer = await answer_to(Scripted({"messages": said}), "ikki tomonlama varikosele narxi")
    assert answer is not None
    assert answer.messages == [
        "Varikosele operatsiyasi 4 500 000 so'm."
        " Ikki tomonlama varikosele operatsiyasi 7 000 000 so'm."
    ]


async def test_the_price_of_both_sides_said_right_is_left_alone() -> None:
    said = ["Ikki tomonlama varikosele operatsiyasi 7 000 000 so'm."]
    answer = await answer_to(Scripted({"messages": said}), "ikki tomonlama varikosele narxi")
    assert answer is not None and answer.messages == said


async def test_both_sides_known_from_the_last_reply() -> None:
    history = [
        {"role": "user", "content": "Varikasele operatsiyasi narxi ?"},
        {"role": "assistant", "content": "Varikosele operatsiyasi 4 500 000 so'm."},
    ]
    model = Scripted({"messages": ["Yoshingiz nechada?"]})
    answer = await answer_to(model, "ikki tomonlamasi qancha", history)
    assert answer is not None
    assert answer.messages == [
        "Ikki tomonlama varikosele operatsiyasi 7 000 000 so'm.",
        "Yoshingiz nechada?",
    ]


async def test_other_operations_on_both_sides_have_no_price() -> None:
    said = ["Gidrotsele operatsiyasi 5 000 000 so'm."]
    answer = await answer_to(Scripted({"messages": said}), "ikki tomonlama gidrotsele narxi")
    assert answer is not None
    assert answer.messages == [
        f"{said[0]} Ikki tomonlama bo'lsa, narxini doktor ko'rikda aniq aytadi."
    ]


async def test_the_varicocele_price_of_both_is_not_another_operations() -> None:
    said = ["Ikki tomonlama gidrotsele operatsiyasi 7 000 000 so'm.", "Yoshingiz nechada?"]
    answer = await answer_to(Scripted({"messages": said}), "ikki tomonlama gidrotsele narxi")
    assert answer is not None
    assert not any("7 000 000" in m for m in answer.messages)
    assert "Ikki tomonlama bo'lsa, narxini doktor ko'rikda aniq aytadi." in " ".join(
        answer.messages
    )


def test_the_price_of_both_is_the_services_own() -> None:
    _, services = load_profile("sultonbek")
    assert "Both sides (ikki tomonlama): 7 000 000 so'm" in services


async def test_one_side_is_left_alone() -> None:
    said = ["Varikosele operatsiyasi 4 500 000 so'm."]
    answer = await answer_to(Scripted({"messages": said}), "varikosele narxi qancha")
    assert answer is not None and answer.messages == said


# --- private life, and "does it harm?" -------------------------------------------------

TOLD = "Салом доктор.. ман эркак кишиман, эркакларни курсам бошкача буламан. Зарар булмайдими"


async def test_private_life_is_not_an_illness() -> None:
    model = Scripted(
        {
            "messages": [
                "Бундай хоҳишлар баъзан психологик омиллар, одат билан боғлиқ бўлади.",
                "Ёшингиз нечада?",
            ]
        }
    )
    answer = await answer_to(model, TOLD, script="uz-cyrl", first=True)
    assert answer is not None
    assert answer.messages[1:] == [
        "Саволингизга докторнинг ўзи консультацияда жавоб беради.",
        "Консультацияга ёзиб қўяйми?",
    ]


@pytest.mark.parametrize(
    "wrote",
    ["men erkakman, 35 yosh", "erkaklar doktorimi?", "xotinim bilan birga bo'lolmayapman", "Ergey"],
)
def test_ordinary_words_are_not_private_life(wrote: str) -> None:
    assert not told_privately(wrote)


async def test_harm_asked_again_is_answered_in_other_words() -> None:
    line = "Хавфи ва зарари ҳақида доктор кўрикда, сизни кўриб айтади."
    history = [
        {"role": "user", "content": "протез зарарми?"},
        {"role": "assistant", "content": f"{line}\n\nИсмингиз нима?"},
        {"role": "user", "content": "Зафар"},
        {"role": "assistant", "content": "Зафар, қаердансиз?"},
    ]
    model = Scripted({"messages": [line, "Зафар, қаердансиз?"]})
    answer = await answer_to(model, "Узи зарари йукми", history, script="uz-cyrl")
    assert answer is not None
    assert answer.messages[0] == "Буни аниқ докторнинг ўзи консультацияда айтади."
    silent = Scripted({"messages": ["Қаердансиз?"]})
    answer = await answer_to(silent, "Узи зарари йукми", history, script="uz-cyrl")
    assert answer is not None and len(answer.messages) == 2


def test_harm_is_a_question() -> None:
    assert ASKS_HARM.search("Zoyoni yo'qmi") and ASKS_HARM.search("это опасно?")
    assert not ASKS_HARM.search("menga zarar qildi")


# --- no booking before the receipt -----------------------------------------------------

PAY = f"To'lov uchun karta: {CARD} (Sultonbek Norkuziev). To'lab, chek rasmini yuboring."
LEAD = {
    "phone": "947286701",
    "note": "ertaga 10:00, 50% to'landi, chekni tekshiring",
    "when": "23.11 10:00",
    "at": "2026-11-23T10:00",
}
AGREED = [
    {"role": "user", "content": "Bahrom ismim\n947286701"},
    {"role": "assistant", "content": "Dushanba 09:00 yoki 10:00 da bo'sh vaqt bor."},
]
KNOWN = {"name": "Bahrom", "place": "Surxondaryo", "visit": "clinic"}


async def test_a_time_agreed_is_not_booked_and_the_card_is_given() -> None:
    price = (
        "Yaxshi, dushanba 10:00. Kunduzgi konsultatsiya narxi 330 000 so'm."
        " Oldindan 50% — 165 000 so'm to'lanadi."
    )
    model = Scripted({"messages": [price], "lead": LEAD, "known": KNOWN})
    answer = await answer_to(model, "10:00 da boraman", AGREED)
    assert answer is not None and answer.lead is None
    assert CARD in answer.messages[-1]


async def test_the_number_without_the_receipt_is_not_a_booking() -> None:
    said = ["Rahmat, Bahrom. Chek tekshirilgach siz dushanba 10:00 ga yozilasiz."]
    model = Scripted({"messages": said, "lead": LEAD, "known": KNOWN})
    history = [*AGREED, {"role": "assistant", "content": PAY}]
    answer = await answer_to(model, "947286701", history)
    assert answer is not None and answer.lead is not None
    assert "at" not in answer.lead and answer.lead["note"].startswith("CHEK HALI YO'Q")
    assert "to'landi" not in answer.lead["note"]
    assert answer.messages == [
        "Raqamingizni oldim. Vaqtni band qilish uchun chek rasmini ham yuboring."
    ]


@pytest.mark.parametrize("came", ["📷 Rasm yubordi", "to'ladim", "тўладим", "mana chek"])
async def test_paid_and_the_number_is_booked(came: str) -> None:
    said = ["Rahmat, Bahrom. Chek tekshirilgach siz dushanba 10:00 ga yozilasiz."]
    model = Scripted({"messages": said, "lead": dict(LEAD), "known": KNOWN})
    history = [*AGREED, {"role": "assistant", "content": PAY}]
    answer = await answer_to(model, came, history)
    assert answer is not None and answer.lead is not None
    assert answer.lead["at"] == "2026-11-23T10:00" and answer.messages == said


async def test_later_his_private_life_is_still_no_condition() -> None:
    history = [
        {"role": "user", "content": TOLD},
        {"role": "assistant", "content": "Консультацияга ёзиб қўяйми?"},
        {"role": "user", "content": "Зафар"},
        {"role": "assistant", "content": "Зафар, қаердансиз?"},
    ]
    said = ["Тушунарли. Бундай ҳолатлар докторда даволанади.", "Сизга қайси бири қулай?"]
    known = {"name": "Зафар", "place": "Қашқадарё", "visit": None}
    model = Scripted({"messages": said, "known": known})
    answer = await answer_to(model, "Кашкадарё", history, script="uz-cyrl")
    assert answer is not None and answer.messages == ["Тушунарли.", "Сизга қайси бири қулай?"]


# --- found by the model check -----------------------------------------------------------

ADDRESS = (
    "Manzil: Toshkent shahri, Shayxontohur tumani, City Med | Ferti Centr."
    " Beruniy metrosiga yaqin."
)


async def test_the_address_asked_with_a_price_is_not_left_out() -> None:
    said = ["Vodyanka (gidrotsele) operatsiyasi narxi 5 000 000 so'm."]
    wrote = "Manzil qayerda?\nVodyanka narxi ?\nSiz bn qanday bogʻlansam boʻladi ?"
    answer = await answer_to(Scripted({"messages": said}), wrote)
    # "Qanday bog'lansam?" gets the operator's number (the doctor's side, 2026-12-20).
    operator = "Operatorimiz bilan gaplashishingiz mumkin: +998 77 690 60 06."
    assert answer is not None and answer.messages == [operator, *said, ADDRESS]
    twice = await answer_to(Scripted({"messages": [ADDRESS]}), "manzil qayerda")
    assert twice is not None and twice.messages == [ADDRESS]


@pytest.mark.parametrize("wrote", ["Qayerga", "klinika qayerda", "Каерга борамиз", "адрес какой"])
def test_asks_the_address(wrote: str) -> None:
    assert ASKS_ADDRESS.search(wrote)


@pytest.mark.parametrize("wrote", ["qayerda og'risa", "manzilim Buxoro", "dori qayerda sotiladi"])
def test_does_not_ask_the_address(wrote: str) -> None:
    assert not ASKS_ADDRESS.search(wrote)


async def test_a_warning_is_not_taken_for_harmless() -> None:
    said = ["Uy sharoitida xavfsiz kattalashtirish usuli yo'q. Yoshingiz nechada?"]
    answer = await answer_to(Scripted({"messages": said}), "uyda kattalashtirsa bo'ladimi")
    assert answer is not None and answer.messages == said


async def test_an_evening_time_gets_its_day() -> None:
    said = ["Yaxshi, 20:00 ga onlayn konsultatsiyaga yozib qo'yishim mumkin."]
    history = [{"role": "assistant", "content": "Sizga soat nechchiga qulay?"}]
    known = {"name": "Shuhrat", "place": "Namangan", "visit": "online"}
    answer = await answer_to(Scripted({"messages": said, "known": known}), "20:00", history)
    assert answer is not None and "bugun 20:00" in answer.messages[0].lower()


async def test_paying_on_arrival_is_not_agreed_to() -> None:
    said = ["Ertaga 10:00 ga qayd qilaman.", "Qabulda to'lov qilasiz."]
    lead = {"phone": "901234567", "note": "ertaga 10:00", "at": "2026-11-23T10:00"}
    history = [{"role": "user", "content": "10:00"}, {"role": "assistant", "content": PAY}]
    model = Scripted({"messages": said, "lead": lead, "known": KNOWN})
    wrote = "pulni kelganda beraman, meni yozib qoying 901234567"
    answer = await answer_to(model, wrote, history)
    assert answer is not None and answer.lead is not None and "at" not in answer.lead
    assert answer.messages == [
        "Vaqt konsultatsiyaning 50% oldindan to'langanda band qilinadi,"
        " qolgan qismi qabul kuni to'lanadi."
    ]
    assert "PAY ON ARRIVAL" in model.systems[0]


@pytest.mark.parametrize("wrote", ["kelib ko'rinaman", "to'lovni qildim", "келганда айтаман"])
def test_not_paying_on_arrival(wrote: str) -> None:
    assert not PAYS_ON_ARRIVAL.search(wrote)


async def test_the_number_alone_after_the_card_asks_the_receipt() -> None:
    history = [{"role": "user", "content": "10:00"}, {"role": "assistant", "content": PAY}]
    answer = await answer_to(Scripted({"messages": ["Rahmat."]}), "901234567", history)
    assert answer is not None
    assert answer.messages == [
        "Raqamingizni oldim. Vaqtni band qilish uchun chek rasmini ham yuboring."
    ]


@pytest.mark.parametrize(
    ("wrote", "day"),
    [("Можно приехать сегодня на осмотр?", 21), ("могу подойти завтра?", 22)],
)
def test_russian_asks_to_come(wrote: str, day: int) -> None:
    found = day_asked(wrote, NOW)
    assert found is not None and found.day == day
