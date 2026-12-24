"""What is never promised: a call "now", and that an operation does no harm.

 "Administratorimiz hozir qo'ng'iroq qiladi"
was said five times in half an hour to a patient abroad, and nobody rang
(live, 2026-12-17): the assistant does not know when a person will, so it
never says "now" -- and a patient left waiting goes to a person."""

import re
from collections.abc import Sequence

from app.services.agent.model import Answer
from app.services.agent.patterns import APOSTROPHE

_A_CALL = re.compile(
    rf"(?i)qo{APOSTROPHE}ng{APOSTROPHE}iroq|bog{APOSTROPHE}lan|қўнғироқ|боғлан|позвон|свяж"
)
_OF_OURS = re.compile(r"(?i)administrator|администратор|operator|оператор")
_NOW = re.compile(r"(?i)\b(?:hoziroq|hozir|ҳозироқ|ҳозир|прямо сейчас|сейчас)\s+")

# "Nima bo'ldi tel qilishmadi", "hech kim qo'ng'iroq qilmadi", "никто не звонил".
NOBODY_CALLED = re.compile(
    rf"(?i)(?:tel\w*|qo{APOSTROPHE}ng{APOSTROPHE}iroq)\s+(?:\w+\s+)?"
    r"(?:q\w*ma(?:di|dila|dilar|yapti|yapsiz\w*)|bo.lmadi)\b"
    r"|(?:тел\w*|қўнғироқ|кунгирок)\s+(?:\w+\s+)?"
    r"(?:[қк]\w*ма(?:ди|дила|дилар|япти)|бўлмади|булмади)\b"
    # "Aloqa" alone is intimacy too: only "aloqaga chiqmadi" is a call.
    r"|aloqa(?:ga)?\s+ch?i?qma(?:di|yapti)|ало[қк]а(?:га)?\s+чи[қк]ма(?:ди|япти)"
    r"|h[ie]ch?\s+kim\s+q\w*madi|[ҳх]еч\s+ким\s+[қк]\w*мади"
    r"|никто\s+(?:так\s+и\s+)?не\s+(?:по)?звонил|не\s+перезвонил"
)


# "Протездан кейин зарари бўлмайди" to "кейинчалик зарари йўқми?" (model
# check, 2026-12-17): the doctor never said so, and no operation is harmless.
_NO_HARM = re.compile(
    r"(?i)\b(?:zarar|xavf(?!s)|asorat|зарар|хавф(?!с)|асорат)\w*[^.!?]{0,40}"
    r"\b(?:bo.lmaydi|yo.q|emas|qilmaydi|keltirmaydi|бўлмайди|йўқ|эмас|қилмайди|келтирмайди)\b"
    r"|\b(?:zararsiz|xavfsiz|безарар|зарарсиз|хавфсиз)\b"
    r"|\b(?:вреда|риска|осложнений|последствий)\s+(?:нет|не\b)|\bбезопасн|\bбезвредн"
    # "Farzandlarga o'zi yuqmaydi" of chlamydia (model check, 2026-12-24).
    r"|\b(?:yuqmaydi|юқмайди|юкмайди|не переда[её]тся)\b"
)
# "Uy sharoitida xavfsiz usul yo'q" warns, it does not promise (model check,
# 2026-12-17: taken out, and the question was left unanswered).
_NOT_SAFE = re.compile(
    r"(?i)\b(?:zararsiz|xavfsiz|безарар|зарарсиз|хавфсиз)\w*[^.!?]{0,60}"
    r"\b(?:yo.q|emas|mavjud emas|йўқ|эмас)\b"
    r"|\b(?:нет|не)\b[^.!?]{0,40}\bбезопасн|\bнебезопасн"
)
_DOCTOR_SAYS = {
    "uz-latn": "Xavfi va zarari haqida doktor ko'rikda, sizni ko'rib aytadi.",
    "uz-cyrl": "Хавфи ва зарари ҳақида доктор кўрикда, сизни кўриб айтади.",
    "ru": "О рисках врач скажет на осмотре.",
}


def no_harmless(answer: Answer, script: str | None) -> None:
    line = _DOCTOR_SAYS.get(script or "uz-latn", _DOCTOR_SAYS["uz-latn"])
    said = False
    messages = []
    for message in answer.messages:
        kept = []
        # A sentence with the space or line break before it, so that the rest
        # of the message keeps its shape.
        for sentence in re.split(r"(?<=[.!?])(?=\s)", message):
            harmless = _NO_HARM.search(sentence) and not _NOT_SAFE.search(sentence)
            if not harmless or sentence.rstrip().endswith("?"):
                kept.append(sentence)
            elif not said:
                kept.append((" " if kept else "") + line)
                said = True
        if "".join(kept).strip():
            messages.append("".join(kept).strip())
    answer.messages = messages


