"""What is never promised: a call "now", and that an operation does no harm.

 "Administratorimiz hozir qo'ng'iroq qiladi"
was said five times in half an hour to a patient abroad, and nobody rang
(live, 2026-12-17): the assistant does not know when a person will, so it
never says "now" -- and a patient left waiting goes to a person."""

import re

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
    r"\b(?:bo.lmaydi|yo.q|qilmaydi|keltirmaydi|бўлмайди|йўқ|қилмайди|келтирмайди)\b"
    r"|\b(?:zararsiz|xavfsiz|безарар|зарарсиз|хавфсиз)\b"
    r"|\b(?:вреда|риска|осложнений|последствий)\s+(?:нет|не\b)|\bбезопасн|\bбезвредн"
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
            if not _NO_HARM.search(sentence) or sentence.rstrip().endswith("?"):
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
