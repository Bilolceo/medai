"""How the reply reads: the greeting and the introduction, the Cyrillic
tidied, one "Tushunarli", no early reassurance -- and when nothing is
said at all."""

import re
from collections.abc import Sequence
from functools import lru_cache

from app.rag.llm import ChatMessage
from app.services import language, small_talk
from app.services.agent.model import Answer, load_profile
from app.services.agent.patterns import same_words
from app.services.doctor_template import to_cyrillic

# A word with Latin letters slipped into Cyrillic ("Oldин").
_MIXED_WORD = re.compile(
    r"\b\w*[a-zA-Z]\w*[а-яёўқғҳА-ЯЁЎҚҒҲ]\w*\b|\b\w*[а-яёўқғҳА-ЯЁЎҚҒҲ]\w*[a-zA-Z]\w*\b"
)

# Kazakh and Kyrgyz letters the model slips into Uzbek Cyrillic:
# "Кундүзги консультация" (2026-12-09, med.uz.ai).
_NOT_UZBEK_CYRILLIC = str.maketrans(
    {
        "ү": "у",
        "Ү": "У",
        "ұ": "у",
        "Ұ": "У",
        "ө": "ў",
        "Ө": "Ў",
        "ә": "а",
        "Ә": "А",
        "ң": "нг",
        "Ң": "НГ",
        "һ": "ҳ",
        "Һ": "Ҳ",
    }
)


def _latin_syllable(found: re.Match[str]) -> str:
    """ "yo'" -> "йў": the "o'"/"g'" is a letter here, not a separator."""
    letter = {"o": "ў", "O": "Ў", "g": "ғ", "G": "Ғ"}[found.group(2)]
    return (to_cyrillic(found.group(1)) if found.group(1) else "") + letter


def tidy_cyrillic(text: str) -> str:
    """Mixed-alphabet words made Cyrillic, and the model's habitual slips:
    the introduction ("администраторииман", "администратори ман"),
    "-tsiya" letter by letter ("консультатсия", "консултация") and letters
    from other Cyrillic alphabets ("Кундүзги")."""
    text = text.translate(_NOT_UZBEK_CYRILLIC)
    # The Latin "o'" and "g'" kept in Cyrillic: "о'злари", "бо'лади".
    text = re.sub(r"(?<=[а-яёўқғҳ])о['‘ʻ’`]|\bо['‘ʻ’`](?=[а-яёўқғҳ])", "ў", text)
    text = re.sub(r"\bО['‘ʻ’`](?=[а-яёўқғҳ])", "Ў", text)
    text = re.sub(r"(?<=[а-яёўқғҳ])г['‘ʻ’`]|\bг['‘ʻ’`](?=[а-яёўқғҳ])", "ғ", text)
    # A Latin syllable with its apostrophe run into Cyrillic: "бор-yo'қлигини"
    # (live, 2026-12-20) -- the apostrophe hides it from _MIXED_WORD.
    text = re.sub(r"\b([a-zA-Z]*)([oOgG])['‘ʻ’`](?=[а-яёўқғҳ])", _latin_syllable, text)
    text = _MIXED_WORD.sub(lambda m: to_cyrillic(m.group(0)), text)
    text = re.sub(r"(?<=[а-яўқғҳ])тсия", "ция", text)
    text = re.sub(r"(?i)\b(конс)ултац", r"\1ультац", text)
    # Live 2026-12-14: the patient's "импилант" echoed back, "қаердандсиз".
    text = re.sub(r"(?i)\b(и)мпилант", r"\1мплант", text)
    text = re.sub(r"(?i)\b(қаерда)ндсиз\b", r"\1нсиз", text)
    text = re.sub(r"(?i)(гидро|варико)т[сц](?=ел)", r"\1ц", text)
    # Live 2026-12-19/20: "Ва алейкум ассалом", "АҚШ долари", "юбурсангиз",
    # the patient's "Олчам" echoed back.
    text = re.sub(r"\b([Аа])лейкум\b", r"\1лайкум", text)
    text = re.sub(r"\b([Aa])leykum\b", r"\1laykum", text)
    text = re.sub(r"\b(АҚШ|АКШ) долари\b", r"\1 доллари", text)
    text = re.sub(r"\b([Юю])бурсангиз", r"\1борсангиз", text)
    text = re.sub(r"\bО(?=лчам)", "Ў", text)
    text = re.sub(r"\bо(?=лчам)", "ў", text)
    # Live 2026-12-20: "Масквада филиалимиз", "Кундизги консультация".
    text = re.sub(r"\b([Мм])асква", r"\1осква", text)
    text = re.sub(r"\b([Кк])ундизги", r"\1ундузги", text)
    # Live 2026-12-24: "лигаентотомия — 12 000 000 сўм", twice in one chat.
    text = re.sub(r"\b([Лл])ига\w{0,3}нтотом", r"\1игаментотом", text)
    return re.sub(r"администратор+(?:и+\s*|\s+)?ман\b", "администраториман", text)


