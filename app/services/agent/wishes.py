"""What a patient says that changes what the next reply is, marked by the
doctor's side on 2026-12-17.

"Bugun kelib tekshirilsam bo'ladimi?" was answered "Ha, bugun kelishingiz
mumkin ... nima bezovta qilyapti?": "bugun 15:00 da bo'sh joy bor ekan, shu
vaqtga kela olasizmi, deb yozsin".

"Kartam yo'q, pul tashlay olmayman" was handed to the administrator and then
got the card number again: "unda offline konsultatsiyaga keling, desin"."""

import re
from collections.abc import Sequence
from datetime import datetime, timedelta

from app.rag.llm import ChatMessage
from app.services.agent.model import Answer
from app.services.agent.patterns import A_TIME, CARD_NUMBER, times_in
from app.services.agent.safety import COMPLAINT_ABOUT_US

ASKS_TO_COME = re.compile(
    r"(?i)\b(?:(?P<today>bugun|бугун|сегодня)|(?P<tomorrow>ertaga|эртага|завтра))\w*\b"
    r"[^.!?\n]{0,40}?\b(?:kel(?:s|ib|a)|bor(?:s|ib|a)|кел(?:с|иб|а)|бор(?:с|иб|а)"
    r"|прийти|приехать|подойти|подъехать)\w*"
    r"[^.!?\n]{0,30}?(?:mumkin|bo.?lad|мумкин|бўлад|булад|болад|можно|\?)"
    r"|(?:можно|могу)[^.!?\n]{0,20}(?:(?P<today2>сегодня)|(?P<tomorrow2>завтра))"
    r"[^.!?\n]{0,20}(?:прийти|приехать|подойти|подъехать)"
    r"|(?:можно|могу)[^.!?\n]{0,20}(?:прийти|приехать|подойти|подъехать)[^.!?\n]{0,20}"
    r"(?:(?P<today3>сегодня)|(?P<tomorrow3>завтра))"
)

_CANNOT_PAY = re.compile(
    r"(?i)(?:karta\w*|plastik\w*)\s+(?:yo.?q|yo?de|yoq|yo.?qol)"
    r"|(?:карта\w*|пластик\w*)\s+(?:й[ўу][қк]|ёк|йок)"
    r"|(?:pul\w*|to.?lov\w*|to.?la[by]?)\s+(?:\w+\s+)?\w*(?:olma(?:y|s)|olmi|omi?ma|lma(?:y|s)ma)\w*"
    r"|(?:пул\w*|тўлов\w*|тулов\w*|тўла[бй]?|тула[бй]?)\s+(?:\w+\s+)?\w*(?:олма(?:й|с)|олми|оми?ма)\w*"
    r"|\btash(?:lay|lo|o)\w*(?:olmay|lmay|mima|lmima)\w*"
    r"|нет карт|не могу (?:оплатить|перевести|заплатить)"
)

_WILL_PAY = re.compile(
    r"(?i)karta\w*\s+raqam|карта\w*\s+рақам|номер карты|qayerga\s+(?:to.?la|tashla|o.?tkaz)"
    r"|(?:to.?lay|tashlay|o.?tkaza)man\b|(?:тўлай|ташлай|ўтказа)ман\b|\boplachu|оплачу|переведу"
    r"|to.?ladim|tashladim|тўладим|ташладим|оплатил"
)

_RECEIPT = re.compile(r"(?i)\bchek(?!l)|\bчек(?!л)")

_BOOKED = re.compile(
    r"(?i)qayd (?:et|qil)|yozib qo.y(?:di|ildi)|yozildingiz|band qil"
    r"|қайд (?:эт|қил)|ёзиб қў(?:й|йил)ди|ёзилдингиз|банд қил|записал[аи]?\b|вы записаны"
)

_CONFIRMS = {
    "uz-latn": "Administratorimiz bog'lanib, vaqtni tasdiqlaydi.",
    "uz-cyrl": "Администраторимиз боғланиб, вақтни тасдиқлайди.",
    "ru": "Администратор свяжется с вами и подтвердит время.",
}

_TO_THE_CLINIC = {
    "uz-latn": "Unda klinikaga, offline konsultatsiyaga keling. Qaysi kuni kela olasiz?",
    "uz-cyrl": "Унда клиникага, офлайн консультацияга келинг. Қайси куни кела оласиз?",
    "ru": "Тогда приходите на консультацию в клинику. В какой день вы сможете прийти?",
}


def day_asked(user_message: str, now: datetime) -> datetime | None:
    """The day the patient asks to come on, when it is today or tomorrow."""
    found = ASKS_TO_COME.search(user_message)
    if found is None:
        return None
    return now + timedelta(days=1 if any(found[f"tomorrow{n}"] for n in ("", "2", "3")) else 0)


