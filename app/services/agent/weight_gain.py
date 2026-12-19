"""A patient who wants to put on weight or muscle -- "Massa", "ves olgani".

The doctor's story asked people to write "Massa" (live, 2026-12-18: two came
with that one word). One of them was taken through the questionnaire of an
illness -- "Sizni nima bezovta qilyapti?", "Bunday holatlar doktorda
davolanadi", whether he takes hormones -- and was offered the clinic twice in
the same words. Asad, the clinic's administrator (voice note, 2026-12-18
21:08), said how it goes instead: that the doctor himself gives the advice in
an online or offline consultation, then the name and the place, and then
whether a video call in Telegram suits them or they can come to the clinic.

Wanting weight is not a complaint: no age, no "qachondan beri", no "davolanganmisiz",
no possible causes, no "davolanadi". A complaint told beside it (the erection,
pain) is a complaint as usual, and a child is the children's rules' to ask."""

import re
from collections.abc import Sequence

from app.rag.llm import ChatMessage
from app.services import complaints
from app.services.agent.model import Answer
from app.services.agent.patterns import INVITE

# Not "massaj" / "массаж": the prostate massage is a urologist's own work.
_WANTS = re.compile(
    r"(?i)\bmassa(?:ni|ga|si|ning|da|dan|ga|\s+nabor\w*|\s+ol\w*|\s+yig\w*|\s+o.?stir\w*)?\b"
    r"|\bмасса(?:ни|га|си|нинг|да|дан)?\b|\bмасс[ыуе]\b|\bнабор\w*\s+(?:масс|вес|мышц)"
    r"|\bнабрать\s+(?:масс|вес|мышц)|\bмышечн\w*\s+масс"
    r"|\b(?:ves|вес)(?:ni|ни)?\s+(?:ol|qo.?sh|yig|osh|nabor|ол|қўш|қуш|йиғ|йиг|ош|набор)\w*"
    r"|\b(?:vazn|вазн)\w*\s+(?:ol|qo.?sh|yig|osh|ол|қўш|қуш|йиғ|йиг|ош)\w*"
    r"|\b(?:mushak|мушак)\w*\s+(?:o.?stir|ol|yig|ўстир|устир|ол|йиғ|йиг)\w*"
)

# Somebody's child: the children's rules ask it their own way.
_CHILD = re.compile(
    r"(?i)\b(?:o.g.l|ўғл|угл|огл)\w*|\bbola\w*|\bбола\w*|\bсын\w*|\bребен\w*|\bребён\w*"
    r"|\bqiz(?:im|imiz|ingiz)\b|\bқиз(?:им|имиз|ингиз)\b|\bдоч\w*"
)
_AGE = re.compile(r"(?i)\b(\d{1,2})\s*(?:yosh|ёш|йош|лет|год)")

# The doctor's offer, the way Asad put it.
LINE = {
    "uz-latn": (
        "Doktor Sultonbekning o'zlari bilan onlayn yoki oflayn konsultatsiyada gaplashib,"
        " o'zingizga kerakli maslahatlarni olishingiz mumkin."
    ),
    "uz-cyrl": (
        "Доктор Султонбекнинг ўзлари билан онлайн ёки офлайн консультацияда гаплашиб,"
        " ўзингизга керакли маслаҳатларни олишингиз мумкин."
    ),
    "ru": (
        "Нужные советы вы можете получить у самого доктора Султонбека на онлайн или очной"
        " консультации."
    ),
}
OFFER = {
    "uz-latn": (
        "Sizga Telegramda video qo'ng'iroq orqali onlayn konsultatsiya qulay bo'ladimi"
        " yoki oflayn qabulga kela olasizmi?"
    ),
    "uz-cyrl": (
        "Сизга Телеграмда видео қўнғироқ орқали онлайн консультация қулай бўладими"
        " ёки офлайн қабулга кела оласизми?"
    ),
    "ru": (
        "Вам удобнее онлайн-консультация по видеозвонку в Телеграме или сможете приехать"
        " на приём в клинику?"
    ),
}
NAME = {
    "uz-latn": "Ismingiz nima, sizga qanday murojaat qilsam bo'ladi?",
    "uz-cyrl": "Исмингиз нима, сизга қандай мурожаат қилсам бўлади?",
    "ru": "Как вас зовут?",
}

# The doctor's line already said, in whichever words: "o'zlari bilan ...
# konsultatsiyada ... maslahat".
_LINE_SAID = re.compile(
    r"(?i)(?:konsultatsiya|консультаци)\w*[^.!?]{0,80}(?:maslahat|маслаҳат|маслахат|совет)"
    r"|(?:maslahat|маслаҳат|маслахат|совет)\w*[^.!?]{0,80}(?:konsultatsiya|консультаци)"
)

# The questionnaire of an illness and what goes with it -- none of it fits.
_NOT_FOR_IT = re.compile(
    r"(?i)(?:bunday|бундай|такие) (?:holat|ҳолат|холат|состояни)\w*"
    r"|\bsabab(?:i|ini|lari|larini|lar)\b|\bсабаб(?:и|ини|лари|ларини|лар)\b|\bпричин[аыу]?\b"
    r"|nima bezovta|нима безовта|что (?:вас )?беспоко"
    r"|qanaqa shikoyat|қанақа шикоят|какой жалоб"
    r"|qanday yordam|қандай ёрдам|чем (?:могу|можем|я могу) помочь"
    r"|qaysi masala|қайси масала|по какому вопросу|tushunmadim|тушунмадим"
    r"|qachondan beri|қачондан бери|как давно"
    r"|davolanganmisiz|даволанганмисиз|лечились"
    r"|(?:gormon|гормон|dori|дори)[^.!?]{0,30}(?:ichyapsiz|ichganmisiz|ичяпсиз|ичганмисиз)"
    r"|принимаете (?:ли )?(?:гормон|лекарств)"
    r"|yoshingiz|ёшингиз|сколько вам лет"
    r"|videodagi qaysi|видеодаги қайси"
)

