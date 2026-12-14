"""The administrator as an agent: the model reads the whole conversation, the
doctor's rules and the clinic's services, and writes the reply itself.

The owner, 2026-11-21: the scripted flow (app.services.scripted_flow) answered
with fixed texts chosen by patterns, and every new way a patient wrote broke
it ("inplant narxi" got the consultation's price). Here the model decides
what to say -- in the doctor's order, from his rules -- and the code keeps
only the guards the model must never be trusted with:

- a sum of money no service names is never sent (asked once to correct it,
  then the sentence is dropped);
- a telephone number that is not the clinic's is never sent;
- a card is one the clinic has, sent once a conversation;
- a time offered is one the appointment book has free;
- the patient's paid booking or wish to be called is written down for the
  administrator ([[CALLBACK]]), and a hand-over flags the conversation.

A clinic uses it when its settings name an agent profile: the rules and the
services live as text in app/agent_profiles/<profile>/, which the doctor's
corrections change -- not the code.
"""

import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.rag.llm import ChatMessage, LLMProvider
from app.services import bubbles, language, phone_check, phone_guard, price_guard, promo_images
from app.services.doctor_template import to_cyrillic

logger = logging.getLogger(__name__)

PROFILES = Path(__file__).resolve().parents[1] / "agent_profiles"

_CONTRACT = """\

## HOW TO ANSWER
Think about where the conversation is (what the patient has told, what you asked,
what they want now), then answer with JSON only, no other text:
{
 "messages": ["first chat bubble", "second bubble"],
 "cards": [],
 "lead": null,
 "handoff": false
}
- "messages": 1-3 short messages, in the patient's language and alphabet. Never a sum,
  a phone number or a card number that SERVICES and the rules do not give.
- "cards": the picture cards to send with this reply, by id: "day", "evening", "sport",
  "op:falloprotez", "op:falloprotez-uch", "op:varikosele", "op:gidrotsele",
  "op:skrotoplastika", "op:ligamentotomiya", "op:kompleks", "op:micro-tese",
  "op:denervatsiya". Only when the rules say so (an operation's price asked; the
  consultation price after the time is agreed or when asked). A card already sent
  (CARDS SENT below) is not sent again: say the price in digits without it.
- "lead": when the administrator must act, else null:
  {"phone": "<the patient's number as they wrote it>",
   "note": "<for the administrator, in Uzbek: what was agreed, e.g. ONLAYN
   KONSULTATSIYA ertaga 09:00, 50% to'landi, chekni tekshiring - ereksiya 2 yil>",
   "when": "<the agreed time or when to call>"}.
  Give it when the patient sent their number after paying, asks to be called,
  hesitates and leaves a number, or for the free prosthesis phone talk. Only with a
  real number the patient wrote.
- "known": what the patient has told in the WHOLE conversation so far, this message included:
  {"name": "<the name they gave>" or null,
   "place": "<where they are, as they said it (Jizzax, chet el, Toshkent...)>" or null,
   "visit": "clinic" or "online" or null (what THEY chose)}.
- "handoff": true only when a person must take over now (an angry patient, a
  complaint about the clinic, a question the rules cannot answer). A lead is not a
  hand-over: false then.
"""

# "o'ttiz million so'm", "тўрт миллион беш юз минг": a sum in words, which the
# digit check cannot read -- written out by the model to get past it.
_SUM_IN_WORDS = re.compile(
    r"\b(?:bir|ikki|uch|to['‘ʻ’`]?rt|besh|olti|yetti|sakkiz|to['‘ʻ’`]?qqiz|o['‘ʻ’`]?n|yigirma|o['‘ʻ’`]?ttiz|"
    r"qirq|ellik|oltmish|yetmish|sakson|to['‘ʻ’`]?qson|yuz|бир|икки|уч|тўрт|беш|олти|етти|саккиз|тўққиз|ўн|"
    r"йигирма|ўттиз|қирқ|эллик|олтмиш|етмиш|саксон|тўқсон|юз|один|два|три|четыре|пять|шесть|семь|восемь|"
    r"девять|десять|двадцать|тридцать)\w*\s+(?:million|миллион|mln|млн|ming|минг|тысяч)",
    re.IGNORECASE,
)

_CORRECT_PRICE = (
    "Your last answer wrote a sum no service gives: {sums}. Write the answer again, same JSON, "
    "using only the prices in SERVICES, in digits (or no sum at all). Keep the cards and the lead."
)


@dataclass
class Answer:
    messages: list[str] = field(default_factory=list)
    cards: list[str] = field(default_factory=list)
    lead: dict[str, str] | None = None
    handoff: bool = False
    # What the model says the patient has told: {"place": ..., "visit": ...};
    # None when the model did not say.
    known: dict[str, str | None] | None = None


@lru_cache
def load_profile(name: str) -> tuple[str, str]:
    """The profile's rules and services, as written."""
    folder = PROFILES / name
    return (folder / "rules.md").read_text(), (folder / "services.md").read_text()


def profile_of(settings: Mapping[str, Any] | None) -> str | None:
    """The agent profile a clinic's settings name, if it exists."""
    name = str((settings or {}).get("agent_profile") or "").strip()
    if not name or not re.fullmatch(r"[a-z0-9_-]+", name) or not (PROFILES / name).is_dir():
        return None
    return name


def sent_cards(images: Sequence[Mapping[str, Any]], own_turns: Sequence[str]) -> list[str]:
    """The cards this conversation already carried, by id."""
    return [
        str(image.get("topic"))
        for image in images
        if any(promo_images.sent_line(str(image.get("title", ""))) in turn for turn in own_turns)
    ]


def _book(slots: Sequence[datetime], now_local: datetime) -> str:
    """The free times, day by day, as the prompt shows them."""
    lines = [f"Right now: {now_local:%A %Y-%m-%d %H:%M} (Tashkent)."]
    if not slots:
        lines.append("Nothing is free in the coming week — offer to take their number for a call.")
        return "\n".join(lines)
    by_day: dict[str, list[str]] = {}
    for slot in slots:
        days = (slot.date() - now_local.date()).days
        label = {0: "TODAY (bugun)", 1: "TOMORROW (ertaga)"}.get(days, f"{slot:%A %Y-%m-%d}")
        by_day.setdefault(label, []).append(f"{slot:%H:%M}")
    if (slots[0].date() - now_local.date()).days > 0:
        lines.append("Today is full (bugungi joylar to'lgan).")
    lines += [f"- {day}: {', '.join(times[:8])}" for day, times in list(by_day.items())[:4]]
    return "\n".join(lines)


