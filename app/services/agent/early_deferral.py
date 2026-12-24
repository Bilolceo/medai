""" "Buni doktor ko'rikda aytadi" is not the answer to a complaint.

A patient told what bothers him and the first thing he read was that the
doctor explains it at the visit -- before his age, how long it has been or
whether he was treated (the clinic's administrator Asad, 2026-12-23; live,
2026-12-21: "Shuni havotirli joyi bormi?" got "Buni doktor ko'rikda sizni
ko'rib aytadi. Yoshingiz nechada?"). While the anamnesis is not over the
doctor is not named: the question is put off once -- "avval bir-ikki narsani
so'rab olay" -- and answered with the causes, when the three questions are
done.

Not here: prices, the medicine line, the size, an implant or an operation
(the doctor's own exact answers), an emergency, somebody else brought in."""

import re
from collections.abc import Sequence

from app.rag.llm import ChatMessage
from app.services import complaints, price_guard, promo_images
from app.services.agent import private_life, size_or_implant, weight_gain
from app.services.agent.model import Answer
from app.services.agent.patterns import A_TIME, CARD_NUMBER, INVITE
from app.services.agent.promises import ASKS_HARM
from app.services.agent.steps import (
    INTAKE,
    answered_steps,
    not_for_them,
    skipped_steps,
    step_question,
    told_unasked,
)
from app.services.agent.wishes import cannot_pay, names_a_day

_ANAMNESIS = ("age", "since", "treated")

_DEFERS = re.compile(
    r"(?i)\b(?:doktor|доктор|врач|shifokor|шифокор)\w*\b[^.!?]{0,90}"
    r"\b(?:ayt(?:adi|ib)|tushuntir|aniqla|bahola|javob ber|айт(?:ади|иб)|тушунтир|аниқла|баҳола"
    r"|жавоб бер|скажет|объясн|определит|ответит)"
)
# "Ko'pincha saqlanib qoladi, lekin aniq holatni doktor ko'rikda aytadi": only
# the second half goes, the answer stays.
_BUT = re.compile(r"(?i),?\s+(?:lekin|ammo|лекин|аммо|но)\s+([^.!?]*)")

# The doctor's own exact lines, whatever they are the answer to.
_EXACT = re.compile(
    r"(?i)\b(?:sm|см)\b|o.lcham|ўлчам|улчам|размер|сантиметр"
    r"|qayerdan va qanday olish|қаердан ва қандай олиш|где и как принимать"
    r"|narx|нарх|стоим|цен[аыу]\b"
)
_MEDICINE = re.compile(
    r"(?i)test[aeo]st|тест[аео]ст|steroid|стероид|gormon|гормон|anabol|анабол|viagra|виагр|sialis|сиалис"
    r"|\bdori|\bдори|\bukol|\bукол|tabletka|таблетк|лекарств|препарат|vitamin|витамин"
)
_ASKS = re.compile(
    r"(?i)\?|(?:mi|ми|mikan|микан)\b|\b(?:qanday|qanaqa|nega|nima(?:ga)?|qancha|necha"
    r"|қандай|қанақа|нега|нима(?:га)?|қанча|неча|как|почему|можно ли|что)\b"
)
_ONLY_ACKNOWLEDGES = re.compile(r"(?i)\W*(?:tushunarli|тушунарли|понятно|понял)?\W*")
_ACKNOWLEDGED = re.compile(r"(?i)^\s*(?:tushunarli|тушунарли|понятно|понял)\s*[.,!]\s*")
_OPENING = re.compile(r"(?i)assalom|ассалом|здравств|administrator|администратор")

FIRST = {
    "uz-latn": "Avval bir-ikki narsani so'rab olay, keyin savolingizga javob beraman.",
    "uz-cyrl": "Аввал бир-икки нарсани сўраб олай, кейин саволингизга жавоб бераман.",
    "ru": "Сначала задам пару вопросов, потом отвечу на ваш.",
}


# The same, however the model spelt its apostrophes.
_PUT_OFF = re.compile(
    r"(?i)avval bir-ikki narsani|аввал бир-икки нарсани|сначала задам пару вопросов"
)


def _patient(history: Sequence[ChatMessage] | None, user_message: str) -> list[str]:
    return [
        *(str(t["content"]) for t in history or [] if t.get("role") == "user"),
        user_message,
    ]


def _done(history: Sequence[ChatMessage] | None, user_message: str) -> set[str]:
    now = [*(history or []), ChatMessage(role="user", content=user_message)]
    return (
        answered_steps(now)
        | skipped_steps(history, user_message)
        | told_unasked(history, user_message)
        | not_for_them(history, user_message)
    )


