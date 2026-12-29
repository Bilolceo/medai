"""The agent's turn, stage by stage. decide() reads as the list of them; each
stage is one function, and a new guard goes into the one stage it belongs
to, at the place in its order where it reads what the guards before it
left:

1. the draft          the model's answer, read as JSON; written again when
                      it only echoes the patient or its own last reply;
2. the steps          the doctor's order of questions (steps.py): one
                      review, one retry, what is still wrong cut out, a
                      reply never left without its next step;
3. the alphabet       the patient's own, or written again;
4. the text           the number the patient left goes to the administrator,
                      the introduction, the visit and its time said once,
                      with its day, never "booked" before it is, no early
                      reassurance, one "Tushunarli", no call promised "now", no
                      operation called harmless, no cure promised,
                      his private life no illness, "does it harm?" answered,
                      no "the doctor will tell" before the anamnesis is over,
                      no payment nag, a minor's parent, the Cyrillic tidied,
                      the right address in its own bubble, no line of
                      the last reply said again to a bare answer;
5. the prices         a sum no service names is corrected once, then cut;
6. cards and payment  a price's card, an operation's card only with a
                      price, a whole phone number for a lead, the card
                      number only with a booking, no booking
                      before the receipt, never to a complaint or to
                      a patient who cannot pay by card,
                      one closing line after an operation's price;
7. safety             the last word: an emergency gets the doctor's line,
                      a complaint about the clinic, or a promised call that
                      never came, goes to a person.

None from decide() is a turn the agent could not answer: the caller hands
it to a person (app.services.turn) -- nothing older answers in its place."""

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.rag.llm import ChatMessage, LLMProvider
from app.services import booking_notice, bubbles, language, phone_check, phone_guard, price_guard
from app.services.agent import size_or_implant, video, weight_gain
from app.services.agent.address import (
    address_note,
    address_when_asked,
    correct_old_address,
    right_address,
    without_old_address,
)
from app.services.agent.after_price import (
    both_sides_price,
    close_after_price,
    lone_both_sides_sums,
)
from app.services.agent.booking import (
    minor_with_parent,
    not_booked_yet,
    one_booking_promise,
    same_kind_of_visit,
    time_with_its_day,
)
from app.services.agent.contact import (
    Contact,
    contact_note,
    keep_contact,
    left_contact,
    no_number_thanked,
    no_refused_number,
    number_when_asked,
)
from app.services.agent.early_deferral import put_off_note, questions_before_the_doctor
from app.services.agent.far_place import far_told_of_online, infertility_at_the_clinic
from app.services.agent.model import (
    SCRIPT_NAMES,
    Answer,
    ask_model,
    load_profile,
    parse,
    sent_cards,
    system_prompt,
)
from app.services.agent.moment import CROSSED, has_visit
from app.services.agent.offered_times import (
    CORRECT_TIME,
    drop_wrong_times,
    far_not_soon,
    free_for,
    no_false_tomorrow,
    wrong_times,
)
from app.services.agent.patterns import same_words
from app.services.agent.payment import (
    CORRECT_PRICE,
    card_only_with_a_booking,
    card_prices,
    drop_payment_nag,
    no_booking_before_the_receipt,
    no_card_number_before_a_time,
    no_card_number_to_a_complaint,
    no_card_number_with_operation,
    price_problems,
    with_card,
)
from app.services.agent.private_life import not_an_illness, private_note, told_privately
from app.services.agent.promises import (
    NOBODY_CALLED,
    answers_harm,
    no_call_now,
    no_cure_promised,
    no_harmless,
)
from app.services.agent.safety import (
    COMPLAINT_ABOUT_US,
    EMERGENCY_SAID,
    emergency_lines,
    is_emergency,
)
from app.services.agent.said_again import not_said_again
from app.services.agent.steps import (
    answered_steps,
    cut_what_is_wrong,
    echoes_patient,
    hangs,
    next_step,
    only_repeats,
    repeats_last_reply,
    skipped_steps,
    step_asked,
    step_problems,
    step_question,
    this_patient,
)
from app.services.agent.wishes import (
    cannot_pay,
    held_by_the_half,
    no_card_when_they_cannot_pay,
    wish_notes,
)
from app.services.agent.wording import (
    complete_introduction,
    drop_early_reassurance,
    foreign_bubbles,
    intro_alone,
    latin_slips_to_cyrillic,
    one_acknowledgement,
    one_introduction,
    said_once,
    tidy_cyrillic,
    with_introduction,
    without_card_text,
)
from app.services.doctor_template import to_cyrillic

