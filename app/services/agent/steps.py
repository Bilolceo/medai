"""The conversation's steps (the doctor's order: complaint, age, how long,
treated before, name, place, then the offer): a step done is not asked
again, a reply that stops the conversation is written again."""

import re
from collections.abc import Sequence

from app.rag.llm import ChatMessage
from app.services import price_guard, promo_images
from app.services.agent import size_or_implant, weight_gain
from app.services.agent.model import Answer
from app.services.agent.patterns import (
    A_TIME,
    APOSTROPHE,
    CARD_NUMBER,
    INVITE,
    OFFER_Q,
    PROMISES_BOOKING,
    same_words,
    times_in,
)
from app.services.agent.promises import ASKS_HARM
from app.services.agent.wishes import agreed_time, cannot_pay, names_a_day


def repeats_last_reply(answer: "Answer", own: Sequence[str], asked_again: bool = False) -> bool:
    """The whole reply word for word the bot's last one: stuck in a loop --
    unless the patient asked the very same thing again."""
    if not own or asked_again:
        return False
    last = promo_images.MARKER.sub("", own[-1]).split("📎")[0]
    return same_words(" ".join(answer.messages), last)


# The intake questions: once answered, never asked again in the conversation
# (2026-11-24, the doctor: "yana savolim bor" after the card, and the name
# Ayub had given ten minutes before was asked again).
INTAKE = {
    "name": re.compile(r"(?i)ismingiz|исмингиз|как вас зовут|ваше имя"),
    "place": re.compile(
        r"(?i)qayerdansiz|qayerliksiz|qaysi (?:shahar|viloyat)dan|qayerda yashaysiz"
        r"|қаердансиз|қаерликсиз|қайси (?:шаҳар|вилоят)дан|қаерда яшайсиз|откуда вы|где вы живёте"
    ),
    "since": re.compile(
        r"(?i)qachondan beri|qancha vaqtdan beri|қачондан бери|қанча вақтдан бери|качантан бери"
        r"|как давно|давно (?:это|у вас|началось|беспокоит)|с какого времени|когда"
        r" (?:это )?началось"
    ),
    "treated": re.compile(
        r"(?i)davolanganmisiz|ko.rsatganmisiz|ko.ringanmisiz|даволанганмисиз|кўрсатганмисиз"
        r"|кўринганмисиз|лечились|лечили\b"
        r"|dori\w* ichganmisiz|davolanish olganmisiz|дори\w* ичганмисиз|даволаниш олганмисиз"
        r"|обращались|(?:что-то|лекарств\w*|препарат\w*) принимали"
        r"|принимали (?:ли|лекарств|препарат)"
        # Its words for a size question (size_or_implant).
        r"|erek[ts]\w*\s+(?:bilan\s+)?(?:bog.liq\s+)?muammo\w*\s+(?:yo.qmi|bormi)"
        r"|эрекц\w*\s+(?:билан\s+)?(?:бо[ғг]ли[қк]\s+)?муаммо\w*\s+(?:й[ўу][қк]ми|борми)"
        r"|есть ли проблем\w* с эрекц"
    ),
    "age": re.compile(
        r"(?i)yoshingiz|nech(?:a|chi|anchi) yosh|ёшингиз|неч(?:а|чи|анчи) ёш|сколько вам лет"
        r"|ваш возраст"
    ),
}

# What an answer to an anamnesis question looks like. "bir oydan beri" in
# reply to "Yoshingiz nechada?" is not the age (2026-12-09: the age was taken
# as told, the model was told so and dropped the question). Name, place and
# "treated before": any reply counts.
_LOOKS_ANSWERED = {
    "age": re.compile(r"(?i)\d|yosh|ёш|лет|год"),
    "since": re.compile(
        r"(?i)\d|beri\b|бери\b|oy\b|oydan|kun|yil|hafta|ой\b|ойдан|кун|йил|ҳафта|хафта"
        r"|tug.il|туғил|тугил|doim|доим|bolalik|болалик|yaqinda|яқинда|ancha|анча|ko.pdan|кўпдан"
        r"|недел|месяц|год|лет|давно|недавно|bilmayman|билмайман|esim|эсим"
    ),
}