def system_prompt(
    profile: str,
    *,
    now_local: datetime,
    slots: Sequence[datetime],
    cards_sent: Sequence[str],
) -> str:
    rules, services = load_profile(profile)
    state = (
        "\n\n## THE APPOINTMENT BOOK (consultation times; only these exist)\n"
        + _book(slots, now_local)
        + "\n\n## CARDS SENT in this conversation\n"
        + (", ".join(cards_sent) if cards_sent else "none")
    )
    return f"{rules}\n\n{services}{state}\n{_CONTRACT}"


def parse(raw: str) -> Answer | None:
    """The model's JSON as an Answer; None if it is not usable."""
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    messages = [str(m).strip() for m in data.get("messages") or [] if str(m).strip()]
    if not messages:
        return None
    cards = [str(c).strip() for c in data.get("cards") or [] if isinstance(c, str)]
    lead = data.get("lead")
    if isinstance(lead, dict) and str(lead.get("phone") or "").strip():
        lead = {k: str(lead.get(k) or "").strip() for k in ("phone", "note", "when")}
    else:
        lead = None
    known = data.get("known")
    if isinstance(known, dict):
        known = {
            k: (str(known.get(k)).strip() or None) if known.get(k) not in (None, "null") else None
            for k in ("name", "place", "visit")
        }
    else:
        known = None
    return Answer(
        messages=messages[:3],
        cards=cards,
        lead=lead,
        handoff=data.get("handoff") is True,
        known=known,
    )


async def _ask(provider: LLMProvider, system: str, conversation: list[ChatMessage]) -> str:
    """The model's answer, held to JSON where the provider can."""
    as_json = getattr(provider, "generate_json", None)
    if as_json is not None:
        return str(await as_json(system, conversation))
    return await provider.generate(system, conversation)


_SCRIPT_NAMES = {
    "uz-latn": "Uzbek in LATIN letters",
    "uz-cyrl": "Uzbek in CYRILLIC letters (ўқғҳ) -- not Russian",
    "ru": "Russian",
}


# "**op:falloprotez — Penile prosthesis …: 30 000 000 so'm**": which card a
# sum belongs to, read from the services text itself.
# Signs that cannot wait: two of them, or one of the gravest. The model is
# told what to say; this is the net under it -- an emergency is never left to
# a weak answer (a local model once echoed the patient's own words back).
_ALARM = re.compile(
    r"birdan|qattiq\s*og['‘ʻ’`]?ri|kuchli\s*og['‘ʻ’`]?ri|shishib|shishdi|qon\s*ket|siya\s*olma|"
    r"siyolma|isitma|harorat|chidab\s*bo['‘ʻ’`]?lma|"
    r"бирдан|қаттиқ\s*оғри|кучли\s*оғри|шишди|шишиб|қон\s*кет|сия\s*олма|иситма|ҳарорат|"
    r"внезапн|сильн\w*\s*бол|кровотеч|не\s*могу\s*помочит|температур|опух",
    re.IGNORECASE,
)
_GRAVE = re.compile(
    r"qon\s*ket|siya\s*olma|siyolma|қон\s*кет|сия\s*олма|кровотеч|не\s*могу\s*помочит",
    re.IGNORECASE,
)
_EMERGENCY_SAID = re.compile(
    r"kechiktirib\s+bo['‘ʻ’`]?lmaydigan|кечиктириб\s+бўлмайдиган|откладывать|неотложн|bugunoq|бугуноқ",
    re.IGNORECASE,
)


# "Pulimni qaytaring", "aldadinglar", "верните деньги": a complaint about the
# clinic -- a person takes it, whatever the model thought.
_COMPLAINT_ABOUT_US = re.compile(
    r"pul\w*\s+qaytar|aldad|aldov|firibgar|shikoyat\s+qil(aman|amiz)|sudga|"
    r"пул\w*\s+қайтар|пул\w*\s+кайтар|алдад|фирибгар|"
    r"верните\s+деньг|обман|мошенни|жалоб|в\s+суд|развод\w*|кидал\w*|лохотрон"
    r"|aldamchi|алдамчи|алдов",
    re.IGNORECASE,
)


def is_emergency(message: str) -> bool:
    alarms = {m.group(0).lower() for m in _ALARM.finditer(message)}
    return bool(_GRAVE.search(message)) or len(alarms) >= 2


@lru_cache
def emergency_lines(profile: str) -> dict[str, str]:
    path = PROFILES / profile / "emergency.json"
    return json.loads(path.read_text()) if path.is_file() else {}


# A word with Latin letters slipped into Cyrillic ("Oldин").
_MIXED_WORD = re.compile(
    r"\b\w*[a-zA-Z]\w*[а-яёўқғҳА-ЯЁЎҚҒҲ]\w*\b|\b\w*[а-яёўқғҳА-ЯЁЎҚҒҲ]\w*[a-zA-Z]\w*\b"
)


def _tidy_cyrillic(text: str) -> str:
    """Mixed-alphabet words made Cyrillic, and the model's habitual slips:
    the introduction ("администраторииман", "администратори ман") and
    "-tsiya" letter by letter ("консультатсия", "консултация")."""
    text = _MIXED_WORD.sub(lambda m: to_cyrillic(m.group(0)), text)
    text = re.sub(r"(?<=[а-яўқғҳ])тсия", "ция", text)
    text = re.sub(r"(?i)\b(конс)ултац", r"\1ультац", text)
    # Live 2026-12-14: the patient's "импилант" echoed back, "қаердандсиз".
    text = re.sub(r"(?i)\b(и)мпилант", r"\1мплант", text)
    text = re.sub(r"(?i)\b(қаерда)ндсиз\b", r"\1нсиз", text)
    return re.sub(r"администратор+(?:и+\s*|\s+)?ман\b", "администраториман", text)


# The model writing the card into the text ("📎 op:denervatsiya"): the card
# goes as a picture, its id or caption never as words.
_CARD_IN_TEXT = re.compile(r"(?m)^[ \t]*📎.*$|\bop:[\w-]+")


def _without_card_text(message: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _CARD_IN_TEXT.sub("", message)).strip()