# The usual offer -- the clinic first, online named to those far away -- in
# the model's words, and Asad's offer once it was made.
_USUAL_OFFER = re.compile(
    r"(?i)uzoqda|узоқда|далеко|ko.rigiga|кўригига|kela olmasangiz|кела олмасангиз"
    r"|qaysi biri qulay|қайси бири қулай|tavsiya qilamiz|тавсия қиламиз|что вам удобнее"
)
_OFFERED = re.compile(
    r"(?i)(?:telegram|телеграм)\w*[^.!?]{0,40}(?:video|видео)"
    r"|(?:video|видео)\w*[^.!?]{0,40}(?:telegram|телеграм)"
)

_ONLY_ACKNOWLEDGED = re.compile(r"(?i)\W*(?:tushunarli|тушунарли|понятно|yaxshi|яхши|хорошо)\W*")

_ASKS_NAME = re.compile(r"(?i)ismingiz|исмингиз|как вас зовут|ваше имя")


def _said(history: Sequence[ChatMessage] | None, user_message: str) -> list[str]:
    said = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    return [*said, user_message]


def in_conversation(history: Sequence[ChatMessage] | None, user_message: str) -> bool:
    """Weight or muscle is what this adult patient writes about, and nothing
    the doctor treats is told beside it."""
    said = _said(history, user_message)
    if not any(_WANTS.search(s) for s in said):
        return False
    if any(c.pattern.search(s) for c in complaints.CATEGORIES for s in said):
        return False
    if any(_CHILD.search(s) for s in said):
        return False
    return not any(int(a) < 18 for s in said for a in _AGE.findall(s))


def _own(history: Sequence[ChatMessage] | None) -> list[str]:
    return [str(t["content"]) for t in history or [] if t.get("role") == "assistant"]


def note(
    history: Sequence[ChatMessage] | None, user_message: str, script: str | None = None
) -> str:
    """The turn's note to the model, its lines in the patient's alphabet."""
    if not in_conversation(history, user_message):
        return ""
    alphabet = script if script in LINE else "uz-latn"
    return (
        '\n## THE PATIENT WANTS TO PUT ON WEIGHT OR MUSCLE ("MASSA")\n'
        "It is not an illness (the clinic's administrator, 2026-12-18). Never ask what bothers"
        " them, their age, since when, whether they were treated or take hormones; no possible"
        ' causes, no "Bunday holatlar doktorda davolanadi", no "Videodagi qaysi masala". The'
        " order, one step per reply:\n"
        f'1. "{LINE[alphabet]}" -- and in the same reply the name: "{NAME[alphabet]}"\n'
        '2. The place: "<Name>, qayerdansiz?"\n'
        "3. Once the place is told, this offer -- for Tashkent and the regions alike:"
        f' "{OFFER[alphabet]}"\n'
        "Then as usual: online chosen -> day or evening (step 7b); the clinic -> a time (step 8)."
        " Its price is the sport consultation's in SERVICES (500 000 by day); the card id goes only"
        ' in "cards", never into the text. A lesson or a video they were'
        ' promised in a story: you do not have it -- "Bu bo\'yicha administratorimiz aniq aytadi.",'
        " and go on with the step. All of it in the patient's alphabet.\n"
    )


def keep_to_it(
    answer: Answer, history: Sequence[ChatMessage] | None, user_message: str, script: str | None
) -> None:
    """The reply in this conversation: nothing of an illness's questionnaire,
    and the doctor's line with the name question once, the first time."""
    if not in_conversation(history, user_message):
        return
    alphabet = script if script in LINE else "uz-latn"
    left = [
        " ".join(x for x in re.split(r"(?<=[.!?])\s+", m) if not _NOT_FOR_IT.search(x)).strip()
        for m in answer.messages
    ]
    left = [m for m in left if m and not _ONLY_ACKNOWLEDGED.fullmatch(m)]
    own = _own(history)
    if any(_ASKS_NAME.search(t) for t in own) or any(_LINE_SAID.search(t) for t in own):
        if not any(_OFFERED.search(t) for t in own) and any(
            INVITE.search(m) or _USUAL_OFFER.search(m) for m in left
        ):
            # The offer, in Asad's words rather than the clinic-first one.
            kept = [
                " ".join(
                    x
                    for x in re.split(r"(?<=[.!?])\s+", m)
                    if not (INVITE.search(x) or _USUAL_OFFER.search(x))
                ).strip()
                for m in left
            ]
            left = [m for m in kept if m and not _ONLY_ACKNOWLEDGED.fullmatch(m)]
            left.append(OFFER[alphabet])
        answer.messages = left or answer.messages
        return
    if not any(_LINE_SAID.search(m) for m in left):
        at = next((i for i, m in enumerate(left) if _ASKS_NAME.search(m)), len(left))
        left.insert(at, LINE[alphabet])
    if not any(_ASKS_NAME.search(m) for m in left):
        left.append(NAME[alphabet])
    answer.messages = left