# Whole words of SERVICES and of the rules left in Latin in a Cyrillic reply:
# "ligamentotomiya — 12 000 000 сўм", "Oldin бошқа докторга" (live, 2026-12-15:
# one Cyrillic reply in eight). Small letters only, and the capitalised words
# listed: a name, a brand, "CityMed", "Micro-TESE", a link stay as they are.
_LATIN_SLIP = re.compile(
    r"(?<![\w@./:#'‘ʻ’`-])(?:[a-z][a-z'‘ʻ’`]{2,}"
    r"|(?:Oldin|Mayli|Unda|Yaxshi|Kunduzgi|Kechki|Tushunarli|Rahmat|Bugun|Ertaga|Boshqa|Doktor"
    r"|Falloprotez|Ligamentotomiya|Kompleks|Skrotoplastika|Varikotsele|Gidrotsele|Denervatsiya"
    r"|Selektiv|Toshkent|Manzil|To['‘ʻ’`]lov|To['‘ʻ’`]lab))(?![\w@/'‘ʻ’`-]|:\S|\.\w)"
)
# A colon then a space ends a word ("Тўлов учун karta: 9860 …", live, 2026-12-20);
# a colon run on is a link's ("https://").


# A capitalised Latin word opening a sentence that goes on in Cyrillic:
# "Videodagi қайси масала бўйича ёзяпсиз?" (live, 2026-12-19). Not the
# services patients know by their Latin names.
_LATIN_OPENING = re.compile(
    r"(?:^|(?<=[.!?]\s))(?!(?:Telegram|WhatsApp|Instagram|Direct|Zoom|Google|YouTube|City)\b)"
    r"[A-Z][a-z'‘ʻ’`]{2,}(?=[,]?\s+[а-яёўқғҳА-ЯЁЎҚҒҲ])",
    re.MULTILINE,
)


def latin_slips_to_cyrillic(text: str) -> str:
    if not re.search(r"[а-яёўқғҳ]{3}", text, re.IGNORECASE):
        return text  # a bubble wholly in Latin is the alphabet guard's business
    text = _LATIN_OPENING.sub(lambda m: to_cyrillic(m.group(0)), text)
    return _LATIN_SLIP.sub(lambda m: to_cyrillic(m.group(0)), text)


# The model writing the card into the text ("📎 op:denervatsiya"): the card
# goes as a picture, its id or caption never as words.
# "165 000 сўм. 📎 day" in the middle of a line too (model check, 2026-12-24).
_CARD_IN_TEXT = re.compile(
    r"(?m)^[ \t]*📎.*$|[ \t]*📎[ \t]*(?:op:[\w-]+|(?:day|evening|sport)\b)?|\bop:[\w-]+"
)

# "op:varikosele — 4 500 000 so'm" was sent as "— 4 500 000 so'm" (live,
# 2026-12-17): an id in front of its price is the operation's name there.
_CARD_PRICED = re.compile(r"(?i)\bop:([\w-]+)(?=\s*(?:[—–:-]|narxi|нархи|операция|operatsiya))")
_NAMES = {
    "varikosele": ("Varikosele", "Варикоцеле"),
    "gidrotsele": ("Vodyanka (gidrotsele)", "Водянка (гидроцеле)"),
    "skrotoplastika": ("Skrotoplastika", "Скротопластика"),
    "ligamentotomiya": ("Ligamentotomiya", "Лигаментотомия"),
    "kompleks": ("Kompleks operatsiya", "Комплекс операция"),
    "falloprotez": ("Falloprotez (1 komponentli)", "Фаллопротез (1 компонентли)"),
    "falloprotez-uch": ("Falloprotez (3 komponentli)", "Фаллопротез (3 компонентли)"),
    "micro-tese": ("Micro-TESE", "Micro-TESE"),
    "denervatsiya": ("Selektiv denervatsiya", "Селектив денервация"),
}


def without_card_text(message: str, script: str | None = None) -> str:
    def name(found: re.Match[str]) -> str:
        names = _NAMES.get(found.group(1).lower())
        return names[script in ("uz-cyrl", "ru")] if names else ""

    named = _CARD_PRICED.sub(name, message)
    return re.sub(r"\n{3,}", "\n\n", _CARD_IN_TEXT.sub("", named)).strip()


