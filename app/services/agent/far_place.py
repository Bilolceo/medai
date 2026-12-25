"""Online is named to a patient from far away.

The doctor's template (2026-12-08; the clinic's administrator Asad again,
2026-12-23): the clinic first, and "kela olmasangiz ... onlayn konsultatsiya
ham bor" to everybody not from Tashkent. "Фаргона" got the invitation for a
Tashkent patient, online never named (model check, 2026-12-24)."""

import re
from collections.abc import Sequence

from app.rag.llm import ChatMessage
from app.services.agent.booking import writer_age
from app.services.agent.model import Answer
from app.services.agent.patterns import A_TIME, INVITE
from app.services.agent.wishes import cannot_pay, names_a_day

_TASHKENT = re.compile(r"(?i)\bto?shke[nm]t|\b[тt]ошкен[тд]|\bташкент")
# Told as where they are: "Farg'ona", "Фаргонадан", "из Самарканда" -- the
# regions, their larger towns, the countries patients write from.
_FAR = re.compile(
    r"(?i)\b(?:samar[qk]and|buxoro|buhoro|farg.?ona|andi[jy]on|namangan|[xh]orazm|urganch|xiva\b"
    r"|jiz+ax|termi[zs]|sur[xh]on|[qk]ashqa|qarshi|shahrisabz|navoiy|nukus|qoraqalpo|sirdaryo"
    r"|guliston|qo.qon|marg.?ilon|zarafshon"
    r"|rossiya|moskva|qozog.?iston|qirg.?iziston|tojikiston|turkiya|koreya|chet el"
    r"|самар[қк]анд|бухоро|бухар|фар[ғг].?она|ферган|анди[жй]он|андижан|наманган|хоразм|хорезм"
    r"|урганч|ургенч|хива\b|жиз+а[хк]|джизак|терм[ие]з|сурхон|сурхан|[қк]аш[қк]а|[қк]арши"
    r"|шахрисабз|шаҳрисабз|наво[ийи]|нукус|[қк]ора[қк]алпо|каракалпак|с[иы]рдар|гулистон|гулистан"
    r"|[қк][ўу][қк]он|коканд|мар[ғг]илон|маргилан|зарафшон"
    r"|росси|москв|[қк]озо[ғг]истон|казахстан|[қк]ир[ғг]изистон|к[ыи]рг[ыи]зстан|тожикистон"
    r"|таджикистан|турция|туркия|корея|чет эл)"
)
# The first visit is at the clinic, however far they live (rules, step 7a).
# "Farzandlarga zarari bormi?" is neither. "5 йл болди фарзантли болмадим" is
# (live, 2026-12-24: missed, and the paid evening online call was sold to him).
_INFERTILE = re.compile(
    r"(?i)(?:farzan[dt]|фарзан[дт])\w*\s+(?:k[o\u02bb'‘’`]*r|b[o\u02bb'‘’`]*lma|y[o\u02bb'‘’`]*q"
    r"|к[ўуо]р|б[ўуо]лма|й[ўуо]?[қк])"
    r"|bepusht|бепушт|azoosperm|азоосперм|spermogram|спермограм|бесплод"
)
_CHILD = re.compile(
    r"(?i)\bbola(?:m|si|lar|ni|ga)|\bбола(?:м|си|лар|ни|га)|farzandim|фарзандим"
    r"|o.g.lim|[ўу][ғг]лим|qizim|[қк]изим|ребен|реб[её]н|\bсын"
)
_CANNOT_COME = re.compile(
    r"(?i)kel\w*\s*ol?may|kelolm|бор\w*\s*олмай|кел\w*\s*ол?май|келолм|borolm"
    r"|не (?:могу|смогу|получ)"
)
_ONLINE = re.compile(r"(?i)onl[ae]yn|online|онла|video|видео")
_COMING = re.compile(r"(?i)\bkelaman|\bboraman|\bкеламан|\bбораман|приеду|приду")

FAR_LINE = {
    "uz-latn": "Siz uzoqda ekansiz. Doktor ko'rigiga klinikaga kelsangiz yaxshi — doktor hammasini"
    " aniq ko'radi; kela olmasangiz, video qo'ng'iroq orqali onlayn konsultatsiya ham bor."
    " Sizga qaysi biri qulay?",
    "uz-cyrl": "Сиз узоқда экансиз. Доктор кўригига клиникага келсангиз яхши — доктор ҳаммасини"
    " аниқ кўради; кела олмасангиз, видео қўнғироқ орқали онлайн консультация ҳам бор."
    " Сизга қайси бири қулай?",
    "ru": "Вы далеко. Лучше приехать на осмотр в клинику — врач всё точно посмотрит; если приехать"
    " не получится, есть онлайн-консультация по видеосвязи. Что вам удобнее?",
}


