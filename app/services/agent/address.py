"""The clinic's address: the one the rules give, in a message of its own.

"CityMed, Farobiy 415, Novza metro yonida" was wrong (the doctor's side,
2026-12-16: near Beruniy metro, Shayxontohur) -- and it stands in the history
of every conversation it was sent to, where the model may copy it from.

The dashboard's own address box comes first ("dashboarddan to'g'irlab
bo'lmasa, nima keragi bor", 2026-12-16): what is typed there is what patients
are told, except the known wrong one."""

import re
from collections.abc import Sequence
from functools import lru_cache

from app.rag.llm import ChatMessage
from app.services.agent.model import Answer, load_profile
from app.services.agent.patterns import same_words

_IN_RULES = {
    "uz-latn": r"Manzil: Toshkent[^\"]+?yaqin\.",
    "uz-cyrl": r"Манзил: Тошкент[^\"]+?яқин\.",
    "ru": r"Адрес: Ташкент[^\"]+?Беруни\.",
}
_OLD = re.compile(r"(?i)novza|farobiy|новза|фаробий|фараби")
_LABEL = {"uz-latn": "Manzil", "uz-cyrl": "Манзил", "ru": "Адрес"}
_HERE = re.compile(r"(?i)shayxontohur|шайхонтоҳур|шайхантаур")


@lru_cache
def address(profile: str, script: str) -> str | None:
    found = re.search(_IN_RULES[script], load_profile(profile)[0])
    return re.sub(r"\s+", " ", found.group(0)) if found else None


# The place the rules name, as the clinic typed it: "Toshkent shaxar
# Shayhontohur tumani City med|Ferti Centr". The rules say it in three
# languages, so theirs is used -- unless a house number or another landmark
# was added.
_SAME_PLACE = re.compile(r"(?i)^(?=.*shay[xh]onto[xh]ur)(?=.*city ?med)(?=.*ferti)[^\d]*$")


def from_dashboard(typed: str, landmark: str) -> str:
    """The dashboard's address and landmark boxes as one line."""
    place = re.sub(r"\s+", " ", typed).strip(" .")
    near = re.sub(r"\s+", " ", landmark).strip(" .")
    if not place or _OLD.search(place):
        return ""
    if not near or _OLD.search(near):
        return place
    if _SAME_PLACE.search(place) and re.search(r"(?i)berun", near):
        return place
    return f"{place}. Mo'ljal: {near}"


def typed_address(profile: str, typed: str) -> str:
    """The dashboard's address when it says something the rules do not."""
    place = re.sub(r"(?i)^\s*(?:manzil|манзил|адрес)\w*\s*:\s*", "", typed).strip()
    place = re.sub(r"\s+", " ", place)
    if not place or _OLD.search(place):
        return ""
    if _SAME_PLACE.search(place) and "Mo'ljal" not in place:
        return ""
    known = [address(profile, script) or "" for script in _IN_RULES]
    if any(same_words(place, re.sub(r"^\w+:\s*", "", k)) for k in known):
        return ""
    return place if place[-1] in ".!" else place + "."


def address_note(profile: str, typed: str) -> str:
    place = typed_address(profile, typed)
    if not place:
        return ""
    return (
        "\n## THE CLINIC'S ADDRESS (set by the clinic; it replaces the one in the rules)\n"
        f'"Manzil: {place}" -- these exact words, as a message of its own.\n'
    )


def _line(profile: str, script: str | None, typed: str) -> str | None:
    place = typed_address(profile, typed)
    if place:
        return _LABEL.get(script or "uz-latn", "Manzil") + ": " + place
    return address(profile, script if script in _IN_RULES else "uz-latn")


def without_old_address(
    turns: Sequence[ChatMessage], profile: str, script: str | None, typed: str = ""
) -> list[ChatMessage]:
    """The conversation as the model reads it: our own earlier replies with the
    right address where the wrong one stood, so there is nothing to copy it from."""
    clean: list[ChatMessage] = []
    for turn in turns:
        text = str(turn["content"])
        if turn.get("role") == "assistant" and _OLD.search(text):
            said = Answer(messages=text.split("\n\n"))
            right_address(said, profile, script, typed)
            turn = ChatMessage(role="assistant", content="\n\n".join(said.messages))
        clean.append(turn)
    return clean