logger = logging.getLogger(__name__)


@dataclass
class Turn:
    """What every stage reads: this message and the conversation before it."""

    profile: str
    user_message: str
    history: list[ChatMessage]
    script: str | None
    images: Sequence[Mapping[str, Any]]
    # The assistant's earlier replies, and the cards they carried.
    own: list[str]
    cards_sent: list[str]
    system: str
    conversation: list[ChatMessage]
    # The patient sent the very same message again.
    asked_again: bool
    crossed: bool
    emergency: bool
    # The turns the step guards read, and whether they are about somebody
    # else the patient brought in (steps.this_patient).
    intake: list[ChatMessage]
    second: bool
    now: datetime
    slots: Sequence[datetime]
    # In the appointment book already, for a visit still to come.
    booked: bool
    # The address typed in the dashboard.
    address: str
    # The number they left, asking to be written to or rung.
    contact: Contact | None


async def decide(
    provider: LLMProvider,
    *,
    profile: str,
    user_message: str,
    history: Sequence[ChatMessage] | None,
    now_local: datetime,
    slots: Sequence[datetime],
    images: Sequence[Mapping[str, Any]],
    script: str | None = None,
    about: str = "",
    address: str = "",
) -> Answer | None:
    """The reply to this message, or None when there is none to send.

    `about` is what the messages do not say themselves: the days they were
    written on, the visit already booked (app.services.agent.moment).
    `address` is the dashboard's own (app.services.agent.address)."""
    turn = _turn(profile, user_message, history, now_local, slots, images, script, about, address)
    drafted = await _draft(provider, turn)
    if drafted is None:
        return None
    answer, raw = drafted
    answer = await _steps(provider, turn, answer)
    if not answer.messages and not (turn.contact or told_privately(user_message)):
        return None
    answer = await _alphabet(provider, turn, answer)
    _text(answer, turn)
    if not answer.messages:
        return None
    priced = await _prices(provider, turn, answer, raw)
    if priced is None:
        return None
    priced = await _times(provider, turn, priced, raw)
    if priced is None:
        return None
    _cards_and_payment(priced, turn)
    if not turn.emergency and not COMPLAINT_ABOUT_US.search(user_message):
        address_when_asked(priced, user_message, turn.profile, turn.script, turn.address)
        correct_old_address(priced, turn.own, turn.profile, turn.script, turn.address)
    _safety(priced, turn)
    return priced