# "Сешанба кунига абеддан кейинги вактга кабул кила оласизми", "сешанба куни
# соат 15.00 да Тошкентга келамиз" got "сешанба куни 15:00 да қабул йўқ" and
# the complaint question, and the administrator booked the family by hand
# (live, 2026-12-20; the doctor's side: "joy bor yoki joy yo'q deb yozadi,
# konsultatsiya olmayapti"). A weekday named with coming is a day asked for,
# like "bugun" and "ertaga".
_WEEKDAYS = (
    r"dushanba|душанба|понедельник",
    r"seshanba|сешанба|вторник",
    r"chorshanba|чоршанба|сред[аыу]",
    r"payshanba|пайшанба|четверг",
    r"juma|жума|пятниц[аыу]",
    r"shanba|шанба|суббот[аыу]",
)
_WEEKDAY = re.compile(
    r"(?i)\b(?:" + "|".join(f"(?P<d{n}>{w})" for n, w in enumerate(_WEEKDAYS)) + r")\w*"
)
_TO_COME = re.compile(
    r"(?i)\bkel(?!di|gan\b|ganman|gandim)\w*|\bbor(?:aman|amiz|sam|sak|ib|ay|a\s+ol)\w*"
    r"|\bqabul\w*|\bnavbat\w*|\byoz(?:ib\s+qo|il|ing|vor)\w*|\bbo.?sh\s+(?:joy|vaqt)\w*"
    r"|\bкел(?!ди|ган\b|ганман|гандим)\w*|\bбор(?:аман|амиз|сам|сак|иб|ай|а\s+ол)\w*"
    r"|\b[қк]абул\w*|\bнавбат\w*|\bёз(?:иб\s+[қк]|ил|инг|вор)\w*|\bб[ўу]ш\s+(?:жой|ва[қк]т)\w*"
    r"|прид|прийти|приехать|подойти|подъехать|приед|запис|при[её]м|свободн"
)
# "Seshanba kuni kela olmayman", "seshanba band": that day is not wanted.
_NOT_THEN = re.compile(
    r"(?i)olmay|ololmay|bo.?lmay|bandman|ishim\s+bor|emas\b|олмай|ололмай|б[ўу]лмай|бандман"
    r"|ишим\s+бор|эмас\b|не\s+смог|не\s+могу|занят"
)
_AFTERNOON = re.compile(
    r"(?i)(?:abed|obed|tush|peshin|абед|обед|туш|пешин)\w*\s+(?:dan\s+|дан\s+)?(?:keyin|кейин)\w*"
    r"|после\s+обеда|днём|днем"
)
# "Тошкентга соат 15:00 да келамиз", "yetib kelaman", "приедем в 15:00": the
# hour they name is when they reach the city, not the clinic -- that very slot
# is too early (2026-12-20, real model: arriving 15:00 was offered 15:00).
_ARRIVE = re.compile(
    r"(?i)(?:toshkent|тошкент)\w*\s+(?:\S+\s+){0,4}?(?:kel|кел)\w*"
    r"|(?:yetib|етиб)\s+(?:kel|кел)\w*"
    r"|при[её]д|прилет|прилёт|прибыва|поезд|самол[её]т|poyezd|poezd|samolyot"
)


def names_a_day(user_message: str) -> bool:
    """The patient asks to come on a day they name -- today, tomorrow or a weekday."""
    if ASKS_TO_COME.search(user_message):
        return True
    return bool(
        _WEEKDAY.search(user_message)
        and _TO_COME.search(user_message)
        and not _NOT_THEN.search(user_message)
    )


def wanted_visit(user_message: str, now: datetime) -> tuple[datetime, str | None] | None:
    """The day the patient asks to come on and the earliest hour they named
    ("15:00", "abeddan keyin" = 13:00), or None."""
    day = day_asked(user_message, now)
    if day is None:
        if not names_a_day(user_message):
            return None
        found = _WEEKDAY.search(user_message)
        assert found is not None
        weekday = next(n for n in range(len(_WEEKDAYS)) if found[f"d{n}"])
        day = now + timedelta(days=(weekday - now.weekday()) % 7)
    hours = sorted(times_in(user_message))
    after = hours[0] if hours else ("13:00" if _AFTERNOON.search(user_message) else None)
    return day, after


_YES = re.compile(
    r"(?i)^\W*(?:ha|xa|xo.?p|hop|mayli|boraman|boramiz|kelaman|kelamiz|bo.?ladi|yaxshi|ok|albatta"
    r"|ҳа|ха|хў?о?п|майли|бораман|борамиз|келаман|келамиз|бўлади|болади|яхши|ок|албатта"
    r"|да|хорошо|приду|подойд[её]т|договорились)\b"
)
_BUT = re.compile(r"(?i)\?|yo.?q\b|йў?у?[қк]\b|\bнет\b|lekin|лекин|keyin|кейин|boshqa|бошқа|\bно\b")