def _asked_again(
    answer: "Answer", history: Sequence[ChatMessage] | None, user_message: str = ""
) -> list[str]:
    """Intake questions in the answer that the bot asked earlier and the
    patient has answered since (the message being answered now is not
    counted: "narxi qancha?" after "Ismingiz nima?" gets the price and the
    name asked again)."""
    said = " ".join(answer.messages)
    done = (
        answered_steps(history)
        | skipped_steps(history, user_message)
        | told_unasked(history, user_message)
    )
    return [k for k in INTAKE if k in done and INTAKE[k].search(said)]


def _asks(history: Sequence[ChatMessage] | None) -> list[tuple[str, list[str]]]:
    """Each intake question the bot asked, with the patient's replies after it."""
    turns = list(history or [])
    found = []
    for i, turn in enumerate(turns):
        if turn.get("role") != "assistant":
            continue
        later = [str(t["content"]) for t in turns[i + 1 :] if t.get("role") == "user"]
        later = [t for t in later if t.strip()]
        if later:
            found += [(k, later) for k, p in INTAKE.items() if p.search(str(turn["content"]))]
    return found


def answered_steps(history: Sequence[ChatMessage] | None) -> set[str]:
    """The intake questions the bot asked and the patient answered."""
    answered = set()
    for key, later in _asks(history):
        looks = _LOOKS_ANSWERED.get(key)
        if looks is None or any(looks.search(t) for t in later):
            answered.add(key)
    return answered


def skipped_steps(history: Sequence[ChatMessage] | None, user_message: str = "") -> set[str]:
    """Asked twice, answered neither time -- the message being answered now
    counts as the reply to the second ask: not asked a third time, the
    conversation goes on without it (2026-12-09: the age asked four times
    running, the patient never brought to the clinic invitation)."""
    turns = [*(history or []), ChatMessage(role="user", content=user_message)]
    counts: dict[str, int] = {}
    for key, _ in _asks(turns):
        counts[key] = counts.get(key, 0) + 1
    return {k for k, n in counts.items() if n >= 2} - answered_steps(turns)


# Told in the patient's own words, unasked: "35 yoshman, 1 yildan beri,
# davolanmaganman" -- those steps are done.
_TOLD = {
    "age": re.compile(r"(?i)\b\d{1,2}\s*(?:yosh|ёш|лет|год)|yoshdaman|ёшдаман"),
    "since": re.compile(
        r"(?i)beri\b|бери\b|\d+\s*(?:oy|yil|kun|hafta|ой|йил|кун|ҳафта|хафта|месяц|недел|дн)"
        r"|tug.ilgan(?:dan|idan)|туғилган(?:дан|идан)|тугилган(?:дан|идан)|назад"
    ),
    # Said as done or not done -- "doktorga ko'rsatmaganmiz", "dori ichganman"
    # -- not "doktorga ko'rinsam bo'ladimi?" (2026-12-09, T26: asked again).
    "treated": re.compile(
        r"(?i)davolan(?:gan|ma(?:gan|dim|dik)|dim|dik)|даволан(?:ган|ма(?:ган|дим|дик)|дим|дик)"
        r"|ko.rsat(?:gan|ma(?:gan|dim|dik)|dim|dik)|кўрсат(?:ган|ма(?:ган|дим|дик)|дим|дик)"
        r"|ko.rin(?:gan|ma(?:gan|dim)|dim)|кўрин(?:ган|ма(?:ган|дим)|дим)"
        r"|dori\w* ich(?:gan|ma(?:gan|dim)|dim)|дори\w* ич(?:ган|ма(?:ган|дим)|дим)"
        r"|лечил|принимал|urologga bor|урологга бор"
    ),
}


def told_unasked(history: Sequence[ChatMessage] | None, user_message: str) -> set[str]:
    """Intake steps the patient told without being asked."""
    said = [str(t["content"]) for t in (history or []) if t.get("role") == "user"]
    said.append(user_message)
    told = {k for k, p in _TOLD.items() if any(p.search(t) for t in said)}
    if size_or_implant.topic(history, user_message) == "size" and size_or_implant.erection_told(
        history, user_message
    ):
        told.add("treated")
    return told


