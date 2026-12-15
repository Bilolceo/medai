"""Words several guards read the same way: a time, a card number, the clinic
invitation, a booking promise."""

import re

CARD_NUMBER = re.compile(r"\b\d{4} ?\d{4} ?\d{4} ?\d{4}\b")


def same_words(a: str, b: str) -> bool:
    return re.sub(r"\W+", " ", a).strip().lower() == re.sub(r"\W+", " ", b).strip().lower()


APOSTROPHE = "['‘ʻ’`]?"

# A time offered or booked ("ertaga 09:00 da") -- not a range like the
# working hours "09:00–16:00", which may be told at any step.
A_TIME = re.compile(r"(?<![–-])(?<![–-] )\b(?:[01]?\d|2[0-3])[:.][0-5]\d\b(?! ?[–-])")

# The offer, step 7a: the clinic invitation ("Doktor ko'rigiga klinikaga
# kelishingizni tavsiya qilamiz… Kela olasizmi?") -- an offer whether or not
# it ends in a question (2026-12-06: said before the place, the place asked
# in the next bubble).
INVITE = re.compile(
    r"(?i)klinika\w*ga kel|ko.rig[ia]ga kel|ko.rikka kel|kela olasizmi"
    r"|клиника\w*га кел|кўриги?га кел|кўрикка кел|кела оласизми|в клинику|на осмотр"
)

# Step 7b and online: an offer when asked as a question -- an answer to the
# patient's own "onlayn bormi?" is not.
OFFER_Q = re.compile(
    r"(?i)onlayn maslahat|video qo.ng.iroq|kunduzgi .*kechki"
    r"|онлайн маслаҳат|видео қўнғироқ|кундузги .*кечки|онлайн[- ]консультац|дневн.*вечерн"
)


def times_in(text: str) -> set[str]:
    return {f"{int(h):02d}:{m}" for h, m in re.findall(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", text)}


# "Хоп, ёзиб қўяман." and nothing else: a promise with no next step.
PROMISES_BOOKING = re.compile(r"(?i)yozib qo.y|ёзиб қў[йя]|запиш")