_CARD_NUMBER = re.compile(r"\b\d{4} ?\d{4} ?\d{4} ?\d{4}\b")
_ASKS_RECEIPT = re.compile(r"(?i)\bchek(?!l)|\bчек(?!л)")
_CARD_LINE = {
    "uz-latn": "To'lov uchun karta: {card}",
    "uz-cyrl": "Тўлов учун карта: {card}",
    "ru": "Карта для оплаты: {card}",
}
# A booking with the time and the price but no word of how to pay (2026-12-09,
# T7: "20:00 ga yozib qo'yishim mumkin" + the price, and nothing after).
_CARD_AND_RECEIPT = {
    "uz-latn": "To'lov uchun karta: {card}. To'lab, chek rasmini va telefon raqamingizni"
    " yuborsangiz, sizni yozib qo'yaman.",
    "uz-cyrl": "Тўлов учун карта: {card}. Тўлаб, чек расмини ва телефон рақамингизни"
    " юборсангиз, сизни ёзиб қўяман.",
    "ru": "Карта для оплаты: {card}. После оплаты пришлите фото чека и ваш номер телефона —"
    " я вас запишу.",
}


@lru_cache
def payment_card(profile: str) -> str | None:
    """The clinic's card as the rules give it: "9860 ... (Name)"."""
    found = re.search(r"karta: (\d{4} \d{4} \d{4} \d{4}(?: \([^)]+\))?)", load_profile(profile)[0])
    return found.group(1) if found else None


# The introduction in the rules, per alphabet: "Men doktor ... ismim D."
_INTRO_IN_RULES = {
    "uz-latn": r"Men doktor [^\"]+?ismim \w+\.",
    "uz-cyrl": r"Мен доктор [^\"]+?исмим \w+\.",
    "ru": r"Я администратор [^\"]+?зовут \w+\.",
}
_INTRODUCED = re.compile(r"(?i)administratoriman|администраториман|я администратор")
_GREETS = re.compile(r"(?i)\b(?:assalom|salom|ассалом|салом|здравств|привет)")
_GREETING = {
    "uz-latn": ("Va alaykum assalom.", "Assalomu alaykum."),
    "uz-cyrl": ("Ва алайкум ассалом.", "Ассалому алайкум."),
    "ru": ("Здравствуйте.", "Здравствуйте."),
}
# Spelled the many ways people (and the model) write it: "Ва алейкум
# ассалом" went unrecognised and got a second greeting in front (2026-12-09).
_SAID_GREETING = re.compile(
    r"(?i)^\s*(?:va\s+a?l[ae]y?[ck]um\s+as+alom|as+alomu?\s+a?l[ae]y?[ck]um"
    r"|ва\s+ал[аеэ]й?кум\s+ас+алом|ас+алому?\s+ал[аеэ]й?кум|здравствуйте"
    # "Salom." back to "Salom" (2026-12-09, T9: "Va alaykum assalom. Salom. Men …").
    r"|salom\b|салом\b|привет\b|добрый\s+(?:день|вечер))[^.!?]*[.!?]\s*"
)


@lru_cache
def introduction(profile: str, script: str) -> str | None:
    found = re.search(_INTRO_IN_RULES[script], load_profile(profile)[0])
    return re.sub(r"\s+", " ", found.group(0)) if found else None


def _with_introduction(
    answer: "Answer", profile: str, user_message: str, script: str | None
) -> None:
    """The first reply of a conversation introduces the administrator, the
    patient greeted or not (2026-11-27: "Кабулга кемокчийдм" and no
    introduction). Put in when the model left it out."""
    alphabet = script if script in _INTRO_IN_RULES else "uz-latn"
    hello = _GREETING[alphabet][0 if _GREETS.search(user_message) else 1]
    if any(_INTRODUCED.search(m) for m in answer.messages):
        # Introduced, but with no greeting, or the wrong one: "Assalomu
        # alaykum" back to a patient who greeted (2026-12-06) -- the reply to a
        # greeting is "Va alaykum assalom".
        first = answer.messages[0]
        said = _SAID_GREETING.match(first)
        if _INTRODUCED.search(first) and not said:
            answer.messages[0] = f"{hello} {first}"
        elif said and said.group(0).strip() != hello:
            answer.messages[0] = f"{hello} {first[said.end():].strip()}"
        return
    intro = introduction(profile, alphabet)
    if intro is None:
        return
    first = answer.messages[0] if answer.messages else ""
    greeted = _SAID_GREETING.match(first)
    if greeted:
        rest = first[greeted.end() :].strip()
        answer.messages[0:1] = [f"{greeted.group(0).strip()} {intro}", *([rest] if rest else [])]
    else:
        answer.messages.insert(0, f"{hello} {intro}")


# Half an introduction: "Ва алайкум ассалом. Исмим D." (2026-12-07, the
# doctor: "мен доктор Султонбекнинг администраториман" was left out).
_HALF_INTRO = re.compile(r"(?i)(?<!, )\b(?:ismim|исмим|меня зовут) D\b\.?")


def _complete_introduction(answer: "Answer", profile: str) -> None:
    """ "Ismim D." alone is the introduction cut in half: the whole sentence
    of the rules goes in its place, in that bubble's alphabet."""
    for i, message in enumerate(answer.messages):
        if not _HALF_INTRO.search(message) or _INTRODUCED.search(message):
            continue
        alphabet = language.clear_script(message) or "uz-latn"
        intro = introduction(profile, alphabet if alphabet in _INTRO_IN_RULES else "uz-latn")
        if intro is not None:
            found = _HALF_INTRO.search(message)
            assert found is not None
            answer.messages[i] = message[: found.start()] + intro + message[found.end() :]


# Step 6, "Bunday holatlar doktorda davolanadi, qabulda doktor hammasini
# batafsil tushuntiradi": after the name and the place, never as the answer
# to the complaint (2026-12-08, the doctor: "birdan qabul haqida gap ochib
# yubormaslik kerak").
_REASSURE = re.compile(
    r"(?i)(?:bunday|бундай) (?:holat|ҳолат|холат)\w* (?:doktorda|докторда)"
    r"|(?:qabulda|қабулда) doktor hammasini|қабулда доктор ҳаммасини"
)


def _drop_early_reassurance(answer: "Answer") -> None:
    if answer.known is None or answer.known.get("place"):
        return
    kept = []
    for message in answer.messages:
        sentences = re.split(r"(?<=[.!?])\s+", message)
        if not any(_REASSURE.search(x) for x in sentences):
            kept.append(message)
            continue
        rest = [x for x in sentences if not _REASSURE.search(x)]
        # "Tushunarli." left alone is nothing to send.
        if rest and not all(
            re.fullmatch(r"(?i)\W*(?:tushunarli|тушунарли|понятно)\W*", x) for x in rest
        ):
            kept.append(" ".join(rest))
    if kept:
        answer.messages = kept