def not_for_them(history: Sequence[ChatMessage] | None, user_message: str) -> set[str]:
    """The steps that do not fit what the patient asks about: no "qachondan
    beri" to a size or implant question (the owner, 2026-12-18), and none of
    the anamnesis to somebody who wants to put on weight (the clinic's
    administrator, 2026-12-18)."""
    if weight_gain.in_conversation(history, user_message):
        return {"age", "since", "treated"}
    return {"since"} if size_or_implant.topic(history, user_message) else set()


def step_asked(step: str, history: Sequence[ChatMessage] | None, user_message: str) -> str:
    """What the retry is told the next step asks."""
    found = size_or_implant.topic(history, user_message)
    if step == "treated" and found:
        return size_or_implant.ASKED[found]
    return STEP_ASKED[step]


def step_question(
    step: str, script: str | None, history: Sequence[ChatMessage] | None, user_message: str
) -> str:
    """The doctor's own wording of the step, in the patient's alphabet."""
    script = script if script in STEP_QUESTION else "uz-latn"
    found = size_or_implant.topic(history, user_message)
    if step == "treated" and found:
        return size_or_implant.QUESTION[found][script]
    return STEP_QUESTION[script][step]


# The anamnesis in the doctor's order, then name and place (rules, steps 3-5).
_STEPS = ("age", "since", "treated", "name", "place")

STEP_ASKED = {
    "age": "their age (step 3a)",
    "since": "how long it has been (step 3b)",
    "treated": "whether they were treated before (step 3c)",
    "name": "their name (step 4 -- with the possible causes first, once, if not told yet)",
    "place": "where they are from (step 5)",
}

# The doctor's own wording of each step, for the last resort below.
STEP_QUESTION = {
    "uz-latn": {
        "age": "Yoshingiz nechada?",
        "since": "Bu holat qachondan beri bor?",
        "treated": (
            "Oldin boshqa doktorlarga ko'rinib, davolanganmisiz yoki biror dori ichganmisiz?"
        ),
        "name": "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?",
        "place": "Qayerdansiz?",
    },
    "uz-cyrl": {
        "age": "Ёшингиз нечада?",
        "since": "Бу ҳолат қачондан бери бор?",
        "treated": "Олдин бошқа докторларга кўриниб, даволанганмисиз ёки бирор дори ичганмисиз?",
        "name": "Исмингиз нима, сизга қандай мурожаат қилсам бўлади?",
        "place": "Қаердансиз?",
    },
    "ru": {
        "age": "Сколько вам лет?",
        "since": "Как давно это беспокоит?",
        "treated": "Вы раньше лечились или принимали лекарства?",
        "name": "Как вас зовут?",
        "place": "Откуда вы?",
    },
}


def next_step(
    answer: "Answer", history: Sequence[ChatMessage] | None, user_message: str
) -> str | None:
    """The first intake step not done yet from the last one asked on -- done
    is asked and answered, asked twice, told unasked, or known -- or None
    when the intake is over. Steps before the last one asked were the
    model's to skip."""
    turns = [*(history or []), ChatMessage(role="user", content=user_message)]
    asked = [_STEPS.index(k) for k, _ in _asks(turns) if k in _STEPS]
    if not asked:
        return None
    known = answer.known or {}
    # The message being answered now counts when it plainly is the answer
    # ("36" to the age) -- else the last resort asked the age again.
    plainly = {k for k in answered_steps(turns) if k in _LOOKS_ANSWERED}
    done = (
        answered_steps(history)
        | plainly
        | skipped_steps(history, user_message)
        | told_unasked(history, user_message)
    )
    done |= {k for k in ("name", "place") if known.get(k)}
    done |= not_for_them(history, user_message)
    return next((k for k in _STEPS[max(asked) :] if k not in done), None)


# Somebody else to be seen too, brought up after the patient's own intake:
# "Амакимми огли хам шунака огрик боляпти / Уни хам обкесам боладми"
# (2026-12-09, med.uz.ai). Their age, how long, name and place are new
# questions, not the patient's own asked again -- they were cut as asked
# again, and the reply was left saying the line before it once more.
_ALSO = re.compile(r"(?i)\b(?:ham|xam|ҳам|хам|тоже|также|birga|бирга|вместе)\b")