def _turn(
    profile: str,
    user_message: str,
    history: Sequence[ChatMessage] | None,
    now_local: datetime,
    slots: Sequence[datetime],
    images: Sequence[Mapping[str, Any]],
    script: str | None,
    about: str = "",
    address: str = "",
) -> Turn:
    turns = list(history or [])
    own = [str(t["content"]) for t in turns if t.get("role") == "assistant"]
    cards_sent = sent_cards(images, own)
    system = system_prompt(
        profile, now_local=now_local, slots=slots, cards_sent=cards_sent, about=about
    )
    if script in SCRIPT_NAMES:
        system += f"\n## THE PATIENT WRITES IN: {SCRIPT_NAMES[script]} -- answer in it.\n"
    patient_before = [str(t["content"]) for t in turns if t.get("role") == "user"]
    booked = has_visit(about)
    system += address_note(profile, address)
    system += wish_notes(turns, user_message, now_local, slots, booked)
    system += contact_note(turns, user_message) + private_note(turns, user_message)
    intake, second = this_patient(turns, user_message)
    system += size_or_implant.note(intake, user_message, second)
    system += weight_gain.note(turns, user_message, script)
    if not second:
        system += put_off_note(intake, own, user_message)
    system += video.reminder(about, user_message)
    return Turn(
        profile=profile,
        user_message=user_message,
        history=turns,
        script=script,
        images=images,
        own=own,
        cards_sent=cards_sent,
        system=system,
        # The guards read what was really sent; the model, the corrected copy.
        conversation=[
            *without_old_address(turns, profile, script, address),
            ChatMessage(role="user", content=user_message),
        ],
        asked_again=bool(patient_before) and same_words(patient_before[-1], user_message),
        crossed=CROSSED in about,
        emergency=is_emergency(user_message),
        intake=intake,
        second=second,
        now=now_local,
        slots=slots,
        booked=booked,
        address=address,
        contact=left_contact(turns, user_message),
    )


async def _draft(provider: LLMProvider, turn: Turn) -> tuple[Answer, str] | None:
    """1. The model's answer and its raw text. Only echoing the patient or
    its own last reply gets one more try; twice is no answer."""

    def stuck(answer: Answer) -> bool:
        return echoes_patient(answer, turn.user_message) or repeats_last_reply(
            answer, turn.own, turn.asked_again
        )

    raw = await ask_model(provider, turn.system, turn.conversation)
    answer = parse(raw)
    if answer is not None and stuck(answer):
        logger.warning("agent_echoed_or_repeated")
        raw = await ask_model(
            provider,
            turn.system
            + "\n\nYour draft repeated the patient's words or your own last reply word for word."
            " Answer what the patient just wrote and move the conversation forward.",
            turn.conversation,
        )
        answer = parse(raw)
        if answer is not None and stuck(answer):
            logger.warning("agent_stuck")
            return None
    if answer is None:
        logger.warning("agent_unparsed", extra={"raw": raw[:300]})
        raw = await ask_model(
            provider, turn.system + "\n\nAnswer with the JSON object only.", turn.conversation
        )
        answer = parse(raw)
        if answer is None:
            return None
    return answer, raw


async def _steps(provider: LLMProvider, turn: Turn, answer: Answer) -> Answer:
    """2. The doctor's order of questions. One review and one retry for all
    of it (a retry that fixes one problem must not bring back another);
    what is still wrong is cut out; a reply left with no next step is
    written again, and twice gets the doctor's own question for it."""
    review = (turn.intake, turn.own, turn.asked_again, turn.emergency, turn.user_message)
    problems = step_problems(answer, *review)
    if problems:
        logger.warning("agent_step_problems", extra={"problems": list(problems)})
        retry = parse(
            await ask_model(
                provider,
                turn.system
                + "\n\nYour draft has these problems -- write it again without them:\n- "
                + "\n- ".join(problems.values())
                + "\nAnswer the patient's new message and ask only the next step still missing,"
                " one question.",
                turn.conversation,
            )
        )
        if retry is not None and len(step_problems(retry, *review)) < len(problems):
            answer = retry

    def stopped(reply: Answer, was_asking: bool) -> bool:
        return hangs(reply, was_asking) or only_repeats(reply, turn.own, turn.asked_again)

    asking = any("?" in m for m in answer.messages)
    cut_what_is_wrong(answer, *review)
    if not stopped(answer, asking):
        return answer
    if turn.contact is not None or told_privately(turn.user_message):
        return answer  # no step question here: their own guards write the rest
    logger.warning("agent_cut_left_no_question")
    step = next_step(answer, turn.intake, turn.user_message)
    again = parse(
        await ask_model(
            provider,
            turn.system
            + "\n\nYour draft asked again a question that is done (told so far: "
            + (", ".join(sorted(answered_steps(turn.intake))) or "nothing yet")
            + "; asked twice without an answer, not to be asked again: "
            + (", ".join(sorted(skipped_steps(turn.intake, turn.user_message))) or "none")
            + "). Answer the patient's new message, then: "
            + _ask_now(step, turn),
            turn.conversation,
        )
    )
    if again is not None:
        asking_again = any("?" in m for m in again.messages)
        cut_what_is_wrong(again, *review)
        if again.messages and (not answer.messages or not stopped(again, asking_again)):
            answer = again
    if step and not turn.second and stopped(answer, asking):
        # Twice no next step: the doctor's own question for it (2026-12-09,
        # T1: "Tushunarli, dorilar ichgansiz." and nothing more). Not about
        # somebody else: these words ask the patient.
        answer.messages.append(step_question(step, turn.script, turn.intake, turn.user_message))
    return answer