# "To'lov qildingizmi?" / "chekni yuborasizmi?" -- after the card was given,
# asked again with every new question (2026-12-08, the doctor: patients leave).
_ASKS_PAYMENT = re.compile(
    r"(?i)to.lov qildingizmi|тўлов қилдингизми|to.lov qilgach|тўлов қилгач|оплатили"
    r"|\bchek\w*[^.!?]{0,50}yubor|\bчек\w*[^.!?]{0,50}юбор|\bчек[^.!?]{0,30}отправ"
)
_DONE = re.compile(
    r"(?i)^\W*(?:rahmat|raxmat|раҳмат|рахмат|спасибо|tushunarli|тушунарли|понятно|bo.ldi|бўлди|булди"
    r"|xo.p|хо.?п|ok|ок|okay|mayli|майли|yaxshi|яхши|ладно|хорошо)\W*$"
)
_ABOUT_PAYMENT = re.compile(r"(?i)to.la|тўла|тула|chek|чек|karta|карта|оплат|перев|pul o.tkaz")


def _drop_payment_nag(answer: "Answer", own: Sequence[str], user_message: str) -> None:
    """After the card: whatever else the patient writes is answered without
    the payment asked again each time. The reminder is for when they are done
    ("rahmat", "xo'p", an emoji)."""
    if not any(_CARD_NUMBER.search(t) for t in own) or _ABOUT_PAYMENT.search(user_message):
        return
    earlier = {t.group(0) for turn in own for t in _A_TIME.finditer(turn)}
    new_time = {t.group(0) for m in answer.messages for t in _A_TIME.finditer(m)} - earlier
    if answer.lead is not None or new_time:
        return  # a new time or the booking itself: its card and receipt stay
    if _DONE.match(user_message) or not re.search(r"\w", user_message):
        return
    kept = []
    for message in answer.messages:
        if _CARD_NUMBER.search(message) and not _ASKS_PAYMENT.search(message):
            continue  # the card line alone, with the payment ask gone
        sentences = re.split(r"(?<=[.!?])\s+", message)
        rest = " ".join(x for x in sentences if not _ASKS_PAYMENT.search(x)).strip()
        if rest and not _CARD_NUMBER.search(rest):
            kept.append(rest)
    if kept:
        answer.messages = kept


def _no_card_number_with_operation(answer: "Answer", user_message: str) -> None:
    """The payment card goes with a consultation booking only: no operation
    is prepaid or booked here (2026-12-09: "Микротезе нечпул" got the price
    and "Карта: 9860 …"). Kept when the patient asks how to pay, or the reply
    books a time."""
    if not any(c.startswith("op:") for c in answer.cards):
        return
    text = " ".join(answer.messages)
    if _ABOUT_PAYMENT.search(user_message) or answer.lead is not None or _A_TIME.search(text):
        return
    _strip_card_numbers(answer)


def _card_only_with_a_booking(answer: "Answer", user_message: str) -> None:
    """The card number goes with a booking -- a time, a lead, the receipt asked
    for -- or to a patient who asks how to pay. 2026-12-09: "konsultatsiya
    narxi qancha?" got the price and the card at once, before any complaint."""
    text = " ".join(answer.messages)
    if not _CARD_NUMBER.search(text):
        return
    if (
        _ABOUT_PAYMENT.search(user_message)
        or answer.lead is not None
        or _A_TIME.search(text)
        or _ASKS_RECEIPT.search(text)
    ):
        return
    _strip_card_numbers(answer)


def _strip_card_numbers(answer: "Answer") -> None:
    """The sentences and lines with a card number taken out; messages
    without one are kept as they are."""
    kept = []
    for message in answer.messages:
        if not _CARD_NUMBER.search(message):
            kept.append(message)
            continue
        lines = [
            " ".join(x for x in re.split(r"(?<=[.!?])\s+", line) if not _CARD_NUMBER.search(x))
            for line in message.split("\n")
        ]
        rest = "\n".join(x for x in lines if x.strip()).strip()
        if rest:
            kept.append(rest)
    answer.messages = kept or answer.messages


# "To'ladim" -- the patient says they have paid: the receipt and the booked
# time are asked for, not the card again. 2026-12-09: "фирибгарсизлар, пул
# тўладим ... пулимни қайтаринглар!" was answered with the card number.
_SAYS_PAID = re.compile(
    r"(?i)to.la(?:dim|b qo.ydim|gan(?:man|im))|pul\w* (?:tashladim|o.tkazdim)"
    r"|тўла(?:дим|б қўйдим|ганман|ганим)|тула(?:дим|ганман)|пул\w* (?:ташладим|ўтказдим)"
    r"|оплатил|перевел|перевёл"
)
_ASKS_FOR_CARD = re.compile(r"(?i)karta|карта|qayerga|қаерга|куда|rekvizit|реквизит")


def _no_card_for(user_message: str) -> bool:
    """A complaint about us, or "I have paid": no card number in the reply."""
    return bool(
        _COMPLAINT_ABOUT_US.search(user_message)
        or (_SAYS_PAID.search(user_message) and not _ASKS_FOR_CARD.search(user_message))
    )


def _no_card_number_to_a_complaint(answer: "Answer", user_message: str) -> None:
    if _no_card_for(user_message):
        _strip_card_numbers(answer)


def _with_card(
    answer: "Answer",
    profile: str,
    own: Sequence[str],
    script: str | None,
    user_message: str = "",
) -> None:
    """A receipt asked for with no card to pay to: the card line is put in.
    2026-11-22: the second booking said "to'lab, chek yuboring" without the
    card, and the receipt that came was taken for a result. Not when the
    receipt is asked for to check a payment made or complained about."""
    card = payment_card(profile)
    if card is None or _no_card_for(user_message):
        return
    text = " ".join(answer.messages)
    if _CARD_NUMBER.search(text) or any(_CARD_NUMBER.search(m) for m in own[-3:]):
        return
    timed = bool(_A_TIME.search(text))
    priced_reply = bool(price_guard.amounts(text))
    if not _ASKS_RECEIPT.search(text):
        if timed and priced_reply and _PROMISES_BOOKING.search(text):
            wording = _CARD_AND_RECEIPT.get(script or "uz-latn", _CARD_AND_RECEIPT["uz-latn"])
            answer.messages.append(wording.format(card=card))
        return
    # A receipt asked for to check something, with no booking in the reply
    # and no word of paying from the patient, is not a payment (2026-12-09:
    # "это развод?" got "пришлите чек" and the card).
    if not (timed or priced_reply or _ABOUT_PAYMENT.search(user_message)):
        return
    line = _CARD_LINE.get(script or "uz-latn", _CARD_LINE["uz-latn"]).format(card=card)
    # After the price, before the receipt is asked for when that is its own
    # message; after the message that asks for it otherwise.
    at = next(i for i, m in enumerate(answer.messages) if _ASKS_RECEIPT.search(m))
    priced = bool(price_guard.amounts(answer.messages[at]))
    answer.messages.insert(at + 1 if priced else at, line)


