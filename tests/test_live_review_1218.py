"""The chats of the night of 2026-12-17/18, on the version deployed at 22:07."""

import pytest

from app.services.agent import size_or_implant
from app.services.agent.address import ASKS_ADDRESS
from app.services.agent.model import Answer, load_profile
from app.services.agent.promises import ASKS_HARM
from app.services.agent.said_again import not_said_again
from app.services.agent.steps import answered_steps, next_step, step_problems, step_question
from tests.agent_support import Scripted, answer_to

ADDRESS = (
    "Manzil: Toshkent shahri, Shayxontohur tumani, City Med | Ferti Centr."
    " Beruniy metrosiga yaqin."
)

# --- the address asked in other words ----------------------------------------------------


async def test_where_the_operation_is_done_gets_the_address() -> None:
    said = ["Falloprotez narxi: bir komponentli 30 000 000 so'm."]
    wrote = "Menga implant xaqida malumot\nKk\nNarxi\nQayerda qoyasiz ma zil"
    answer = await answer_to(Scripted({"messages": said}), wrote)
    assert answer is not None and answer.messages == [*said, ADDRESS]


@pytest.mark.parametrize(
    "wrote",
    ["Qayerda qoyasiz ma zil", "Qancha qayerda qiladi?", "Қаерда қиласизлар", "mazil qayer"],
)
def test_asks_the_place(wrote: str) -> None:
    assert ASKS_ADDRESS.search(wrote)


@pytest.mark.parametrize(
    "wrote",
    ["qayerda og'riyapti", "Qayerda yashaysiz", "Qayerda bo'lsangiz ham", "dori qayerda sotiladi"],
)
def test_other_wheres_are_not_the_address(wrote: str) -> None:
    assert not ASKS_ADDRESS.search(wrote)


# --- the two prostheses told apart ------------------------------------------------------


def test_the_difference_of_the_prostheses_is_the_clinics_own_words() -> None:
    _, services = load_profile("sultonbek")
    assert "1 komponentli protezni qo'l bilan egib" in services
    assert "3 компонентли протез" in services and "пульт (насос)" in services


# --- a line not said again to a bare answer ---------------------------------------------

ERECTION_CYRL = "Эрекция билан муаммо йўқми ёки фақат ўлчам бўйича мурожаат қиляпсизми?"
SIZE = (
    "Неча смга катта қилиниши доктор кўрикда айтади. 15 см бўйича аниқ хулосани кўрикда"
    " айтади.\n\nЁшингиз нечада?"
)


async def test_the_age_does_not_bring_the_same_line_again() -> None:
    """Live, 2026-12-18 00:31: "36" got the size line a third time."""
    history = [
        {"role": "user", "content": "Менда турган холат 15 см. Кичкина ми?"},
        {"role": "assistant", "content": SIZE},
    ]
    line = "15 см бўйича аниқ хулосани доктор кўрикда айтади."
    since = [line, "Бу ҳолат қачондан бери бор?"]
    said = [line, ERECTION_CYRL]
    model = Scripted({"messages": since}, {"messages": said})
    answer = await answer_to(model, "36", history, script="uz-cyrl")
    assert answer is not None and answer.messages == [ERECTION_CYRL]


def _cut(said: list[str], last: str, wrote: str) -> list[str]:
    answer = Answer(messages=list(said))
    not_said_again(answer, [last], wrote)
    return answer.messages


LAST = "Aniq sababini doktor konsultatsiyada aytadi.\n\nYoshingiz nechada?"
AGAIN = "Aniq sababini doktor konsultatsiyada aytadi."


def test_the_same_line_in_other_word_forms_is_not_said_again() -> None:
    """Paid run, 2026-12-18: "45" got the operation-day line once more."""
    last = "Operatsiya kunini doktor ko'rikdan keyin belgilaydi.\n\nYoshingiz nechada?"
    said = [
        "Operatsiya kuni doktor ko'rikdan keyin belgilanadi.",
        "Oldin erektsiya bo'yicha davolanganmisiz yoki dori ichganmisiz?",
    ]
    assert _cut(said, last, "45") == said[1:]