def _ask_now(step: str | None, turn: Turn) -> str:
    """What the retry of a reply with no next step is told to ask."""
    if step:
        return f"The next step is {step_asked(step, turn.intake, turn.user_message)}: ask that."
    if turn.second:
        return (
            "The patient now asks for somebody else to be seen too: ask about that person,"
            " in the third person, the next thing not told yet (their age, their name,"
            " where they are from), one question -- or, all told, offer the time right"
            " next to the patient's own."
        )
    return (
        "The anamnesis, name and place are done: go on with step 7 (the clinic"
        " invitation, or the patient's choice) -- do not ask any of them again."
    )


def _uzbek_to_a_russian(answer: Answer, turn: Turn) -> bool:
    """A Russian message answered in Uzbek Cyrillic: the alphabet is right, the
    language is not ("Вы вообще отвечаете?!", model check, 2026-12-24)."""
    return (
        turn.script == "ru"
        and language.plainly_russian(turn.user_message)
        and any(language.uzbek_cyrillic(m) for m in answer.messages)
    )


async def _alphabet(provider: LLMProvider, turn: Turn, answer: Answer) -> Answer:
    """3. The patient's alphabet: a reply in the other one -- or one bubble
    of it -- is written again, once; Cyrillic still in Latin is put in
    Cyrillic letter by letter."""
    script = turn.script
    if script not in SCRIPT_NAMES:
        return answer
    wrote = language.clear_script(" ".join(answer.messages))
    if not (
        (wrote and wrote != script and {script, wrote} != {"uz-cyrl", "ru"})
        or foreign_bubbles(answer, script)
        or _uzbek_to_a_russian(answer, turn)
    ):
        return answer
    logger.warning("agent_wrong_script", extra={"want": script, "got": wrote})
    again = parse(
        await ask_model(
            provider,
            turn.system + f"\n\nWrite the whole answer in {SCRIPT_NAMES[script]}.",
            turn.conversation,
        )
    )
    if (
        again is not None
        and again.messages
        and language.clear_script(" ".join(again.messages)) in (None, script)
        and not foreign_bubbles(again, script)
        and not _uzbek_to_a_russian(again, turn)
    ):
        return again
    if script == "uz-cyrl":
        answer.messages = [
            to_cyrillic(m) if language.foreign_alphabet(m, script) else m for m in answer.messages
        ]
    return answer