def agreed_time(history: Sequence[ChatMessage] | None, user_message: str) -> str | None:
    """ "Ha, boraman" to the one time just offered: that time. The price and the
    card come next; the questionnaire started there instead, and the visit the
    patient had agreed to was never booked (model check, 2026-12-17)."""
    turns = list(history or [])
    if not turns or turns[-1].get("role") != "assistant":
        return None
    last = str(turns[-1]["content"])
    times = times_in(" ".join(m.group(0) for m in A_TIME.finditer(last)))
    if len(times) != 1 or "?" not in last or CARD_NUMBER.search(last):
        return None
    if len(user_message.split()) > 6 or not _YES.search(user_message) or _BUT.search(user_message):
        return None
    return times.pop()


def cannot_pay(patient: Sequence[str]) -> bool:
    """Said in the patient's last few messages, and not taken back since."""
    for text in reversed(list(patient)[-5:]):
        if _CANNOT_PAY.search(text):
            return True
        if _WILL_PAY.search(text):
            return False
    return False


# "Pulni kelganda beraman, yozib qo'ying 901234567" got "Qayd qilaman, qabulda
# to'lov qilasiz" (model check, 2026-12-17): the time is held by the 50%.
PAYS_ON_ARRIVAL = re.compile(
    r"(?i)(?:kelgan(?:da|imda|dan)|kelib|borgan(?:da|imda)|borib|joyi(?:da)?|o.sha yerda)\s+"
    r"(?:\w+\s+)?(?:to.la(?:y|sam|b)|ber(?:a|sam)|qilaman)\w*"
    r"|(?:келган(?:да|имда)|келиб|борган(?:да|имда)|бориб|жойида)\s+(?:\w+\s+)?"
    r"(?:т[ўу]ла(?:й|сам|б)|бер(?:а|сам)|қиламан|киламан)\w*"
    r"|(?:оплачу|заплачу|оплата|отдам)[^.!?]{0,20}(?:на месте|при[её]ме|в клинике|когда приду)"
    r"|(?:на месте|когда приду)[^.!?]{0,20}(?:оплач|заплач|отдам)"
)
_PAY_THERE = re.compile(
    r"(?i)(?:qabulda|kelganda|kelganingizda|klinikada|joyida|o.sha yerda)\s+"
    r"(?:\w+\s+)?to.l(?:ov|ay)"
    r"|(?:қабулда|келганда|келганингизда|клиникада|жойида)\s+(?:\w+\s+)?т[ўу]л(?:ов|ай)"
    r"|(?:оплатите|оплата) (?:на месте|на при[её]ме|в клинике)"
)
_HELD_BY_THE_HALF = {
    "uz-latn": "Vaqt konsultatsiyaning 50% oldindan to'langanda band qilinadi,"
    " qolgan qismi qabul kuni to'lanadi.",
    "uz-cyrl": "Вақт консультациянинг 50% олдиндан тўланганда банд қилинади,"
    " қолган қисми қабул куни тўланади.",
    "ru": "Время закрепляется после предоплаты 50% консультации,"
    " остальное оплачивается в день приёма.",
}


def held_by_the_half(answer: Answer, user_message: str, script: str | None) -> None:
    """Paying on arrival is neither agreed to nor booked; the 50% is explained."""
    if not PAYS_ON_ARRIVAL.search(user_message):
        return
    if answer.lead is not None:
        answer.lead.pop("at", None)
        answer.lead["note"] = f"OLDINDAN TO'LAMAGAN. {answer.lead.get('note', '')}".strip()
    kept = []
    for message in answer.messages:
        rest = " ".join(
            x
            for x in re.split(r"(?<=[.!?])\s+", message)
            if "50" in x or not (_BOOKED.search(x) or _PAY_THERE.search(x))
        ).strip()
        if rest:
            kept.append(rest)
    if not any(re.search(r"50 ?%", m) for m in kept):
        kept.insert(0, _HELD_BY_THE_HALF.get(script or "uz-latn", _HELD_BY_THE_HALF["uz-latn"]))
    answer.messages = kept[:4]