def test_a_bare_answer_does_not_get_the_line_again() -> None:
    assert _cut([AGAIN, "Bu holat qachondan beri bor?"], LAST, "30 yoshdaman") == [
        "Bu holat qachondan beri bor?"
    ]


@pytest.mark.parametrize(
    "wrote", ["Sababi nima?", "Bu xavflimi", "сабаби нима", "нечйошгача", "почему так"]
)
def test_a_question_may_get_the_same_line(wrote: str) -> None:
    said = [AGAIN, "Bu holat qachondan beri bor?"]
    assert _cut(said, LAST, wrote) == said


def test_the_promise_to_a_number_left_is_said_again() -> None:
    last = "Xohlasangiz, administratorimiz sizga qo'ng'iroq qiladi — raqamingizni yozing."
    said = ["Rahmat. Administratorimiz sizga qo'ng'iroq qiladi. Qaysi vaqtda qulay?"]
    assert _cut(said, last, "946411719") == said
    assert _cut(said, last, "xo'p") == said


@pytest.mark.parametrize(
    "line",
    [
        "Kunduzgi konsultatsiya narxi 330 000 so'm, oldindan 165 000 so'm.",
        "Bizda kunduzgi (09:00–16:00) va kechki (19:00–22:00) onlayn konsultatsiya bor.",
        "To'lov qilgach, chek rasmini shu yerga yuboring.",
    ],
)
def test_prices_hours_and_the_receipt_are_kept(line: str) -> None:
    said = [line, "Qaysi biri qulay?"]
    assert _cut(said, f"{line}\n\nYoshingiz nechada?", "ha") == said


def test_a_line_the_next_one_leans_on_stays() -> None:
    last = "4 oy bo'lgan bo'lsa, odatda sportga qaytish mumkin.\n\nHozir og'riq bormi?"
    said = [
        "4 oy bo'lgan bo'lsa, odatda sportga qaytish mumkin. Lekin og'riq bo'lsa, doktor"
        " ko'rigi kerak.",
        "Hozir og'riq bormi?",
    ]
    assert _cut(said, last, "Doktorim bilan bog'lanolmayapman") == said


def test_nothing_is_cut_when_no_next_step_is_left() -> None:
    said = ["Tushunarli. Aniq sababini doktor konsultatsiyada aytadi."]
    assert _cut(said, LAST, "ok") == said


# --- "zarari yo'qmi?" answered about the harm -------------------------------------------


@pytest.mark.parametrize("wrote", ["и зарари йукм", "zarari yoqm", "yaqin da zarari yomi"])
def test_short_harm_questions_are_questions(wrote: str) -> None:
    assert ASKS_HARM.search(wrote)


async def test_everything_explained_is_not_the_answer_to_harm() -> None:
    said = [
        "Tushunarli. Bunday holatlar doktorda davolanadi, qabulda doktor hammasini tushuntiradi."
    ]
    wrote = "Otamga qoydirmoqchiman. 60 ga borib yurak tomir qoydirdik yaqin da zarari yomi"
    answer = await answer_to(Scripted({"messages": said}), wrote)
    assert answer is not None
    assert answer.messages[0] == "Xavfi va zarari haqida doktor ko'rikda, sizni ko'rib aytadi."


async def test_the_doctor_telling_about_it_is_the_answer() -> None:
    said = ["Buni aniq doktorning o'zi konsultatsiyada aytadi.", "Yoshi nechada?"]
    answer = await answer_to(Scripted({"messages": said}), "zarari yo'qmi")
    assert answer is not None and answer.messages == said


# --- no "qachondan beri" to the size or an implant (the owner, 2026-12-18) -------------

AGE_Q = {"role": "assistant", "content": "Tushunarli. Yoshingiz nechada?"}


def _after_age(first: str) -> list:
    return [{"role": "user", "content": first}, AGE_Q]