_HIM_TOO = re.compile(
    r"(?i)\b(?:uni|unga|уни|унга)\s+(?:ham|xam|ҳам|хам)\b|\b(?:его|её|ее|ему|ей)\s+тоже\b"
)

_RELATIVE = re.compile(
    r"(?i)\b(?:"
    rf"[ou]{APOSTROPHE}g{APOSTROPHE}(?:il\b|li\w*)|[ўуо][ғг](?:ил\b|ли\w*)"
    r"|(?:qiz|қиз|киз)(?:i|im|imiz|ingiz|imni|imga|и|им|имиз|ингиз|имни|имга)\b"
    r"|(?:aka|uka|opa|ota|ona|dada|ака|ука|опа|ота|она|дада)"
    r"(?:m|si|mni|mga|miz|ngiz|м|си|мни|мга|миз|нгиз)\b"
    r"|singl\w*|сингл\w*|amaki\w*|амаки\w*"
    rf"|tog{APOSTROPHE}a\w*|тоға\w*|тога\w*|xola\w*|хола\w*|(?:amma|амма)(?:m|si|м|си)\w*"
    r"|jiyan\w*|жиян\w*|(?:bobo|buva|бобо|бува)(?:m|si|м|си)\w*|kuyov\w*|куёв\w*"
    r"|qarindosh\w*|қариндош\w*|кариндош\w*"
    rf"|do{APOSTROPHE}st\w*|дўст\w*|дуст\w*|o{APOSTROPHE}rto[qg]\w*|ўртоқ\w*|ўртоғ\w*|уртог\w*"
    rf"|jo{APOSTROPHE}ra\w*|жўра\w*|жура\w*|sherig\w*|шериг\w*"
    r"|(?:xotin|хотин)(?:im|i|им|и)\w*|(?:erim|эрим)(?:ni|ga|ни|га)?\b|turmush\w*|турмуш\w*"
    r"|сын\w*|доч\w*|брат\w*|отц\w*|отец|пап[аыу]\b|муж(?:а|у)?\b|жен[аеуы]\b"
    r"|друг(?:а|у|ом)?\b|подруг\w*|дяд\w*|племянник\w*|родственник\w*"
    r")"
)


def someone_else(message: str) -> bool:
    return bool(_HIM_TOO.search(message) or (_RELATIVE.search(message) and _ALSO.search(message)))


def this_patient(
    history: Sequence[ChatMessage] | None, user_message: str
) -> tuple[list[ChatMessage], bool]:
    """The turns the intake guards look at, and whether they are about a
    second person: from the patient's message bringing somebody else in, if
    the patient's own intake had begun before it -- else all of them."""
    turns = list(history or [])
    said = [*turns, ChatMessage(role="user", content=user_message)]
    start = next(
        (
            i
            for i in range(len(said) - 1, -1, -1)
            if said[i].get("role") == "user" and someone_else(str(said[i]["content"]))
        ),
        None,
    )
    if start is None or not _asks(turns[:start]):
        return turns, False
    return turns[start:], True


def _drop_questions(message: str, keys: Sequence[str]) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", message)
    kept = [x for x in sentences if not any(INTAKE[k].search(x) for k in keys)]
    return " ".join(kept).strip()