def wish_notes(
    history: Sequence[ChatMessage] | None,
    user_message: str,
    now: datetime,
    slots: Sequence[datetime],
    booked: bool,
) -> str:
    """What the model is told about this message."""
    patient = [str(t["content"]) for t in history or [] if t.get("role") == "user"]
    patient.append(user_message)
    if cannot_pay(patient) and not COMPLAINT_ABOUT_US.search(user_message):
        return (
            "\n## THE PATIENT CANNOT PAY BY CARD\nNo card number, no receipt, and not"
            ' "administratorimiz aytadi": invite them to the consultation AT THE CLINIC instead'
            ' ("Unda klinikaga, offline konsultatsiyaga keling.") and ask which day they can come.'
            " A clinic visit whose day and time they already agreed to in this conversation stays:"
            " do not ask the day again -- say they may come at that time and ask their number."
            " Once a day and time are agreed and the number is there, record a lead with the"
            ' note "kartasi yo\'q, oldindan to\'lamagan" and no "at": they are NOT booked, never'
            ' say so -- "Administratorimiz bog\'lanib, vaqtni tasdiqlaydi."\n'
        )
    if PAYS_ON_ARRIVAL.search(user_message) and not COMPLAINT_ABOUT_US.search(user_message):
        return (
            "\n## THE PATIENT WANTS TO PAY ON ARRIVAL\nNot agreed to and not booked: say calmly"
            " that the time is held by the 50% paid ahead, that it is part of the consultation"
            " price and the rest is paid on the day. No pressure. With their number there, record a"
            ' lead with no "at" and say the administrator will contact them; else go on with'
            " the next step.\n"
        )
    agreed = None if booked else agreed_time(history, user_message)
    if agreed is not None:
        return (
            f"\n## THE PATIENT AGREED TO {agreed}\nDo step 9 in this reply, on the day you offered:"
            " the booking line, the price with the 50%, the card and the receipt, and the"
            " consultation card. No complaint, age or place now; when the name is not known, ask"
            " for it together with the receipt and the phone number.\n"
        )
    wanted = None if booked else wanted_visit(user_message, now)
    if wanted is None:
        return ""
    day, after = wanted
    free = [s for s in slots if s.date() == day.date() and s > now]
    arriving = after is not None and bool(_ARRIVE.search(user_message))
    fits = [
        s
        for s in free
        if after is None or (f"{s:%H:%M}" > after if arriving else f"{s:%H:%M}" >= after)
    ]
    named = f"{day:%A %Y-%m-%d}" + (
        f", arriving in Tashkent at {after}" if arriving else f" from {after}" if after else ""
    )
    if fits:
        return (
            f"\n## THE PATIENT ASKS TO COME ON A DAY THEY NAMED ({named})\nFree then:"
            f" {', '.join(f'{s:%H:%M}' for s in fits[:4])}. Offer ONE time, the first of these"
            " they can reach (an hour they ARRIVE in Tashkent leaves them time to get to the"
            " clinic), in this reply, and ask only whether it suits them"
            f' ("Bugun 15:00 da bo\'sh joy bor ekan, shu vaqtga kela olasizmi?", with the right'
            " day and time). Never say that day has no free time. The complaint, the name and"
            " the place are asked after they agree. (A child under 10 is still not seen.)\n"
        )
    # Their hour is past that day's last time, or the day is full: the next day's first.
    instead = [s for s in slots if s.date() > day.date()][:2]
    if not instead:
        return ""
    return (
        f"\n## THE PATIENT ASKS TO COME ON A DAY THEY NAMED ({named})\nNothing is free then."
        " Say so in a few words and, in the same reply, offer the nearest free times instead:"
        f" {', '.join(f'{s:%A %d.%m %H:%M}' for s in instead)} -- and ask which suits them."
        ' Never only "qabul yo\'q" / "joy yo\'q" with nothing offered.\n'
    )


def no_card_when_they_cannot_pay(answer: Answer, script: str | None) -> None:
    """No card number and no receipt asked for; nothing left is the invitation.
    Not booked either: a visit is held by the 50%, so the lead goes to the
    administrator with no time in the book, and the reply says no more."""
    if answer.lead is not None:
        answer.lead.pop("at", None)
    sentences = [x for m in answer.messages for x in re.split(r"(?<=[.!?])\s+", m)]
    if any(_BOOKED.search(x) for x in sentences):
        rest = " ".join(x for x in sentences if not _BOOKED.search(x))
        line = _CONFIRMS.get(script or "uz-latn", _CONFIRMS["uz-latn"])
        answer.messages = [m for m in (rest, "" if line in rest else line) if m]
    if answer.lead is not None and not any(CARD_NUMBER.search(m) for m in answer.messages):
        return
    kept = []
    for message in answer.messages:
        sentences = re.split(r"(?<=[.!?])\s+", message)
        rest = " ".join(
            x for x in sentences if not (CARD_NUMBER.search(x) or _RECEIPT.search(x))
        ).strip()
        if rest:
            kept.append(rest)
    if len(kept) == len(answer.messages) and kept == answer.messages:
        return
    if not any("?" in m for m in kept):
        kept.append(_TO_THE_CLINIC.get(script or "uz-latn", _TO_THE_CLINIC["uz-latn"]))
    answer.messages = kept