def _text(answer: Answer, turn: Turn) -> None:
    """4. The text as it is sent, in this order -- each reads what the one
    before it left."""
    keep_contact(answer, turn.contact, turn.user_message, turn.script)
    no_number_thanked(answer, turn.history, turn.user_message, turn.script)
    no_false_tomorrow(answer, turn.now)
    far_not_soon(
        answer,
        turn.own,
        [*(str(t["content"]) for t in turn.history if t.get("role") == "user"), turn.user_message],
        turn.now,
        turn.script,
    )
    first = not turn.own
    if first:
        with_introduction(answer, turn.profile, turn.user_message, turn.script)
    complete_introduction(answer, turn.profile)
    one_introduction(answer)
    if first:
        intro_alone(answer)
    same_kind_of_visit(answer, turn.history, turn.user_message)
    not_booked_yet(answer, turn.booked)
    time_with_its_day(answer, turn.history, turn.user_message, turn.slots, turn.now, turn.script)
    one_booking_promise(answer)
    drop_early_reassurance(answer)
    one_acknowledgement(answer)
    no_call_now(answer)
    no_harmless(answer, turn.script)
    no_cure_promised(answer, turn.script)
    not_an_illness(answer, turn.history, turn.user_message, turn.script)
    weight_gain.keep_to_it(answer, turn.history, turn.user_message, turn.script)
    answers_harm(answer, turn.own, turn.user_message, turn.script)
    if not (turn.second or turn.emergency or turn.contact):
        questions_before_the_doctor(answer, turn.intake, turn.own, turn.user_message, turn.script)
    no_refused_number(answer, turn.script)
    drop_payment_nag(answer, turn.own, turn.user_message)
    minor_with_parent(answer, turn.history, turn.own, turn.user_message, turn.script)
    if not (turn.second or turn.emergency or turn.contact):
        far_told_of_online(answer, turn.history, turn.own, turn.user_message, turn.script)
        infertility_at_the_clinic(answer, turn.history, turn.user_message, turn.script)
    # Before the Latin is put in Cyrillic: "📎 day" went out as "📎 дай".
    answer.messages = [m for m in (without_card_text(m, turn.script) for m in answer.messages) if m]
    if turn.script == "ru":
        answer.messages = [re.sub(r"(?i)\bso['‘ʻ’`]m\b|\bсўм\b", "сум", m) for m in answer.messages]
    elif turn.script == "uz-cyrl":
        # "30 000 000 so'm", "12 000 AQSh dollari" copied in Latin from SERVICES
        # into a Cyrillic reply (live, 2026-12-14).
        answer.messages = [
            latin_slips_to_cyrillic(
                re.sub(
                    r"(?i)\bAQSh\s+dollari\b",
                    "АҚШ доллари",
                    re.sub(r"(?i)\bso['‘ʻ’`]m\b", "сўм", m),
                )
            )
            for m in answer.messages
        ]
    # "<Name>, qayerdansiz?": the rules' placeholder copied, not filled --
    # or filled and its brackets kept ("<Abdullox>, qayerdansiz?").
    answer.messages = [
        re.sub(
            r"<([A-ZА-ЯЁЎҚҒҲ][\w'‘ʻ’`-]*)>",
            lambda g: "" if g[1] in ("Name", "Ism") else g[1],
            re.sub(r"(^|[.!?]\s+)<(?:Name|Ism)>,?\s*(\w)", lambda g: g[1] + g[2].upper(), m),
        )
        for m in answer.messages
    ]
    answer.messages = [
        m for m in (without_card_text(tidy_cyrillic(m), turn.script) for m in answer.messages) if m
    ]
    right_address(answer, turn.profile, turn.script, turn.address)
    said_once(answer)
    if not turn.emergency:
        not_said_again(answer, turn.own, turn.user_message, turn.asked_again, turn.crossed)
        number_when_asked(answer, turn.user_message, turn.profile, turn.script)


async def _prices(provider: LLMProvider, turn: Turn, answer: Answer, raw: str) -> Answer | None:
    """5. A sum no service names: the model is asked once to correct it --
    the corrected answer goes through the text stage like the first one --
    then the bubbles still carrying it are not sent."""
    # Only the price list -- the doctor's cards -- gives sums. The rules
    # quote patients too ("20 millionga qilib bering"), and those sums were
    # let through as if the doctor had given them (2026-12-20).
    allowed = [load_profile(turn.profile)[1]]
    wrong = _price_problems(answer, allowed)
    if not wrong:
        return answer
    logger.warning("agent_price_corrected", extra={"sums": wrong})
    retry = parse(
        await ask_model(
            provider,
            turn.system,
            [
                *turn.conversation,
                ChatMessage(role="assistant", content=raw),
                ChatMessage(role="user", content=CORRECT_PRICE.format(sums=", ".join(wrong))),
            ],
        )
    )
    if retry is not None and not _price_problems(retry, allowed):
        _text(retry, turn)
        if retry.messages:
            return retry
    answer.messages = [
        m for m in answer.messages if not _price_problems(Answer(messages=[m]), allowed)
    ]
    return answer if answer.messages else None


