"""The patient leaves a number and asks us to write or call.

"Unda 998959494 telegramdan yozvoring" was read as asking for the doctor's
number, refused ("Doktorning shaxsiy raqamini bera olmayman"), and the patient
left for another doctor (live, 2026-12-17). The number goes to the
administrator as a lead, whatever the model made of it, and nobody is told
"bera olmayman"."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.rag.llm import ChatMessage
from app.services import phone_check
from app.services.agent.model import Answer
from app.services.agent.patterns import CARD_NUMBER
from app.services.agent.promises import NOBODY_CALLED
from app.services.agent.safety import COMPLAINT_ABOUT_US
from app.services.agent.wishes import cannot_pay

_CHANNEL = re.compile(
    r"(?i)\b(?:telegra\w*|tg\b|w?h?[vw]h?ats?\s?ap\w*|телегра\w*|тг\b|в[ао]т?[сц]\s?ап\w*)"
)
_WRITE = re.compile(
    r"(?i)\b(?:yozvor\w*|yozib\s+yubor(?:ing|sin|vor)\w*|yozing\w*|yozsin\w*|yozishsin\w*"
    r"|ёзвор\w*|ёзиб\s+юбор(?:инг|син|вор)\w*|ёзинг\w*|ёзсин\w*|напишите|пишите)\b"
)
_CALL = re.compile(
    r"(?i)\b(?:tel\w*|qo.?ng.?iroq|qung.?iroq)\s+(?:\w+\s+)?q\w*(?:ing|sin|vor)\w*"
    r"|\b(?:тел\w*|[қк][ўу]н[ғг]иро[қк])\s+(?:\w+\s+)?[қк]\w*(?:инг|син|вор)\w*"
    r"|(?:пере)?позвоните|перезвоните|наберите"
)
# "Qabulga yozing", "10:00 ga yozvoring": put me in the book, not write to me.
_INTO_THE_BOOK = re.compile(
    r"(?i)qabul|navbat|konsultatsiya|\d{1,2}[:.]\d{2}|қабул|кабул|навбат|консультац|запиш"
)
_PAID = re.compile(
    r"(?i)📷|\bchek\b|\bчек\b|to.?la(?:dim|gan)|т[ўу]ла(?:дим|ган)|оплатил|перев[её]л"
)


@dataclass(frozen=True)
class Contact:
    # The number as the operators see it, or None when it is not a whole one.
    number: str | None
    call: bool


def left_contact(history: Sequence[ChatMessage] | None, user_message: str) -> Contact | None:
    """The number to write to or ring, when this message asks for that. One
    given a few messages before counts when this one says how to reach them."""
    if (
        COMPLAINT_ABOUT_US.search(user_message)
        or NOBODY_CALLED.search(user_message)
        or _PAID.search(user_message)
    ):
        return None
    turns = list(history or [])
    own = [str(t["content"]) for t in turns if t.get("role") == "assistant"]
    said = [str(t["content"]) for t in turns if t.get("role") == "user"]
    if any(CARD_NUMBER.search(m) for m in own[-3:]) or cannot_pay([*said, user_message]):
        return None  # a booking under way: its own steps take the number
    call = bool(_CALL.search(user_message))
    reach = call or bool(_CHANNEL.search(user_message))
    write = bool(_WRITE.search(user_message)) and not _INTO_THE_BOOK.search(user_message)
    if not (reach or write):
        return None
    found = phone_check.read(user_message)
    if found is None and reach and (call or write):
        found = next((p for t in reversed(said[-4:]) if (p := phone_check.read(t))), None)
    if found is None:
        return None
    whole = found.kind in (phone_check.UZ, phone_check.FOREIGN)
    return Contact(found.shown if whole else None, call)


def given_number(history: Sequence[ChatMessage] | None, user_message: str) -> str | None:
    """The last whole number the patient wrote in this conversation."""
    said = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    for text in reversed([*said, user_message]):
        found = phone_check.read(text)
        if found is not None and found.kind in (phone_check.UZ, phone_check.FOREIGN):
            return found.shown
    return None


def contact_note(history: Sequence[ChatMessage] | None, user_message: str) -> str:
    contact = left_contact(history, user_message)
    if contact is None:
        number = given_number(history, user_message)
        if number is None:
            return ""
        return (
            f"\n## THE PATIENT'S NUMBER IS KNOWN: {number}\nDo not ask for it again: with the"
            " payment card ask only for the receipt photo.\n"
        )
    if contact.number is None:
        return (
            "\n## THE PATIENT LEFT A NUMBER THAT IS NOT WHOLE\nThey ask to be reached on it."
            " Ask them to check it and write it in full. Nothing else in this reply.\n"
        )
    how = "called" if contact.call else "written to"
    return (
        f"\n## THE PATIENT LEFT THEIR OWN NUMBER, {contact.number}, AND ASKS TO BE {how.upper()}\n"
        "They are not asking for the doctor's number: refuse nothing. Thank them, say the"
        f" administrator will {'call' if contact.call else 'write to'} them on that number"
        ' (never when exactly, never "hozir"), and record the lead with what they want.'
        " A video they sent beside it needs no question now. No step question.\n"
    )


_THANKS = {
    "uz-latn": (
        "Rahmat, raqamingizni oldim. Administratorimiz shu raqamga yozadi.",
        "Rahmat, raqamingizni oldim. Administratorimiz 09:00–16:00 oralig'ida qo'ng'iroq qiladi.",
    ),
    "uz-cyrl": (
        "Раҳмат, рақамингизни олдим. Администраторимиз шу рақамга ёзади.",
        "Раҳмат, рақамингизни олдим. Администраторимиз 09:00–16:00 оралиғида қўнғироқ қилади.",
    ),
    "ru": (
        "Спасибо, номер записал. Администратор напишет вам на этот номер.",
        "Спасибо, номер записал. Администратор позвонит вам с 09:00 до 16:00.",
    ),
}
_OURS_WILL = re.compile(
    r"(?i)(?:administrator|администратор)\w*[^.!?]{0,70}"
    r"(?:yoz|bog.?lan|qo.?ng.?iroq|aloqa|ёз|боғлан|қўнғироқ|алоқа|напиш|свяж|позвон)"
)
_OURS_WILL_CALL = re.compile(
    r"(?i)(?:administrator|администратор)\w*[^.!?]{0,70}"
    r"(?:bog.?lan|qo.?ng.?iroq|aloqa|боғлан|қўнғироқ|алоқа|свяж|позвон)"
)
_NOT_WHOLE = {
    "uz-latn": "Raqam to'liq emasga o'xshaydi. Iltimos, tekshirib, to'liq yozib yuboring.",
    "uz-cyrl": "Рақам тўлиқ эмасга ўхшайди. Илтимос, текшириб, тўлиқ ёзиб юборинг.",
    "ru": "Похоже, номер неполный. Проверьте, пожалуйста, и напишите его полностью.",
}

# "Doktorning shaxsiy raqamini bera olmayman": the rules give the way on
# instead ("shu yerning o'zida yozib qo'yaman"), never a refusal.
_REFUSES_NUMBER = re.compile(
    r"(?i)(?:raqam|nomer|рақам|ракам|номер)\w*[^.!?]{0,40}"
    r"(?:ber\w*\s*olma|berolma|bera?\s?olmi|berilma|бер\w*\s*олма|беролма|берилма"
    r"|не (?:могу|можем|да[её]м))"
    r"|не (?:могу|можем)[^.!?]{0,30}номер"
)
_HERE = {
    "uz-latn": "Doktor bilan konsultatsiyaga shu yerning o'zida yozib qo'yaman.",
    "uz-cyrl": "Доктор билан консультацияга шу ернинг ўзида ёзиб қўяман.",
    "ru": "На консультацию к доктору я запишу вас прямо здесь.",
}
_SAYS_HERE = re.compile(r"(?i)shu yer\w*[^.!?]{0,20}yoz|шу ер\w*[^.!?]{0,20}ёз|прямо здесь")


def no_refused_number(answer: Answer, script: str | None) -> None:
    text = " ".join(answer.messages)
    if not _REFUSES_NUMBER.search(text):
        return
    line = "" if _SAYS_HERE.search(text) else _HERE.get(script or "uz-latn", _HERE["uz-latn"])
    kept = []
    for message in answer.messages:
        sentences = []
        for sentence in re.split(r"(?<=[.!?])\s+", message):
            if not _REFUSES_NUMBER.search(sentence):
                sentences.append(sentence)
            elif line:
                sentences.append(line)
                line = ""
        if sentences:
            kept.append(" ".join(sentences))
    answer.messages = kept


def keep_contact(
    answer: Answer, contact: Contact | None, user_message: str, script: str | None
) -> None:
    """The number always reaches the administrator, and the patient is told so."""
    if contact is None:
        return
    if contact.number is None:
        # "90 123 45 telegramdan yozing" got "raqamingizni oldim".
        answer.lead = None
        answer.messages = [_NOT_WHOLE.get(script or "uz-latn", _NOT_WHOLE["uz-latn"])]
        answer.cards = []
        return
    if answer.lead is None:
        asked = re.sub(r"\s+", " ", user_message).strip()[:140]
        wants = "qo'ng'iroq qilishni" if contact.call else "yozishni"
        answer.lead = {
            "phone": contact.number,
            "note": f"Bemor shu raqamga {wants} so'radi: {asked}",
            "when": "",
        }
    will = _OURS_WILL_CALL if contact.call else _OURS_WILL
    if not any(will.search(m) for m in answer.messages):
        lines = _THANKS.get(script or "uz-latn", _THANKS["uz-latn"])
        answer.messages = [lines[contact.call]]
        answer.cards = []