# "Простатит давоси борми" got "Давоси бор", "простатит лечится?" got "Да,
# простатит лечится" (model check, 2026-12-24). Whether it is cured the doctor
# says; "Bunday holatlar doktorda davolanadi" is his own line and stays.
_CURED = re.compile(
    r"(?i)\b(?:davosi|iloji|давоси|иложи)\s+(?:ham\s+|ҳам\s+)?(?:bor|mavjud|бор|мавжуд)\b"
    r"|\b(?:to.liq|butunlay|тўлиқ|бутунлай)\s+(?:davolan|tuzal|даволан|тузал)\w*"
    r"|\b(?:davolanadi|davolasa bo.ladi|tuzaladi|даволанади|даволаса бўлади|тузалади)\b"
    r"|\b(?:лечится|излечим\w*|вылечивается|можно вылечить|подда[её]тся лечению)\b"
)
# His own reassurance, "Bunday holatlar (doktorda) davolanadi", included.
_AT_THE_DOCTORS = re.compile(r"(?i)\b(?:doktor|доктор|врач)\w*|bunday holatlar|бундай ҳолатлар")
_DOCTOR_WILL_SEE = {
    "uz-latn": "Buni doktor ko'rikda sizni ko'rib aytadi.",
    "uz-cyrl": "Буни доктор кўрикда сизни кўриб айтади.",
    "ru": "Это врач скажет на осмотре, когда посмотрит вас.",
}


def no_cure_promised(answer: Answer, script: str | None) -> None:
    line = _DOCTOR_WILL_SEE.get(script or "uz-latn", _DOCTOR_WILL_SEE["uz-latn"])
    said = line in " ".join(answer.messages)
    messages = []
    for message in answer.messages:
        kept = []
        for sentence in re.split(r"(?<=[.!?])(?=\s)", message):
            if (
                not _CURED.search(sentence)
                or _AT_THE_DOCTORS.search(sentence)
                or sentence.rstrip().endswith("?")
            ):
                kept.append(sentence)
            elif not said:
                kept.append((" " if kept else "") + line)
                said = True
        if "".join(kept).strip():
            messages.append("".join(kept).strip())
    answer.messages = messages


def no_call_now(answer: Answer) -> None:
    for i, message in enumerate(answer.messages):
        sentences = re.split(r"(?<=[.!?])(\s+)", message)
        for j, sentence in enumerate(sentences):
            if _A_CALL.search(sentence) and _OF_OURS.search(sentence):
                without = _NOW.sub("", sentence)
                sentences[j] = without[:1].upper() + without[1:]
        answer.messages[i] = "".join(sentences)


# "Узи зарари йукми" asked again got "қаердансиз?": the answer had been cut as
# already said (live, 2026-12-17).
ASKS_HARM = re.compile(
    r"(?i)\b(?:zarar|xavf|havf|asorat|ziyon|zoyon|зарар|хавф|асорат|зиён|зиен)\w*"
    r"[^.!?\n]{0,40}(?:mi\b|ми\b|mikan|микан|\?|\b(?:yo\W?qm|й[ўу][қк]м)\b)"
    r"|\b(?:опасно|вредно|последстви\w*|осложнени\w*|риск\w*)\b[^.!\n]{0,40}\?"
)
_ANSWERS_HARM = re.compile(
    r"(?i)(?:doktor|доктор|врач)[^.!?]{0,70}(?:ayt|tushuntir|javob|айт|тушунтир|жавоб|скаж|объясн|ответ)"
)
# ... about the harm, not "hammasini tushuntiradi": "Bunday holatlar doktorda
# davolanadi, qabulda doktor hammasini batafsil tushuntiradi." left "zarari
# yo'qmi?" unanswered (local model check, 2026-12-18).
_ABOUT_HARM = re.compile(
    r"(?i)xavf|havf|zarar|asorat|ziyon|хавф|зарар|асорат|зиён|вред|опасн|риск|осложн|последств"
    r"|\bbuni\b|\bbu haqda|\bбуни\b|\bбу ҳақда|\bбу хақда|об этом|savolingiz|саволингиз"
)


def _answers(message: str) -> bool:
    return any(
        _ANSWERS_HARM.search(s) and _ABOUT_HARM.search(s)
        for s in re.split(r"(?<=[.!?])\s+", message)
    )


_DOCTOR_SAYS_AGAIN = {
    "uz-latn": "Buni aniq doktorning o'zi konsultatsiyada aytadi.",
    "uz-cyrl": "Буни аниқ докторнинг ўзи консультацияда айтади.",
    "ru": "Точно об этом скажет сам доктор на консультации.",
}


def answers_harm(answer: Answer, own: Sequence[str], user_message: str, script: str | None) -> None:
    """Asked whether it does harm, the reply says who answers that -- in other
    words the second time -- before any question of its own."""
    if not ASKS_HARM.search(user_message):
        return
    alphabet = script if script in _DOCTOR_SAYS else "uz-latn"
    line, again = _DOCTOR_SAYS[alphabet], _DOCTOR_SAYS_AGAIN[alphabet]
    said = any(line in turn for turn in own)
    if said:
        answer.messages = [m.replace(line, again) for m in answer.messages]
    if any(_answers(m) for m in answer.messages):
        return
    at = 1 if answer.messages and not answer.messages[0].rstrip().endswith("?") and not own else 0
    answer.messages.insert(at, again if said else line)