async def _times(provider: LLMProvider, turn: Turn, answer: Answer, raw: str) -> Answer | None:
    """5b. A time offered or booked that the book does not have free: the
    model is asked once to correct it, then a bubble still offering one is
    not sent (app.services.agent.offered_times)."""
    wrong = wrong_times(answer, turn.now, turn.slots, turn.booked)
    if not wrong:
        return answer
    logger.warning("agent_time_corrected", extra={"times": wrong})
    retry = parse(
        await ask_model(
            provider,
            turn.system,
            [
                *turn.conversation,
                ChatMessage(role="assistant", content=raw),
                ChatMessage(
                    role="user",
                    content=CORRECT_TIME.format(
                        times=", ".join(wrong), free=free_for(wrong, turn.now, turn.slots)
                    ),
                ),
            ],
        )
    )
    if retry is not None:
        _text(retry, turn)
        services = load_profile(turn.profile)[1]
        if (
            retry.messages
            and not wrong_times(retry, turn.now, turn.slots, turn.booked)
            and not _price_problems(retry, [services])
        ):
            return retry
    drop_wrong_times(answer, turn.now, turn.slots, turn.booked)
    return answer if answer.messages else None


def _price_problems(answer: Answer, allowed: list[str]) -> list[str]:
    return price_problems(answer, allowed) + lone_both_sides_sums(answer)


def _safety(answer: Answer, turn: Turn) -> None:
    """7. The last word: an emergency gets the doctor's emergency line,
    whatever the model wrote and the stages before added; a complaint about
    the clinic goes to a person."""
    if turn.emergency and not any(EMERGENCY_SAID.search(m) for m in answer.messages):
        lines = emergency_lines(turn.profile)
        line = lines.get(turn.script or "uz-latn") or lines.get("uz-latn")
        if line:
            logger.warning("agent_emergency_net")
            answer.messages = [line]
            answer.cards = []
            answer.closing = None
            answer.handoff = True
    if COMPLAINT_ABOUT_US.search(turn.user_message) or NOBODY_CALLED.search(turn.user_message):
        answer.handoff = True