def correct_old_address(
    answer: Answer, own: Sequence[str], profile: str, script: str | None, typed: str = ""
) -> None:
    """Somebody who was given the wrong address gets the right one with the next
    reply, asked or not, once: they may already be on their way to the other one."""
    line = _line(profile, script, typed)
    place = typed_address(profile, typed)

    def right(text: str) -> bool:
        return bool(_HERE.search(text) or (place and place in text))

    wrong = [i for i, text in enumerate(own) if _OLD.search(text)]
    if line is None or not wrong or any(right(text) for text in own[wrong[-1] + 1 :]):
        return
    if not answer.messages or any(right(message) for message in answer.messages):
        return
    # Before the question, which stays the last thing said.
    at = len(answer.messages) - ("?" in answer.messages[-1])
    answer.messages.insert(at, line)


# "Manzil qayerda?" beside a price and "qanday bog'lansam bo'ladi?": three ad
# buttons in one message, and the address was the one left out (model check,
# 2026-12-17). "Manzilim ..." is the patient's own.
ASKS_ADDRESS = re.compile(
    r"(?i)\b(?:manzil(?!im)|adres(?!im)|lokats|lokasi|joylashgan|qayerdasiz|qatdasiz)\w*"
    r"|\bma\s?zil\w*"
    r"|\b(?:klinika\w*|shifoxona\w*)\s+qa(?:ye|e)r|\bqa(?:ye|e)rga\s+(?:kel|bor)"
    # "Qayerda qoyasiz" -- where the operation is done (live, 2026-12-17).
    r"|\bqa(?:ye|e)rda\s+(?:qo\W?y|qil|bo\W?la|joylash|operats|qabul)"
    r"|\b[қк]аерда\s+(?:[қк][ўу]й|[қк]ил|б[ўу]ла|жойлаш|операц|[қк]абул)"
    r"|^\W*qa(?:ye|e)rga\W*$"
    r"|\b(?:манзил(?!им)|адрес(?!им)|локац|жойлашган|[қк]аердасиз)\w*"
    r"|\bклиника\w*\s+[қк]аер|\b[қк]аерга\s+(?:кел|бор)|^\W*[қк]аерга\W*$"
    r"|где вы (?:находитесь|расположен)|куда (?:приехать|подъехать|приходить)"
)


def address_when_asked(
    answer: Answer, user_message: str, profile: str, script: str | None, typed: str = ""
) -> None:
    """The address asked in this message is in the reply, whatever else was asked."""
    line = _line(profile, script, typed)
    place = typed_address(profile, typed)
    if line is None or not answer.messages or not ASKS_ADDRESS.search(user_message):
        return
    if any(_HERE.search(m) or (place and place in m) for m in answer.messages):
        return
    at = len(answer.messages) - (answer.messages[-1].rstrip().endswith("?"))
    answer.messages.insert(at, line)


def right_address(answer: Answer, profile: str, script: str | None, typed: str = "") -> None:
    place = typed_address(profile, typed)
    line = _line(profile, script, typed)
    if line is None:
        return
    messages: list[str] = []
    given = False
    for message in answer.messages:
        if not (_OLD.search(message) or _HERE.search(message) or (place and place in message)):
            messages.append(message)
            continue
        before: list[str] = []
        after: list[str] = []
        # The address is two sentences; its own full stop is not a break.
        text = message.replace(line, "\0")
        if place:
            text = text.replace(f"Manzil: {place}", "\0")
        found = False
        for sentence in re.split(r"(?<=[.!?\0])\s+", text):
            if (
                "\0" in sentence
                or (place and place in sentence)
                or _OLD.search(sentence)
                or _HERE.search(sentence)
            ):
                found = True
            elif found and re.search(r"(?i)beruniy|беруний|беруни", sentence):
                continue  # the rest of the address, in the model's own words
            else:
                (after if found else before).append(sentence)
        messages += [" ".join(before)] if before else []
        if not given:
            messages.append(line)
            given = True
        messages += [" ".join(after)] if after else []
    answer.messages = messages