def _too_early(
    answer: "Answer", user_message: str = "", history: Sequence[ChatMessage] | None = None
) -> list[str]:
    """The steps still missing for what the reply moves on to -- the order is
    the doctor's: name and place before the offer (clinic or online), and the
    patient's own choice before a time (2026-11-25: "qachon kelsam bo'ladi?";
    2026-11-27: a parent's question and straight to "klinikaga kelasizmi")."""
    if answer.known is None or answer.lead is not None:
        return []
    # "Bugun kelsam bo'ladimi?" gets a time, "kartam yo'q" the clinic, at any
    # step (the doctor's side, 2026-12-17).
    said = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    if (
        names_a_day(user_message)
        or cannot_pay([*said, user_message])
        or agreed_time(history, user_message)
    ):
        return []
    # "Bugun 20:00 da borsam bo'ladimi?" -- "20:00 da klinika ishlamaydi" answers
    # the patient's own time, it offers none (2026-12-09: the answer was cut
    # and the question left unanswered).
    theirs = times_in(user_message)
    if any(times_in(t.group(0)) - theirs for m in answer.messages for t in A_TIME.finditer(m)):
        need: tuple[str, ...] = ("name", "place", "visit")
    elif any(INVITE.search(m) or (OFFER_Q.search(m) and "?" in m) for m in answer.messages):
        need = ("name", "place")
    else:
        return []
    return [k for k in need if not answer.known.get(k)]


# "Tushunarli." in front of a long line sent before is the same line (live,
# 2026-12-18: the clinic-or-online offer sent twice, the second time behind it).
_ACKNOWLEDGED = re.compile(
    r"(?i)^\s*(?:tushunarli|тушунарли|понятно|yaxshi|яхши|хорошо|xo.p|хўп)\s*[.,!]\s*"
)


def _said_before(answer: "Answer", own: Sequence[str]) -> list[str]:
    """Bubbles of the answer the bot already sent word for word earlier in
    the conversation (2026-11-25: the testosterone line three times running)."""
    earlier = [
        b
        for turn in own
        for b in re.split(r"\n\s*\n|\s*\|\|\|\s*", promo_images.MARKER.sub("", turn))
        if len(b.strip()) > 25 and "📎" not in b and not CARD_NUMBER.search(b)
    ]
    return [
        m
        for m in answer.messages
        if any(same_words(m, b) or same_words(_ACKNOWLEDGED.sub("", m), b) for b in earlier)
    ]


def _stalls(answer: "Answer") -> bool:
    """The reply promises to book and asks nothing, gives no time, no card,
    no lead (2026-11-27, med.uz.ai: "ёзиб қўяман" twice, the conversation
    stood still)."""
    text = " ".join(answer.messages)
    return bool(
        PROMISES_BOOKING.search(text)
        and "?" not in text
        and answer.lead is None
        and not A_TIME.search(text)
        and not CARD_NUMBER.search(text)
        and not answer.cards
    )


def names_an_operation(
    answer: "Answer", history: Sequence[ChatMessage] | None, user_message: str
) -> str | None:
    """The operation the patient named and asked the price of, when the reply
    lists them all and asks which. "Varikasele operatsiyasi narxi ?" and, in
    the next bubble, "Канча нархи" got the whole list (live, 2026-12-15: "ozi
    varikaselni narxini so'raganu, nega yana qaysi operatsiya deydi")."""
    text = " ".join(answer.messages)
    listed = [t for t, (pattern, _) in promo_images.OPERATIONS.items() if pattern.search(text)]
    if len(listed) < 3 or "?" not in text or price_guard.amounts(text):
        return None
    patient = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    recent = [*patient[-2:], user_message]
    if not any(promo_images.PRICE_WORD.search(t) for t in recent):
        return None
    named = (promo_images.OPERATION_NAMES.search(t) for t in reversed(recent))
    return next((found.group(0) for found in named if found), None)


_STEP = {
    "name": "their name (step 4)",
    "place": "where they are from (step 5)",
    "visit": "whether they will come to the clinic (step 7a: invite them; online only if they ask)",
}


