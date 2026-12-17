"""A man who writes that he is drawn to men, and asks whether it harms him.

He was taken through the questionnaire of an illness -- since when, treated
before, "бундай хоҳишлар психологик омиллар, одат билан боғлиқ" -- and his
second "зарари йўқми?" got "қаердансиз?" (live, 2026-12-17). It is not a
complaint: no causes, no history of it, no judgement. The doctor answers the
health question himself."""

import re
from collections.abc import Sequence

from app.rag.llm import ChatMessage
from app.services.agent.model import Answer

_SAID = re.compile(
    r"(?i)\berkak(?:lar)?(?:ni|ga)\b[^.!?\n]{0,40}(?:qiziq|moyil|[xh]o[xh]ish|yoqtir|ko.rsam)"
    r"|\berkak(?:lar)?\s+bilan\b[^.!?\n]{0,30}(?:birga|yot|aloqa|seks|jinsiy)"
    r"|\bэркак(?:лар)?(?:ни|га)\b[^.!?\n]{0,40}(?:қизиқ|кизик|мойил|[хҳ]о[хҳ]иш|ёқтир|к[ўу]рсам)"
    r"|\bэркак(?:лар)?\s+билан\b[^.!?\n]{0,30}(?:бирга|ёт|алоқа|алока|секс|жинсий)"
    r"|\b(?:gey|гей|gomoseks\w*|гомосекс\w*|biseks\w*|бисекс\w*)\b"
    r"|(?:тянет|влеч[её]т|влечение)\s+к\s+(?:мужчин|парн)|секс\w*\s+с\s+мужчин"
)

_CAUSES = re.compile(
    r"(?i)psi[xh]olog|asab|gormon|\bodat\b|sabab|kasallik|davola"
    r"|психолог|асаб|гормон|\bодат\b|сабаб|касаллик|давола|привычк|причин|болезн|лечи|лечен|нерв"
)
_HISTORY = re.compile(
    r"(?i)qachondan|qancha vaqt|ko.rinib|dori ich|yoshingiz|nech\w* yosh"
    r"|қачондан|қанча вақт|кўриниб|дори ич|ёшингиз|неч\w* ёш|как давно|лечились|сколько вам лет"
)
_LINE = {
    "uz-latn": "Savolingizga doktorning o'zi konsultatsiyada javob beradi.",
    "uz-cyrl": "Саволингизга докторнинг ўзи консультацияда жавоб беради.",
    "ru": "На ваш вопрос ответит сам доктор на консультации.",
}
_OFFER = {
    "uz-latn": "Konsultatsiyaga yozib qo'yaymi?",
    "uz-cyrl": "Консультацияга ёзиб қўяйми?",
    "ru": "Записать вас на консультацию?",
}


def told_privately(message: str) -> bool:
    return bool(_SAID.search(message))


def in_conversation(history: Sequence[ChatMessage] | None, user_message: str) -> bool:
    said = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    return any(told_privately(t) for t in [*said, user_message])


def private_note(history: Sequence[ChatMessage] | None, user_message: str) -> str:
    if not in_conversation(history, user_message):
        return ""
    note = (
        "\n## THE PATIENT TOLD YOU ABOUT HIS PRIVATE LIFE\nIt is not an illness or a complaint:"
        ' never causes (psychological, habit, hormones, nerves), never "davolanadi", no question'
        " about his age, since when or whether he was treated, no judgement, no word of his"
        " repeated back, no advice of your own."
    )
    if told_privately(user_message):
        return note + (
            f' Say calmly "{_LINE["uz-latn"]}" and ask "{_OFFER["uz-latn"]}" -- in his alphabet,'
            " nothing more.\n"
        )
    return note + (
        " He wants the consultation: the name, the place, then the offer as usual. He does not:"
        " no pressure. A complaint of another kind he tells of is handled as usual.\n"
    )


# "Бундай ҳолатлар докторда даволанади", once his name and place were told
# (model check, 2026-12-17).
_TREATED_HERE = re.compile(
    r"(?i)(?:bunday|бундай) (?:holat|ҳолат|холат|xohish|хоҳиш)|psi[xh]olog|психолог"
)
_A_COMPLAINT = re.compile(
    r"(?i)ereksi|erekts|og.?ri|shish|qich|bo.?shan|tosh|prosta|farzand|varik|эрекци|о[ғг]ри|шиш"
    r"|[қк]ич|б[ўу]шан|тош\b|проста|фарзанд|варик|бол[ие]т|боль"
)


def not_an_illness(
    answer: Answer, history: Sequence[ChatMessage], user_message: str, script: str | None
) -> None:
    """The reply to the message that tells it: the doctor answers, and the offer.
    Later on, nothing of his is called a condition, until he tells of a complaint."""
    if not told_privately(user_message):
        said = [str(t["content"]) for t in history if t.get("role") == "user"]
        if not in_conversation(history, user_message) or any(
            _A_COMPLAINT.search(t) for t in [*said, user_message]
        ):
            return
        left = [
            " ".join(
                x for x in re.split(r"(?<=[.!?])\s+", m) if not _TREATED_HERE.search(x)
            ).strip()
            for m in answer.messages
        ]
        answer.messages = [m for m in left if m] or answer.messages
        return
    kept = []
    for message in answer.messages:
        rest = " ".join(
            x
            for x in re.split(r"(?<=[.!?])\s+", message)
            if not (_CAUSES.search(x) or _HISTORY.search(x))
        ).strip()
        if rest:
            kept.append(rest)
    alphabet = script if script in _LINE else "uz-latn"
    answers = re.compile(
        r"(?i)(?:doktor|доктор|врач)[^.!?]{0,60}(?:javob|ayt|жавоб|айт|ответ|скаж)"
    )
    if not any(answers.search(m) for m in kept):
        kept.append(_LINE[alphabet])
    if not any("?" in m for m in kept):
        kept.append(_OFFER[alphabet])
    answer.messages = kept
    answer.cards = []