def _cards_and_payment(answer: Answer, turn: Turn) -> None:
    """6. The picture cards, the lead and the card number, in this order."""
    # A price said goes with its card: "30 000 000 so'm" in words, and the
    # prosthesis card under it -- the model forgot it a time in twenty.
    priced = card_prices(turn.profile)
    for _, value in price_guard.amounts(" ".join(answer.messages)):
        card = priced.get(int(value))
        if card is not None and card not in answer.cards:
            answer.cards.append(card)
    # An operation's card goes with a price: asked by the patient, or said in
    # the reply. "Varikotsele operatsiyasini qilasizlarmi?" gets no card.
    patient = [str(t["content"]) for t in turn.history if t.get("role") == "user"]
    price_asked = price_guard.asks_price(turn.user_message, patient[-1:]) or bool(
        price_guard.amounts(" ".join(answer.messages))
    )
    if not price_asked:
        answer.cards = [c for c in answer.cards if not c.startswith("op:")]
    # A lead only with a whole number: "+998 90 12" is asked again, not sent on.
    if answer.lead is not None:
        number = phone_check.read(answer.lead.get("phone", ""))
        if number is None or number.kind not in (phone_check.UZ, phone_check.FOREIGN):
            logger.warning("agent_lead_bad_number")
            answer.lead = None
    if turn.contact is not None and answer.lead is not None:
        answer.lead.pop("at", None)  # to be written to or rung, not booked
    if not cannot_pay([*patient, turn.user_message]):
        held_by_the_half(answer, turn.user_message, turn.script)
        no_booking_before_the_receipt(answer, turn.history, turn.user_message, turn.script)
    no_card_number_with_operation(answer, turn.user_message)
    no_card_number_to_a_complaint(answer, turn.user_message)
    card_only_with_a_booking(answer, turn.user_message)
    no_card_number_before_a_time(answer, turn.own, turn.user_message, turn.script)
    # A complaint comes first: its card number is gone already, and somebody
    # angry about their money is not invited to another consultation.
    complains = COMPLAINT_ABOUT_US.search(turn.user_message)
    if cannot_pay([*patient, turn.user_message]) and not complains:
        no_card_when_they_cannot_pay(answer, turn.script)
    else:
        with_card(answer, turn.profile, turn.own, turn.script, turn.user_message)
    known = {str(i.get("topic")) for i in turn.images}
    fresh = [c for c in dict.fromkeys(answer.cards) if c in known and c not in turn.cards_sent]
    answer.cards = fresh[:2]
    asked = price_guard.asks_price(turn.user_message, patient[-1:])
    close_after_price(answer, turn.profile, turn.own, turn.script, asked)
    both_sides_price(
        answer, turn.user_message, turn.script, asked, [*turn.own[-1:], *reversed(patient[-3:])]
    )


def render(
    answer: Answer,
    *,
    images: Sequence[Mapping[str, Any]],
    clinic_phone_numbers: str | None,
    patient_texts: Sequence[str] = (),
) -> str:
    """The answer as the rest of the system reads a reply: bubbles split by
    |||, the cards as [[IMAGE]] markers, the lead as [[CALLBACK]], a
    hand-over as [[DOCTOR]]."""
    # The patient's own number may be said back to them ("+998 93 ... ga
    # qo'ng'iroq qilamiz"); any other number that is not the clinic's goes.
    theirs = [n for t in patient_texts for n in phone_guard.allowed_numbers(t)]
    allowed = ", ".join(filter(None, [clinic_phone_numbers or "", *theirs]))
    text = f" {bubbles.MARKER} ".join(phone_guard.strip(m, allowed) for m in answer.messages)
    by_topic = {str(i.get("topic")): i for i in images}
    for topic in answer.cards:
        image = by_topic[topic]
        text += f" [[IMAGE:{image['url']}|{image.get('title', '')}]]"
    if answer.closing:
        # After the pictures when there are any, a bubble of its own either way.
        text += f" {answer.closing}" if answer.cards else f" {bubbles.MARKER} {answer.closing}"
    if answer.lead:
        lead = answer.lead
        note = (lead.get("note") or "AGENT").replace("|", "/").replace("]", ")")[:280]
        when = (lead.get("when") or "").replace("|", "/").replace("]", ")")[:90]
        if lead.get("at"):
            # The paid booking: the time goes in the appointment book. The
            # callback below stays as the fallback -- it is recorded only
            # when the booking could not be (app.workers.tasks).
            name = ((answer.known or {}).get("name") or "").replace("|", "/").replace("]", ")")
            visit = (answer.known or {}).get("visit")
            if visit in ("online", "clinic"):
                note = booking_notice.with_place(note, online=visit == "online")[:280]
            # An empty name would break the marker's shape; "bemor" is read
            # back as no name (app.services.booking.PLACEHOLDER_NAMES).
            text += f" [[BOOK:{lead['at']}|{name[:80].strip() or 'bemor'}|{lead['phone']}|{note}]]"
        text += (
            f" [[CALLBACK:{lead['phone']}|{note}|{when}]]"
            if when
            else (f" [[CALLBACK:{lead['phone']}|{note}]]")
        )
    if answer.handoff:
        text += " [[DOCTOR]]"
    return text.strip()