def step_problems(
    answer: "Answer",
    history: Sequence[ChatMessage] | None,
    own: Sequence[str],
    asked_again: bool,
    no_times: bool,
    user_message: str = "",
) -> dict[str, str]:
    """Everything wrong with the reply's place in the conversation, checked
    together: a known question asked again, a time before the place and the
    clinic/online choice, a line already said."""
    found: dict[str, str] = {}
    unfit = [
        k
        for k in not_for_them(history, user_message)
        if INTAKE[k].search(" ".join(answer.messages))
    ]
    if unfit and weight_gain.in_conversation(history, user_message):
        found["not_for_them"] = (
            "It asks the anamnesis of an illness (" + ", ".join(unfit) + "), but the patient"
            " wants to put on weight or muscle -- that is not an illness. Do not ask it; the next"
            " step is their name, then where they are from."
        )
    elif unfit:
        found["not_for_them"] = (
            'It asks how long it has been ("qachondan beri"), but the patient asks about the'
            " size or an implant -- there is no condition to time. Do not ask it; the next step is "
            + step_asked("treated", history, user_message)
            + "."
        )
    asked = [k for k in _asked_again(answer, history, user_message) if k not in unfit]
    told = [k for k in asked if k in answered_steps(history)]
    given_up = [k for k in asked if k not in told]
    if told:
        found["asked_again"] = (
            "It asks again what the patient already told (" + ", ".join(told) + ")."
        )
    if given_up:
        found["asked_twice"] = (
            "It asks again what you already asked twice without an answer ("
            + ", ".join(given_up)
            + "). Do not ask it again: go on to the next step without it."
        )
    missing = [] if no_times else _too_early(answer, user_message, history)
    if missing:
        found["too_early"] = (
            "It goes on to the offer or a time, but the patient has not yet told "
            + " and ".join(_STEP[k] for k in missing)
            + ". Not yet: answer their message briefly and ask the first of these."
        )
    if _stalls(answer):
        found["stalls"] = (
            "It only says you will book them and asks nothing. Booking needs the next missing step:"
            " ask it in this reply (one question)."
        )
    named = names_an_operation(answer, history, user_message)
    if named:
        found["names_it"] = (
            f'It asks which operation, but the patient already named one ("{named}") and asks its'
            " price: give that operation's price and its card, do not list the others."
        )
    said = [] if asked_again or ASKS_HARM.search(user_message) else _said_before(answer, own)
    if said and len(said) == len(answer.messages):
        found["said_before"] = (
            "It only repeats what you already wrote earlier. Do not say it again: take the"
            " patient's new message as their answer and go on to the next step."
        )
    return found  # a part repeated is only cut out (below), no retry


def cut_what_is_wrong(
    answer: "Answer",
    history: Sequence[ChatMessage] | None,
    own: Sequence[str],
    asked_again: bool,
    no_times: bool,
    user_message: str = "",
) -> None:
    """Cut out of the reply what is still wrong after the review: a question
    the patient already answered, a time before the patient chose to come, a
    bubble already sent word for word."""
    asked = sorted(
        set(_asked_again(answer, history, user_message)) | not_for_them(history, user_message)
    )
    if asked:
        answer.messages = [m for m in (_drop_questions(m, asked) for m in answer.messages) if m]
    if not no_times and "visit" in _too_early(answer, user_message, history):
        untimed = [m for m in answer.messages if not A_TIME.search(m)]
        answer.messages = untimed or answer.messages
    said = [] if asked_again or ASKS_HARM.search(user_message) else _said_before(answer, own)
    if said and len(said) < len(answer.messages):
        answer.messages = [m for m in answer.messages if m not in said]


def only_repeats(answer: "Answer", own: Sequence[str], asked_again: bool = False) -> bool:
    """All that is left of the reply was sent before word for word: "Ha, 30
    yoshli kishi qabulga kelsa bo'ladi." once more, its question cut
    (2026-12-09, med.uz.ai)."""
    if asked_again or not answer.messages:
        return False
    return len(_said_before(answer, own)) == len(answer.messages)


def hangs(answer: "Answer", was_asking: bool) -> bool:
    """Nothing left, or a reply that asked a question and has none now and
    no other next step (a time, the card, a lead)."""
    if not answer.messages:
        return True
    text = " ".join(answer.messages)
    return (
        was_asking
        and "?" not in text
        # "Ismingizni yozing." asks too, with no question mark.
        and not any(p.search(text) for p in INTAKE.values())
        and answer.lead is None
        and not A_TIME.search(text)
        and not CARD_NUMBER.search(text)
    )


def echoes_patient(answer: "Answer", message: str) -> bool:
    """A message that only repeats the patient's own words back."""
    said = re.sub(r"\W+", " ", message).strip().lower()
    return len(said) > 8 and any(
        re.sub(r"\W+", " ", m).strip().lower() == said for m in answer.messages
    )