@pytest.mark.parametrize(
    ("first", "found"),
    [
        ("Менда турган холат 15 см. Кичкина ми?", "size"),
        ("Olatni kattalashtirsa bo'ladimi?", "size"),
        ("Протез куйганда размер узгарадими?", "size"),
        ("1 komponentli protez narxi?", "implant"),
        ("пенил имплант нархлари бн кизикябман, эректилный дисфункция", "implant"),
    ],
)
def test_size_and_implant_questions_are_told_apart(first: str, found: str) -> None:
    assert size_or_implant.topic(_after_age(first), "36") == found


@pytest.mark.parametrize(
    "first",
    [
        "Implant narxi qancha? Tez tugayapti ham",  # another complaint: its own "how long"
        "O'g'limning olati kichkina, nima qilsa bo'ladi?",  # a child
        "Moyagim og'riyapti",
    ],
)
def test_other_conversations_keep_the_doctors_order(first: str) -> None:
    assert size_or_implant.topic(_after_age(first), "40") is None
    assert next_step(Answer(messages=["Tushunarli."]), _after_age(first), "40") == "since"


def test_a_minor_asking_about_the_size_is_not_this_topic() -> None:
    assert size_or_implant.topic(_after_age("15 yoshman, olatim kichkina"), "15") is None


@pytest.mark.parametrize(
    ("first", "script", "question"),
    [
        ("Olatni kattalashtirsa bo'ladimi?", "uz-latn", "Erektsiya bilan muammo yo'qmi"),
        ("Менда 15 см. Кичкина ми?", "uz-cyrl", ERECTION_CYRL),
        ("Хочу увеличить размер", "ru", "Есть ли проблемы с эрекцией"),
        ("1 komponentli protez narxi?", "uz-latn", "Oldin erektsiya bo'yicha davolanganmisiz"),
        ("Имплант нархи канча?", "uz-cyrl", "Олдин эрекция бўйича даволанганмисиз"),
        ("Сколько стоит протез?", "ru", "Вы раньше лечили эрекцию"),
    ],
)
def test_after_the_age_comes_the_question_that_fits(first: str, script: str, question: str) -> None:
    history = _after_age(first)
    assert next_step(Answer(messages=["Tushunarli."]), history, "36") == "treated"
    assert step_question("treated", script, history, "36").startswith(question)


def test_the_erection_told_unasked_goes_on_to_the_name() -> None:
    history = _after_age("Kattalashtirmoqchiman, hammasi yaxshi turadi")
    assert next_step(Answer(messages=["Tushunarli."]), history, "30") == "name"


@pytest.mark.parametrize("script", ["uz-latn", "uz-cyrl", "ru"])
@pytest.mark.parametrize("found", ["size", "implant"])
def test_the_fitting_question_counts_as_asked(found: str, script: str) -> None:
    history = [
        *_after_age("Olatni kattalashtirsa bo'ladimi?"),
        {"role": "user", "content": "30"},
        {"role": "assistant", "content": size_or_implant.QUESTION[found][script]},
        {"role": "user", "content": "yo'q, hammasi joyida"},
    ]
    assert "treated" in answered_steps(history)


def test_how_long_is_a_problem_for_the_size() -> None:
    reply = Answer(messages=["Tushunarli.", "Bu holat qachondan beri bor?"])
    problems = step_problems(reply, _after_age("15 sm kichkinami?"), [], False, False, "36")
    assert "not_for_them" in problems and "erection" in problems["not_for_them"]


async def test_how_long_never_reaches_a_size_question() -> None:
    """The model asks it three times: cut each time, and the fitting question
    is the doctor's own last resort."""
    since = {"messages": ["Тушунарли. Бу ҳолат қачондан бери бор?"]}
    history = _after_age("Менда турган холат 15 см. Кичкина ми?")
    model = Scripted(since, since, since)
    answer = await answer_to(model, "36", history, script="uz-cyrl")
    assert answer is not None
    assert answer.messages[-1] == ERECTION_CYRL
    assert not any("қачондан" in m for m in answer.messages)
    assert "Never ask" in model.systems[0] and "THE SIZE" in model.systems[0]


def test_the_rules_give_the_same_words() -> None:
    rules, _ = load_profile("sultonbek")
    flat = " ".join(rules.split())
    for found in size_or_implant.QUESTION.values():
        for question in found.values():
            assert question in flat
