"""The patient leaves a number and asks us to write or call.

"Unda 998959494 telegramdan yozvoring" was read as asking for the doctor's
number, refused ("Doktorning shaxsiy raqamini bera olmayman"), and the patient
left for another doctor (live, 2026-12-17). The number goes to the
administrator as a lead, whatever the model made of it, and nobody is told
"bera olmayman"."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from app.rag.llm import ChatMessage
from app.services import phone_check
from app.services.agent.model import PROFILES, Answer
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

# "0660 шу номер билан богланса боладми" (four digits) got "Раҳмат,
# рақамингизни олдим. Администраторимиз шу рақамга ёзади." -- a lead nobody
# could ring (live, 2026-12-19 21:20). Thanked for a number only when one is
# there to thank for.
# The real model's own wording of the same slip: "Rahmat, 0660 ni oldim."
# (2026-12-20 check) -- the digits thanked for instead of the word.
_GOT_NUMBER = re.compile(
    r"(?i)(?:(?:raqam|nomer|рақам|ракам|номер)\w*\s+(?:\w+\s+)?|\d[\d\s()+-]{2,}\s*(?:ni|ни)?\s*)"
    r"(?:oldim|oldik|yozib\s+oldim|yozib\s+qo['‘ʻ’`]?ydim|олдим|олдик|ёзиб\s+олдим|ёзиб\s+қўйдим"
    r"|получил|записал)"
)


def no_number_thanked(
    answer: Answer, history: Sequence[ChatMessage] | None, user_message: str, script: str | None
) -> None:
    if not any(_GOT_NUMBER.search(m) for m in answer.messages):
        return
    if given_number(history, user_message) is not None:
        return
    if not re.search(r"\d", user_message):
        return  # no digits at all: the model's own slip, left to the review
    answer.lead = None
    answer.cards = []
    answer.messages = [_NOT_WHOLE.get(script or "uz-latn", _NOT_WHOLE["uz-latn"])]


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


# "Telefon raqamingizni bering", "qanday bog'lansam bo'ladi?", "дайте номер":
# the number at once, "operatorimiz bilan gaplashishingiz mumkin" -- never
# "sizga telefon raqam bera olmayman" (the doctor's side, 2026-12-20). Not the
# patient's own number ("raqamimni yozing"), not the card's ("karta raqami").
_OUR_NUMBER = re.compile(
    r"(?i)\b(?:raqam|nomer|telefon)(?!im)\w*\s+(?:\w+\s+)?(?:ber|tashla|yubor|yoz(?:ib|vor)|qaysi|bormi)"
    r"|\b(?:raqam|nomer|telefon)\w*?(?:ingiz|laringiz|ingizlar)\w*"
    r"|\b(?:aloqa|kontakt|admin\w*|operator\w*|registrat\w*|klinika\w*|doktor\w*|vrach\w*)"
    r"\s+(?:raqam|nomer|telefon)\w*"
    r"|\bqan(?:day|aqa)\s+(?:qilib\s+)?bog.?lan\w*|\btel\s+(?:raqam|nomer)\w*"
    r"|\b(?:рақам|ракам|номер|телефон)(?!им)\w*\s+(?:\w+\s+)?(?:бер|ташла|юбор|ёз(?:иб|вор)|[қк]айси|борми)"
    r"|\b(?:рақам|ракам|номер|телефон)\w*?(?:ингиз|ларингиз|ингизлар)\w*"
    r"|\b(?:ало[қк]а|контакт|админ\w*|оператор\w*|регистрат\w*|клиника\w*|доктор\w*|врач\w*)"
    r"\s+(?:рақам|ракам|номер|телефон)\w*"
    r"|\b[қк]ан(?:дай|а[қк]а)\s+(?:[қк]илиб\s+)?бо[ғг]лан\w*"
    r"|(?:дайте|скиньте|скажите|напишите|оставьте)\s+(?:ваш\w*\s+)?(?:номер|телефон)"
    r"|(?:номер|телефон)\s+(?:клиники|врача|доктора|администратор\w*|для\s+связи)"
    r"|номер\s+телефона|\bваш\s+(?:номер|телефон)|как\s+(?:с\s+вами\s+)?(?:связаться|позвонить)|куда\s+звонить"
)
_NOT_OURS = re.compile(
    r"(?i)karta|карт[аеуы]|plastik|пластик|humo|uzcard|хумо|узкард|chek|чек|to.?lov|т[ўу]лов|оплат"
    r"|raqam(?:im|imni|imga)|nomer(?:im|imni)|telefon(?:im|imni)|рақам(?:им|имни)|номер(?:им|имни)"
    r"|телефон(?:им|имни)|мой\s+номер|моего\s+номера|qoldir|қолдир|оставлю"
)


def asks_our_number(user_message: str) -> bool:
    if phone_check.read(user_message) is not None or _NOT_OURS.search(user_message):
        return False
    return bool(_OUR_NUMBER.search(user_message))


@lru_cache
def operator_lines(profile: str) -> dict[str, str]:
    path = PROFILES / profile / "operator_phone.json"
    return json.loads(path.read_text()) if path.is_file() else {}


_INTRODUCES = re.compile(r"(?i)administratoriman|администраториман|администратор доктора")


def number_when_asked(answer: Answer, user_message: str, profile: str, script: str | None) -> None:
    """Asked for our number: the operator's line, whatever the model wrote."""
    if not asks_our_number(user_message):
        return
    lines = operator_lines(profile)
    line = lines.get(script or "uz-latn") or lines.get("uz-latn")
    if not line:
        return
    digits = re.sub(r"\D", "", line)
    if any(digits in re.sub(r"\D", "", m) for m in answer.messages):
        return
    at = 1 if answer.messages and _INTRODUCES.search(answer.messages[0]) else 0
    if len(answer.messages) >= 3:
        answer.messages[at] = f"{line} {answer.messages[at]}"
    else:
        answer.messages.insert(at, line)