def said_once(answer: "Answer") -> None:
    """The same bubble twice in one reply: "Bu holat qachondan beri bor?" and
    again "Bu holat qachondan beri bor?" (live, 2026-12-17)."""
    kept: list[str] = []
    for message in answer.messages:
        if not any(same_words(message, k) for k in kept):
            kept.append(message)
    answer.messages = kept


# The introduction in the rules, per alphabet: "Men doktor ... ismim D."
_INTRO_IN_RULES = {
    "uz-latn": r"Men doktor [^\"]+?ismim \w+\.",
    "uz-cyrl": r"Мен доктор [^\"]+?исмим \w+\.",
    "ru": r"Я администратор [^\"]+?зовут \w+\.",
}

_INTRODUCED = re.compile(r"(?i)administratoriman|администраториман|я администратор")

# However it is spelt: "Ассалам алейкум", "Asalom aleykum", "Ассалоому"
# got "Ассалому алайкум" back instead of the answer to a greeting (live,
# 2026-12-18..20, five chats). Not "salomatlik" (health).
_GREETS = re.compile(
    r"(?i)\b(?:a?s{1,2}[oa]?l[oa]{1,2}m(?!at)|а?с{1,2}[оа]?л[оа]{1,2}м(?!ат)|slm\b|слм\b|здравств|привет)"
)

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


def with_introduction(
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


# The whole sentence, however its one long word is spelt.
_INTRO_SENTENCE = re.compile(
    r"(?i)(?:men doktor|мен доктор|я администратор)[^.!?\n]{0,80}?(?:ismim|исмим|зовут)\s+\w+\.?\s*"
)


def one_introduction(answer: "Answer") -> None:
    """Introduced once in a reply: "Мен доктор … исмим D." came in two bubbles
    running, the second spelt "администратороман" and so not recognised as one
    (live, 2026-12-14, twice)."""
    seen = False
    kept = []
    for message in answer.messages:

        def once(match: re.Match[str]) -> str:
            nonlocal seen
            again, seen = seen, True
            return "" if again else match.group(0)

        left = _INTRO_SENTENCE.sub(once, message).strip()
        if left:
            kept.append(left)
    answer.messages = kept


# Half an introduction: "Ва алайкум ассалом. Исмим D." (2026-12-07, the
# doctor: "мен доктор Султонбекнинг администраториман" was left out).
_HALF_INTRO = re.compile(r"(?i)(?<!, )\b(?:ismim|исмим|меня зовут) D\b\.?")


def complete_introduction(answer: "Answer", profile: str) -> None:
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


def drop_early_reassurance(answer: "Answer") -> None:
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


_ACKNOWLEDGED = re.compile(r"(?i)^\s*(?:tushunarli|тушунарли|понятно)\s*[.,!]?\s*")

_ACKNOWLEDGED_INSIDE = re.compile(r"(?i)(?<=[.!?])\s+(?:tushunarli|тушунарли|понятно)\s*[.!]\s*")


def one_acknowledgement(answer: "Answer") -> None:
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


# The doctor's farewell (rules: "rahmat" at the end gets "Sog' bo'ling!").
_FAREWELL = re.compile(r"(?i)sog['‘ʻ’`]? bo['‘ʻ’`]?ling|соғ бўлинг|будьте здоровы")


def stays_silent(message: str, history: Sequence[ChatMessage]) -> bool:
    """Nothing to say back: a 👍, "ok" or "rahmat" after the farewell, or
    after the answer to the acknowledgement before it -- so two "ok"s do
    not become a conversation of their own. Every other acknowledgement is
    the agent's to answer: the rules say "Sog' bo'ling!" to a "rahmat", and
    remind of the receipt once."""
    if not small_talk.is_acknowledgement(message):
        return False
    turns = list(history)
    last = next((i for i in range(len(turns) - 1, -1, -1) if turns[i]["role"] == "assistant"), None)
    if last is None:
        return False
    if _FAREWELL.search(str(turns[last]["content"])):
        return True
    before = next((t for t in reversed(turns[:last]) if t["role"] == "user"), None)
    return before is not None and small_talk.is_acknowledgement(str(before["content"]))


def foreign_bubbles(answer: "Answer", script: str) -> bool:
    return any(language.foreign_alphabet(m, script) for m in answer.messages)


def intro_alone(answer: "Answer") -> None:
    """The introduction is its own bubble: "…, ismim D.\nTushunarli. …" in one
    (2026-12-09) reads as a wall of text."""
    first = answer.messages[0] if answer.messages else ""
    found = re.search(r"(?i)(?:ismim|исмим|меня зовут) D\.", first)
    if found and first[found.end() :].strip():
        answer.messages[0:1] = [first[: found.end()].strip(), first[found.end() :].strip()]