def lives_far(patient: Sequence[str]) -> bool:
    """The last place they named is not Tashkent."""
    for text in reversed(patient):
        if _TASHKENT.search(text):
            return False
        if _FAR.search(text):
            return True
    return False


# The reply already says the first visit has to be at the clinic: naming
# online after it says the opposite in the next sentence (live, 2026-12-24).
_CLINIC_ONLY = re.compile(
    r"(?i)birinchi (?:ko.rik|marta)[^.!?]{0,40}klinikada"
    r"|биринчи (?:кўрик|марта)[^.!?]{0,40}клиникада"
    r"|первый осмотр[^.!?]{0,30}в клинике"
)


def far_told_of_online(
    answer: Answer,
    history: Sequence[ChatMessage] | None,
    own: Sequence[str],
    user_message: str,
    script: str | None,
) -> None:
    """The first clinic invitation to somebody far away names online too."""
    patient = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    patient.append(user_message)
    text = " ".join(answer.messages)
    if (
        not INVITE.search(text)
        or "?" not in text
        or answer.lead is not None
        or A_TIME.search(text)
        or any(_ONLINE.search(t) for t in [text, *own])
        or _CLINIC_ONLY.search(text)
        or any(INVITE.search(t) and "?" in t for t in own)
        or not lives_far(patient)
        or any(
            _INFERTILE.search(t) or _CHILD.search(t) or _COMING.search(t) or names_a_day(t)
            for t in [*patient, text]
        )
        or cannot_pay(patient)
    ):
        return
    age = writer_age(history, user_message)
    if age is not None and age < 18:
        return
    messages = []
    for message in answer.messages:
        sentences = re.split(r"(?<=[.!?])\s+", message)
        at = next((i for i, s in enumerate(sentences) if INVITE.search(s)), None)
        if at is None:
            messages.append(message)
            continue
        if at:
            messages.append(" ".join(sentences[:at]))
        messages.append(FAR_LINE.get(script or "uz-latn", FAR_LINE["uz-latn"]))
        break
    answer.messages = messages


CLINIC_LINE = {
    "uz-latn": "Siz uzoqda ekansiz, lekin bunday holatda birinchi ko'rik klinikada bo'lishi kerak —"
    " doktor o'zi ko'rib, kerakli tahlillarni aytadi. Kela olasizmi?",
    "uz-cyrl": "Сиз узоқда экансиз, лекин бундай ҳолатда биринчи кўрик клиникада бўлиши керак —"
    " доктор ўзи кўриб, керакли таҳлилларни айтади. Кела оласизми?",
    "ru": "Вы далеко, но в таком случае первый осмотр должен быть в клинике — врач сам посмотрит"
    " и назначит нужные анализы. Сможете приехать?",
}
_FAR_SAID = re.compile(r"(?i)uzoqda\s+ekansiz|узоқда\s+экансиз|вы\s+(?:находитесь\s+)?далеко")


def infertility_at_the_clinic(
    answer: Answer,
    history: Sequence[ChatMessage] | None,
    user_message: str,
    script: str | None,
) -> None:
    """Infertility from afar: online is no equal choice for the first visit
    (rules, step 7a) -- it was offered as one (model check, 2026-12-24) --
    until they ask for it or say they cannot come."""
    patient = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    patient.append(user_message)
    if not any(_INFERTILE.search(t) for t in patient) or any(
        _ONLINE.search(t) or _CANNOT_COME.search(t) for t in patient
    ):
        return
    for i, message in enumerate(answer.messages):
        sentences = re.split(r"(?<=[.!?])\s+", message)
        at = next((k for k, x in enumerate(sentences) if _FAR_SAID.search(x)), None)
        if at is None or not _ONLINE.search(" ".join(answer.messages[i:])):
            continue
        before = [" ".join(sentences[:at])] if at else []
        line = CLINIC_LINE.get(script or "uz-latn", CLINIC_LINE["uz-latn"])
        answer.messages = [*answer.messages[:i], *before, line]
        return