def _same(a: str, b: str) -> bool:
    return re.sub(r"\W+", " ", a).strip().lower() == re.sub(r"\W+", " ", b).strip().lower()


def _repeats(answer: "Answer", own: Sequence[str], asked_again: bool = False) -> bool:
    """The whole reply word for word the bot's last one: stuck in a loop --
    unless the patient asked the very same thing again."""
    if not own or asked_again:
        return False
    last = promo_images.MARKER.sub("", own[-1]).split("📎")[0]
    return _same(" ".join(answer.messages), last)


# The intake questions: once answered, never asked again in the conversation
# (2026-11-24, the doctor: "yana savolim bor" after the card, and the name
# Ayub had given ten minutes before was asked again).
_INTAKE = {
    "name": re.compile(r"(?i)ismingiz|исмингиз|как вас зовут|ваше имя"),
    "place": re.compile(
        r"(?i)qayerdansiz|qayerliksiz|qaysi (?:shahar|viloyat)dan|qayerda yashaysiz"
        r"|қаердансиз|қаерликсиз|қайси (?:шаҳар|вилоят)дан|қаерда яшайсиз|откуда вы|где вы живёте"
    ),
    "since": re.compile(
        r"(?i)qachondan beri|qancha vaqtdan beri|қачондан бери|қанча вақтдан бери|как давно"
    ),
    "treated": re.compile(
        r"(?i)davolanganmisiz|ko.rsatganmisiz|ko.ringanmisiz|даволанганмисиз|кўрсатганмисиз"
        r"|кўринганмисиз|лечились"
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
    done = _answered(history) | _skipped(history, user_message) | _told(history, user_message)
    return [k for k in _INTAKE if k in done and _INTAKE[k].search(said)]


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
            found += [(k, later) for k, p in _INTAKE.items() if p.search(str(turn["content"]))]
    return found


def _answered(history: Sequence[ChatMessage] | None) -> set[str]:
    """The intake questions the bot asked and the patient answered."""
    answered = set()
    for key, later in _asks(history):
        looks = _LOOKS_ANSWERED.get(key)
        if looks is None or any(looks.search(t) for t in later):
            answered.add(key)
    return answered


def _skipped(history: Sequence[ChatMessage] | None, user_message: str = "") -> set[str]:
    """Asked twice, answered neither time -- the message being answered now
    counts as the reply to the second ask: not asked a third time, the
    conversation goes on without it (2026-12-09: the age asked four times
    running, the patient never brought to the clinic invitation)."""
    turns = [*(history or []), ChatMessage(role="user", content=user_message)]
    counts: dict[str, int] = {}
    for key, _ in _asks(turns):
        counts[key] = counts.get(key, 0) + 1
    return {k for k, n in counts.items() if n >= 2} - _answered(turns)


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


def _told(history: Sequence[ChatMessage] | None, user_message: str) -> set[str]:
    """Intake steps the patient told without being asked."""
    said = [str(t["content"]) for t in (history or []) if t.get("role") == "user"]
    said.append(user_message)
    return {k for k, p in _TOLD.items() if any(p.search(t) for t in said)}


# The anamnesis in the doctor's order, then name and place (rules, steps 3-5).
_STEPS = ("age", "since", "treated", "name", "place")
_STEP_ASKED = {
    "age": "their age (step 3a)",
    "since": "how long it has been (step 3b)",
    "treated": "whether they were treated before (step 3c)",
    "name": "their name (step 4 -- with the possible causes first, once, if not told yet)",
    "place": "where they are from (step 5)",
}
# The doctor's own wording of each step, for the last resort below.
_STEP_QUESTION = {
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


def _next_step(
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
    done = _answered(history) | _skipped(history, user_message) | _told(history, user_message)
    done |= {k for k in ("name", "place") if known.get(k)}
    return next((k for k in _STEPS[max(asked) :] if k not in done), None)


def _drop_questions(message: str, keys: Sequence[str]) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", message)
    kept = [x for x in sentences if not any(_INTAKE[k].search(x) for k in keys)]
    return " ".join(kept).strip()


# A time offered or booked ("ertaga 09:00 da") -- not a range like the
# working hours "09:00–16:00", which may be told at any step.
_A_TIME = re.compile(r"(?<![–-])(?<![–-] )\b(?:[01]?\d|2[0-3])[:.][0-5]\d\b(?! ?[–-])")
# The offer, step 7a: the clinic invitation ("Doktor ko'rigiga klinikaga
# kelishingizni tavsiya qilamiz… Kela olasizmi?") -- an offer whether or not
# it ends in a question (2026-12-06: said before the place, the place asked
# in the next bubble).
_INVITE = re.compile(
    r"(?i)klinika\w*ga kel|ko.rig[ia]ga kel|ko.rikka kel|kela olasizmi"
    r"|клиника\w*га кел|кўриги?га кел|кўрикка кел|кела оласизми|в клинику|на осмотр"
)
# Step 7b and online: an offer when asked as a question -- an answer to the
# patient's own "onlayn bormi?" is not.
_OFFER_Q = re.compile(
    r"(?i)onlayn maslahat|video qo.ng.iroq|kunduzgi .*kechki"
    r"|онлайн маслаҳат|видео қўнғироқ|кундузги .*кечки|онлайн[- ]консультац|дневн.*вечерн"
)


def _times(text: str) -> set[str]:
    return {f"{int(h):02d}:{m}" for h, m in re.findall(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", text)}


def _too_early(answer: "Answer", user_message: str = "") -> list[str]:
    """The steps still missing for what the reply moves on to -- the order is
    the doctor's: name and place before the offer (clinic or online), and the
    patient's own choice before a time (2026-11-25: "qachon kelsam bo'ladi?";
    2026-11-27: a parent's question and straight to "klinikaga kelasizmi")."""
    if answer.known is None or answer.lead is not None:
        return []
    # "Bugun 20:00 da borsam bo'ladimi?" -- "20:00 da klinika ishlamaydi" answers
    # the patient's own time, it offers none (2026-12-09: the answer was cut
    # and the question left unanswered).
    theirs = _times(user_message)
    if any(_times(t.group(0)) - theirs for m in answer.messages for t in _A_TIME.finditer(m)):
        need: tuple[str, ...] = ("name", "place", "visit")
    elif any(_INVITE.search(m) or (_OFFER_Q.search(m) and "?" in m) for m in answer.messages):
        need = ("name", "place")
    else:
        return []
    return [k for k in need if not answer.known.get(k)]


def _said_before(answer: "Answer", own: Sequence[str]) -> list[str]:
    """Bubbles of the answer the bot already sent word for word earlier in
    the conversation (2026-11-25: the testosterone line three times running)."""
    earlier = [
        b
        for turn in own
        for b in re.split(r"\n\s*\n|\s*\|\|\|\s*", promo_images.MARKER.sub("", turn))
        if len(b.strip()) > 25 and "📎" not in b and not _CARD_NUMBER.search(b)
    ]
    return [m for m in answer.messages if any(_same(m, b) for b in earlier)]


# "Хоп, ёзиб қўяман." and nothing else: a promise with no next step.
_PROMISES_BOOKING = re.compile(r"(?i)yozib qo.y|ёзиб қў[йя]|запиш")


def _stalls(answer: "Answer") -> bool:
    """The reply promises to book and asks nothing, gives no time, no card,
    no lead (2026-11-27, med.uz.ai: "ёзиб қўяман" twice, the conversation
    stood still)."""
    text = " ".join(answer.messages)
    return bool(
        _PROMISES_BOOKING.search(text)
        and "?" not in text
        and answer.lead is None
        and not _A_TIME.search(text)
        and not _CARD_NUMBER.search(text)
        and not answer.cards
    )


_STEP = {
    "name": "their name (step 4)",
    "place": "where they are from (step 5)",
    "visit": "whether they will come to the clinic (step 7a: invite them; online only if they ask)",
}


def _step_problems(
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
    asked = _asked_again(answer, history, user_message)
    told = [k for k in asked if k in _answered(history)]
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
    missing = [] if no_times else _too_early(answer, user_message)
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
    said = [] if asked_again else _said_before(answer, own)
    if said and len(said) == len(answer.messages):
        found["said_before"] = (
            "It only repeats what you already wrote earlier. Do not say it again: take the"
            " patient's new message as their answer and go on to the next step."
        )
    return found  # a part repeated is only cut out (below), no retry


def _cut(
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
    asked = _asked_again(answer, history, user_message)
    if asked:
        answer.messages = [m for m in (_drop_questions(m, asked) for m in answer.messages) if m]
    if not no_times and "visit" in _too_early(answer, user_message):
        untimed = [m for m in answer.messages if not _A_TIME.search(m)]
        answer.messages = untimed or answer.messages
    said = [] if asked_again else _said_before(answer, own)
    if said and len(said) < len(answer.messages):
        answer.messages = [m for m in answer.messages if m not in said]


_ACKNOWLEDGED = re.compile(r"(?i)^\s*(?:tushunarli|тушунарли|понятно)\s*[.,!]?\s*")


_ACKNOWLEDGED_INSIDE = re.compile(r"(?i)(?<=[.!?])\s+(?:tushunarli|тушунарли|понятно)\s*[.!]\s*")


def _one_acknowledgement(answer: "Answer") -> None:
    """ "Tushunarli." once per reply, and only where a bubble begins: the
    causes and the reassurance each began with it, two bubbles running
    (2026-12-09, T26); "… yozib qo'yishim mumkin. Tushunarli. Bunday …" (N21)."""
    answer.messages = [_ACKNOWLEDGED_INSIDE.sub(" ", m).strip() for m in answer.messages]
    seen = False
    for i, message in enumerate(answer.messages):
        found = _ACKNOWLEDGED.match(message)
        if found and seen:
            rest = message[found.end() :].strip()
            answer.messages[i] = rest[:1].upper() + rest[1:] if rest else ""
        seen = seen or bool(found)
    answer.messages = [m for m in answer.messages if m]


_BOOKED_ONLINE = re.compile(r"(?i)onlayn konsultatsiyaga yozib|онлайн консультацияга ёзиб")
_BOOKS_CLINIC = re.compile(r"(?i)klinikaga qabulga (?=yozib)|клиникага қабулга (?=ёзиб)")
_WANTS_CLINIC = re.compile(
    r"(?i)klinika|клиника|kelaman|келаман|kelsam|келсам|boraman|бораман|borsam|борсам"
)


def _same_kind_of_visit(
    answer: "Answer", history: Sequence[ChatMessage] | None, user_message: str
) -> None:
    """A new time for the same online consultation stays online: 2026-12-09,
    T8: booked online at 20:00, "qimmat, kunduzi?" -- "ertaga 10:00 ga
    klinikaga qabulga yozib qo'yishim mumkin", to a patient in Gulistan."""
    if not any(_BOOKS_CLINIC.search(m) for m in answer.messages):
        return
    turns = list(history or [])
    last = next(
        (
            i
            for i in range(len(turns) - 1, -1, -1)
            if turns[i].get("role") == "assistant"
            and (
                _BOOKED_ONLINE.search(str(turns[i]["content"]))
                or _BOOKS_CLINIC.search(str(turns[i]["content"]))
            )
        ),
        None,
    )
    if last is None or not _BOOKED_ONLINE.search(str(turns[last]["content"])):
        return
    since = [str(t["content"]) for t in turns[last + 1 :] if t.get("role") == "user"]
    if any(_WANTS_CLINIC.search(t) for t in [*since, user_message]):
        return
    answer.messages = [
        _BOOKS_CLINIC.sub(
            lambda found: (
                "онлайн консультацияга "
                if found.group(0).startswith("к")
                else "onlayn konsultatsiyaga "
            ),
            m,
        )
        for m in answer.messages
    ]


# "… klinikaga qabulga yozishim mumkin." -- the booking said as a fact; the
# card line's "sizni … yozib qo'yaman" is not one.
_BOOKING_SENTENCE = re.compile(
    r"(?i)(?:qabul|konsultatsiya|клиника|klinika|қабул|консультация|приём|консультацию)\w*"
    r"\s+(?:yoz|ёз|запис)"
)


def _one_booking_promise(answer: "Answer") -> None:
    """The time booked said once per reply: "Ha, ertaga 10:00 ga klinikaga
    qabulga yozishim mumkin. …" and "Yaxshi, ertaga 10:00 ga klinikaga qabulga
    yozib qo'yishim mumkin. …" in two bubbles running (2026-12-09, N21). The
    last one, which goes with the price, is kept."""
    said = [
        (i, j, sentence)
        for i, message in enumerate(answer.messages)
        for j, sentence in enumerate(re.split(r"(?<=[.!?])\s+", message))
        if _BOOKING_SENTENCE.search(sentence) and _A_TIME.search(sentence)
    ]
    drop = {
        (i, j)
        for n, (i, j, sentence) in enumerate(said)
        if any(_times(sentence) == _times(later) for _, _, later in said[n + 1 :])
    }
    if not drop:
        return
    kept = []
    for i, message in enumerate(answer.messages):
        sentences = re.split(r"(?<=[.!?])\s+", message)
        rest = " ".join(x for j, x in enumerate(sentences) if (i, j) not in drop).strip()
        if rest:
            kept.append(rest)
    answer.messages = kept


def _foreign_bubbles(answer: "Answer", script: str) -> bool:
    return any(language.foreign_alphabet(m, script) for m in answer.messages)


def _intro_alone(answer: "Answer") -> None:
    """The introduction is its own bubble: "…, ismim D.\nTushunarli. …" in one
    (2026-12-09) reads as a wall of text."""
    first = answer.messages[0] if answer.messages else ""
    found = re.search(r"(?i)(?:ismim|исмим|меня зовут) D\.", first)
    if found and first[found.end() :].strip():
        answer.messages[0:1] = [first[: found.end()].strip(), first[found.end() :].strip()]


def _hangs(answer: "Answer", was_asking: bool) -> bool:
    """Nothing left, or a reply that asked a question and has none now and
    no other next step (a time, the card, a lead)."""
    if not answer.messages:
        return True
    text = " ".join(answer.messages)
    return (
        was_asking
        and "?" not in text
        # "Ismingizni yozing." asks too, with no question mark.
        and not any(p.search(text) for p in _INTAKE.values())
        and answer.lead is None
        and not _A_TIME.search(text)
        and not _CARD_NUMBER.search(text)
    )


def _echoes(answer: "Answer", message: str) -> bool:
    """A message that only repeats the patient's own words back."""
    said = re.sub(r"\W+", " ", message).strip().lower()
    return len(said) > 8 and any(
        re.sub(r"\W+", " ", m).strip().lower() == said for m in answer.messages
    )


@lru_cache
def card_prices(profile: str) -> dict[int, str]:
    """Each card's own price as a number -> the card: the first sum of each
    "- **<card> — …" entry in the services text."""
    _, services = load_profile(profile)
    found: dict[int, str] = {}
    for entry in re.split(r"\n(?=- \*\*)", services):
        head = re.match(r"- \*\*(day|evening|sport|op:[a-z-]+)\b", entry)
        first = re.search(r"(\d{1,3}(?: \d{3})+) so'm|\$(\d{1,3}(?: \d{3})+)", entry)
        if head and first:
            found.setdefault(
                int((first.group(1) or first.group(2)).replace(" ", "")), head.group(1)
            )
    return found


def _price_problems(answer: Answer, allowed_sums: Sequence[str]) -> list[str]:
    text = " ".join(answer.messages)
    return [
        *price_guard.check(text, allowed_sums),
        *(f"{m.group(0)} (in words -- write the digits)" for m in _SUM_IN_WORDS.finditer(text)),
    ]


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
) -> Answer | None:
    """Ask the model, check its answer, and correct the price once."""
    own = [str(t["content"]) for t in history or [] if t.get("role") == "assistant"]
    cards_sent = sent_cards(images, own)
    system = system_prompt(profile, now_local=now_local, slots=slots, cards_sent=cards_sent)
    if script in _SCRIPT_NAMES:
        system += f"\n## THE PATIENT WRITES IN: {_SCRIPT_NAMES[script]} -- answer in it.\n"
    conversation: list[ChatMessage] = [
        *(history or []),
        ChatMessage(role="user", content=user_message),
    ]
    patient_before = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    asked_again = bool(patient_before) and _same(patient_before[-1], user_message)
    raw = await _ask(provider, system, conversation)
    answer = parse(raw)
    if answer is not None and (_echoes(answer, user_message) or _repeats(answer, own, asked_again)):
        logger.warning("agent_echoed_or_repeated")
        raw = await _ask(
            provider,
            system
            + "\n\nYour draft repeated the patient's words or your own last reply word for word."
            " Answer what the patient just wrote and move the conversation forward.",
            conversation,
        )
        answer = parse(raw)
        if answer is not None and (
            _echoes(answer, user_message) or _repeats(answer, own, asked_again)
        ):
            # Stuck twice: not sent -- the caller answers this one another way.
            logger.warning("agent_stuck")
            return None
    if answer is None:
        logger.warning("agent_unparsed", extra={"raw": raw[:300]})
        raw = await _ask(provider, system + "\n\nAnswer with the JSON object only.", conversation)
        answer = parse(raw)
        if answer is None:
            return None

    # One review of the conversation steps, one retry for all of it: a retry
    # that fixes one problem must not bring back another.
    no_times = is_emergency(user_message)
    problems = _step_problems(answer, history, own, asked_again, no_times, user_message)
    if problems:
        logger.warning("agent_step_problems", extra={"problems": list(problems)})
        retry = parse(
            await _ask(
                provider,
                system
                + "\n\nYour draft has these problems -- write it again without them:\n- "
                + "\n- ".join(problems.values())
                + "\nAnswer the patient's new message and ask only the next step still missing,"
                " one question.",
                conversation,
            )
        )
        if retry is not None and len(
            _step_problems(retry, history, own, asked_again, no_times, user_message)
        ) < len(problems):
            answer = retry
    # What is still wrong is cut out, not sent.
    asking = any("?" in m for m in answer.messages)
    _cut(answer, history, own, asked_again, no_times, user_message)
    if _hangs(answer, asking):
        # The cut took the reply's question (or all of it): a reply with no
        # next step stops the conversation, and an empty one used to go to the
        # old scripted flow (2026-12-09, T13: "Shu vaqtda kelishingiz mumkin").
        logger.warning("agent_cut_left_no_question")
        told = ", ".join(sorted(_answered(history))) or "nothing yet"
        skipped = ", ".join(sorted(_skipped(history, user_message))) or "none"
        step = _next_step(answer, history, user_message)
        ask_now = (
            f"The next step is {_STEP_ASKED[step]}: ask that."
            if step
            else "The anamnesis, name and place are done: go on with step 7 (the clinic"
            " invitation, or the patient's choice) -- do not ask any of them again."
        )
        again = parse(
            await _ask(
                provider,
                system
                + "\n\nYour draft asked again a question that is done (told so far: "
                + told
                + "; asked twice without an answer, not to be asked again: "
                + skipped
                + "). Answer the patient's new message, then: "
                + ask_now,
                conversation,
            )
        )
        if again is not None:
            asking_again = any("?" in m for m in again.messages)
            _cut(again, history, own, asked_again, no_times, user_message)
            if again.messages and (not answer.messages or not _hangs(again, asking_again)):
                answer = again
        if step and _hangs(answer, asking):
            # Twice no next step: the doctor's own question for it, so the
            # conversation does not stop (2026-12-09, T1: "Tushunarli, dorilar
            # ichgansiz." and nothing more).
            wording = _STEP_QUESTION.get(script or "uz-latn", _STEP_QUESTION["uz-latn"])
            answer.messages.append(wording[step])
    if not answer.messages:
        return None

    # The patient's alphabet: a reply in the other one -- or one bubble of it
    # -- is written again, once.
    wrote = language.clear_script(" ".join(answer.messages))
    if script in _SCRIPT_NAMES and (
        (wrote and wrote != script and {script, wrote} != {"uz-cyrl", "ru"})
        or _foreign_bubbles(answer, script)
    ):
        logger.warning("agent_wrong_script", extra={"want": script, "got": wrote})
        again = parse(
            await _ask(
                provider,
                system + f"\n\nWrite the whole answer in {_SCRIPT_NAMES[script]}.",
                conversation,
            )
        )
        if (
            again is not None
            and again.messages
            and language.clear_script(" ".join(again.messages)) in (None, script)
            and not _foreign_bubbles(again, script)
        ):
            answer = again
        elif script == "uz-cyrl":
            # Still a Latin bubble: the same words in Cyrillic.
            answer.messages = [
                to_cyrillic(m) if language.foreign_alphabet(m, script) else m
                for m in answer.messages
            ]
    if not own:
        _with_introduction(answer, profile, user_message, script)
    _complete_introduction(answer, profile)
    if not own:
        _intro_alone(answer)
    _same_kind_of_visit(answer, history, user_message)
    _one_booking_promise(answer)
    _drop_early_reassurance(answer)
    _one_acknowledgement(answer)
    _drop_payment_nag(answer, own, user_message)
    if script == "ru":
        answer.messages = [re.sub(r"(?i)\bso['‘ʻ’`]m\b|\bсўм\b", "сум", m) for m in answer.messages]
    elif script == "uz-cyrl":
        # "30 000 000 so'm", "12 000 AQSh dollari" copied in Latin from SERVICES
        # into a Cyrillic reply (live, 2026-12-14).
        answer.messages = [
            re.sub(
                r"(?i)\bAQSh\s+dollari\b", "АҚШ доллари", re.sub(r"(?i)\bso['‘ʻ’`]m\b", "сўм", m)
            )
            for m in answer.messages
        ]
    # "<Name>, qayerdansiz?": the rules' placeholder copied, not filled.
    answer.messages = [
        re.sub(r"(^|[.!?]\s+)<(?:Name|Ism)>,?\s*(\w)", lambda g: g[1] + g[2].upper(), m)
        for m in answer.messages
    ]
    answer.messages = [
        m for m in (_without_card_text(_tidy_cyrillic(m)) for m in answer.messages) if m
    ]
    if not answer.messages:
        return None

    rules, services = load_profile(profile)
    allowed = [rules, services]
    wrong = _price_problems(answer, allowed)
    if wrong:
        logger.warning("agent_price_corrected", extra={"sums": wrong})
        retry = parse(
            await _ask(
                provider,
                system,
                [
                    *conversation,
                    ChatMessage(role="assistant", content=raw),
                    ChatMessage(role="user", content=_CORRECT_PRICE.format(sums=", ".join(wrong))),
                ],
            )
        )
        if retry is not None and not _price_problems(retry, allowed):
            answer = retry
        else:
            # Still wrong: the messages carrying a made-up sum are not sent.
            answer.messages = [
                m for m in answer.messages if not _price_problems(Answer(messages=[m]), allowed)
            ] or answer.messages[:0]
            if not answer.messages:
                return None

    # A price said goes with its card: "30 000 000 so'm" in words, and the
    # prosthesis card under it -- the model forgot it a time in twenty.
    priced = card_prices(profile)
    for _, value in price_guard.amounts(" ".join(answer.messages)):
        card = priced.get(int(value))
        if card is not None and card not in answer.cards:
            answer.cards.append(card)
    if is_emergency(user_message) and not any(_EMERGENCY_SAID.search(m) for m in answer.messages):
        line = emergency_lines(profile).get(script or "uz-latn") or emergency_lines(profile).get(
            "uz-latn"
        )
        if line:
            logger.warning("agent_emergency_net")
            answer.messages = [line]
            answer.cards = []
            answer.handoff = True
    # An operation's card goes with a price: asked by the patient, or said in
    # the reply. "Varikotsele operatsiyasini qilasizlarmi?" gets no card.
    patient = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    price_asked = price_guard.asks_price(user_message, patient[-1:]) or bool(
        price_guard.amounts(" ".join(answer.messages))
    )
    if not price_asked:
        answer.cards = [c for c in answer.cards if not c.startswith("op:")]
    _no_card_number_with_operation(answer, user_message)
    # A lead only with a whole number: "+998 90 12" is asked again, not sent on.
    if answer.lead is not None:
        number = phone_check.read(answer.lead.get("phone", ""))
        if number is None or number.kind not in (phone_check.UZ, phone_check.FOREIGN):
            logger.warning("agent_lead_bad_number")
            answer.lead = None
    if _COMPLAINT_ABOUT_US.search(user_message):
        answer.handoff = True
    _no_card_number_to_a_complaint(answer, user_message)
    _card_only_with_a_booking(answer, user_message)
    _with_card(answer, profile, own, script, user_message)
    known = {str(i.get("topic")) for i in images}
    answer.cards = [c for c in dict.fromkeys(answer.cards) if c in known and c not in cards_sent][
        :2
    ]
    return answer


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
    if answer.lead:
        lead = answer.lead
        note = (lead.get("note") or "AGENT").replace("|", "/").replace("]", ")")[:280]
        when = (lead.get("when") or "").replace("|", "/").replace("]", ")")[:90]
        text += (
            f" [[CALLBACK:{lead['phone']}|{note}|{when}]]"
            if when
            else (f" [[CALLBACK:{lead['phone']}|{note}]]")
        )
    if answer.handoff:
        text += " [[DOCTOR]]"
    return text.strip()