def _an_illness(history: Sequence[ChatMessage] | None, user_message: str) -> bool:
    """What they write about has an anamnesis: a complaint told, nothing the
    doctor gave an exact answer of its own for."""
    said = _patient(history, user_message)
    return not (
        size_or_implant.topic(history, user_message)
        or weight_gain.in_conversation(history, user_message)
        or private_life.in_conversation(history, user_message)
        or _MEDICINE.search(user_message)
        or any(promo_images.OPERATION_NAMES.search(s) for s in said)
        or price_guard.asks_price(user_message, said[-2:-1])
        or names_a_day(user_message)
        or cannot_pay(said)
    )


def _without_deferral(message: str) -> str:
    kept = []
    for sentence in re.split(r"(?<=[.!?])(?=\s)", message):
        if (
            not _DEFERS.search(sentence)
            or _EXACT.search(sentence)
            or sentence.rstrip().endswith("?")
        ):
            kept.append(sentence)
            continue
        half = _BUT.search(sentence)
        if half and _DEFERS.search(half[1]) and not _DEFERS.search(sentence[: half.start()]):
            kept.append(sentence[: half.start()] + ".")
    return "".join(kept).strip()


def _put_off_once(answer: Answer, own: Sequence[str], user_message: str) -> None:
    """The model writes the line itself too: twice in one reply, or to "Jasur",
    who asked nothing (model check, 2026-12-24)."""
    said = any(_PUT_OFF.search(turn) for turn in own) or not _ASKS.search(user_message)
    messages = []
    for message in answer.messages:
        kept = []
        for sentence in re.split(r"(?<=[.!?])(?=\s)", message):
            if _PUT_OFF.search(sentence):
                if said:
                    continue
                said = True
            kept.append(sentence)
        if "".join(kept).strip():
            messages.append("".join(kept).strip())
    answer.messages = messages or answer.messages


def questions_before_the_doctor(
    answer: Answer,
    history: Sequence[ChatMessage] | None,
    own: Sequence[str],
    user_message: str,
    script: str | None,
) -> None:
    _put_off_once(answer, own, user_message)
    text = " ".join(answer.messages)
    if not _DEFERS.search(text) or not _an_illness(history, user_message):
        return
    # A price, a time, the card or the invitation: the conversation is past this.
    if price_guard.amounts(text) or A_TIME.search(text) or CARD_NUMBER.search(text):
        return
    # ("на осмотре" of the deferral itself is no invitation.)
    if answer.lead is not None or any(
        INVITE.search(_without_deferral(t)) for t in [*answer.messages, *own]
    ):
        return
    asked = [k for k in _ANAMNESIS if INTAKE[k].search(text)]
    missing = [k for k in _ANAMNESIS if k not in _done(history, user_message)]
    complaint = any(
        c.pattern.search(s) for c in complaints.CATEGORIES for s in _patient(history, user_message)
    )
    if not missing or not (asked or complaint):
        return
    alphabet = script if script in FIRST else "uz-latn"
    first = FIRST[alphabet]
    put_off = any(_PUT_OFF.search(turn) for turn in own)
    asks = bool(_ASKS.search(user_message))
    if asks and put_off:
        return  # asked once more: the honest line, not put off twice

    kept = [m for m in (_without_deferral(m) for m in answer.messages) if m]
    if kept == answer.messages:
        return
    # The question put off -- unless something the reply says answers it.
    left = [s for m in kept for s in re.split(r"(?<=[.!?])\s+", m)]
    says = [
        s
        for s in left
        if not s.endswith("?") and not _OPENING.search(s) and not _ONLY_ACKNOWLEDGES.fullmatch(s)
    ]
    already = any(_PUT_OFF.search(m) for m in kept)
    if asks and not already and (not says or ASKS_HARM.search(user_message)):
        at = next((i for i, m in enumerate(kept) if "?" in m), len(kept))
        if at < len(kept) and not _OPENING.search(kept[at]):
            kept[at] = f"{first} {_ACKNOWLEDGED.sub('', kept[at])}"
        else:
            kept.insert(at, first)
    if not any("?" in m for m in kept):
        kept.append(step_question(missing[0], script, history, user_message))
    answer.messages = kept


def put_off_note(
    history: Sequence[ChatMessage] | None, own: Sequence[str], user_message: str
) -> str:
    """The question put off is answered when the anamnesis is over."""
    if not any(_PUT_OFF.search(turn) for turn in own[-4:]):
        return ""
    if any(k not in _done(history, user_message) for k in _ANAMNESIS):
        return (
            "\n## YOU PUT OFF THE PATIENT'S QUESTION\nThe questions are not over: do not answer it"
            " yet and do not put it off again, only ask the next one.\n"
        )
    if any(INTAKE["name"].search(turn) for turn in own):
        return ""
    return (
        "\n## YOU PUT OFF THE PATIENT'S QUESTION\nYou said you would answer it after a few"
        " questions; they are done. Answer it now, together with the possible causes in general"
        " terms, then ask the name. Is it dangerous, does it harm, is it cured: only the rules'"
        " exact line (the doctor says it at the examination) -- no claim of your own.\n"
    )
