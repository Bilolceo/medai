"""The model and its answer: the prompt (the doctor's rules, the services, the appointment
book, the JSON contract), the call, and the JSON read back into an Answer."""

import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.rag.llm import ChatMessage, LLMProvider
from app.services import promo_images

logger = logging.getLogger(__name__)

PROFILES = Path(__file__).resolve().parents[2] / "agent_profiles"

_CONTRACT = """\

## HOW TO ANSWER
Think about where the conversation is (what the patient has told, what you asked,
what they want now), then answer with JSON only, no other text:
{
 "messages": ["first chat bubble", "second bubble"],
 "cards": [],
 "lead": null,
 "handoff": false
}
- "messages": 1-3 short messages, in the patient's language and alphabet. Never a sum,
  a phone number or a card number that SERVICES and the rules do not give.
- "cards": the picture cards to send with this reply, by id: "day", "evening", "sport",
  "op:falloprotez", "op:falloprotez-uch", "op:varikosele", "op:gidrotsele",
  "op:skrotoplastika", "op:ligamentotomiya", "op:kompleks", "op:micro-tese",
  "op:denervatsiya". Only when the rules say so (an operation's price asked; the
  consultation price after the time is agreed or when asked). A card already sent
  (CARDS SENT below) is not sent again: say the price in digits without it.
- "lead": when the administrator must act, else null:
  {"phone": "<the patient's number as they wrote it>",
   "note": "<for the administrator, in Uzbek: what was agreed, e.g. ONLAYN
   KONSULTATSIYA ertaga 09:00, 50% to'landi, chekni tekshiring - ereksiya 2 yil>",
   "when": "<the agreed time or when to call>",
   "at": "<YYYY-MM-DDTHH:MM>"}.
  Give it when the patient sent their number after paying, asks to be called,
  hesitates and leaves a number, or for the free prosthesis phone talk. Only with a
  real number the patient wrote.
  "at" is the agreed consultation time as a date and time -- ONLY when the patient
  paid and sent their number for that time (step 10): a time from THE APPOINTMENT
  BOOK, or the evening online time they chose. It books the time; leave it out for
  every other lead.
- "known": what the patient has told in the WHOLE conversation so far, this message included:
  {"name": "<the name they gave>" or null,
   "place": "<where they are, as they said it (Jizzax, chet el, Toshkent...)>" or null,
   "visit": "clinic" or "online" or null (what THEY chose)}.
- "handoff": true only when a person must take over now (an angry patient, a
  complaint about the clinic, a question the rules cannot answer). A lead is not a
  hand-over: false then.
"""


@dataclass
class Answer:
    messages: list[str] = field(default_factory=list)
    cards: list[str] = field(default_factory=list)
    lead: dict[str, str] | None = None
    handoff: bool = False
    # What the model says the patient has told: {"place": ..., "visit": ...};
    # None when the model did not say.
    known: dict[str, str | None] | None = None
    # A last bubble, sent after the pictures (app.services.agent.after_price).
    closing: str | None = None


@lru_cache
def load_profile(name: str) -> tuple[str, str]:
    """The profile's rules and services, as written."""
    folder = PROFILES / name
    return (folder / "rules.md").read_text(), (folder / "services.md").read_text()


def profile_of(settings: Mapping[str, Any] | None) -> str | None:
    """The agent profile a clinic's settings name, if it exists."""
    name = str((settings or {}).get("agent_profile") or "").strip()
    if not name or not re.fullmatch(r"[a-z0-9_-]+", name) or not (PROFILES / name).is_dir():
        return None
    return name


def sent_cards(images: Sequence[Mapping[str, Any]], own_turns: Sequence[str]) -> list[str]:
    """The cards this conversation already carried, by id."""
    return [
        str(image.get("topic"))
        for image in images
        if any(promo_images.sent_line(str(image.get("title", ""))) in turn for turn in own_turns)
    ]


def _runs(times: Sequence[datetime], step: timedelta) -> list[str]:
    """One day's free times as ranges: 09:00–15:30 rather than fourteen times."""
    runs: list[list[datetime]] = []
    for time in times:
        if runs and time - runs[-1][-1] == step:
            runs[-1].append(time)
        else:
            runs.append([time])
    return [f"{r[0]:%H:%M}" if len(r) == 1 else f"{r[0]:%H:%M}–{r[-1]:%H:%M}" for r in runs]


def _book(slots: Sequence[datetime], now_local: datetime) -> str:
    """The free times, day by day, as the prompt shows them.

    Every free time of every day, as ranges. The book once showed each day's
    first eight times and its first four days: Tuesday read "09:00 … 12:30",
    a family coming at 15:00 was told "seshanba 15:00 da qabul yo'q" while
    the whole afternoon was free, and the administrator booked them by hand
    (live, 2026-12-20)."""
    lines = [f"Right now: {now_local:%A %Y-%m-%d %H:%M} (Tashkent)."]
    if not slots:
        lines.append("Nothing is free in the coming week — offer to take their number for a call.")
        return "\n".join(lines)
    by_day: dict[str, list[datetime]] = {}
    for slot in slots:
        days = (slot.date() - now_local.date()).days
        label = {0: "TODAY (bugun)", 1: "TOMORROW (ertaga)"}.get(days, f"{slot:%A %Y-%m-%d}")
        by_day.setdefault(label, []).append(slot)
    gaps = [b - a for a, b in zip(slots, slots[1:], strict=False) if a.date() == b.date() and b > a]
    # The grid's own step; two lone times far apart are not a range.
    step = min(gaps, default=timedelta(minutes=30))
    if step > timedelta(hours=1):
        step = timedelta(minutes=30)
    if (slots[0].date() - now_local.date()).days > 0:
        # Not "to'lgan": at nine in the evening nobody has filled the day, it
        # is over (live, 2026-12-14, to three patients).
        lines.append("Nothing is left today (bugunga bo'sh vaqt qolmadi) -- never say it is full.")
    lines.append(
        f"A range is every {int(step.total_seconds() // 60)} minutes from its first time to its"
        " last, all of them free (09:00–15:30 = 09:00, 09:30 … 15:30). A day not listed has no"
        " free time."
    )
    lines += [f"- {day}: {', '.join(_runs(times, step))}" for day, times in by_day.items()]
    return "\n".join(lines)


def system_prompt(
    profile: str,
    *,
    now_local: datetime,
    slots: Sequence[datetime],
    cards_sent: Sequence[str],
    about: str = "",
) -> str:
    rules, services = load_profile(profile)
    state = (
        "\n\n## THE APPOINTMENT BOOK (consultation times; only these exist)\n"
        + _book(slots, now_local)
        + "\n\n## CARDS SENT in this conversation\n"
        + (", ".join(cards_sent) if cards_sent else "none")
        + about
    )
    return f"{rules}\n\n{services}{state}\n{_CONTRACT}"


_AT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def parse(raw: str) -> Answer | None:
    """The model's JSON as an Answer; None if it is not usable."""
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    messages = [str(m).strip() for m in data.get("messages") or [] if str(m).strip()]
    if not messages:
        return None
    cards = [str(c).strip() for c in data.get("cards") or [] if isinstance(c, str)]
    lead = data.get("lead")
    if isinstance(lead, dict) and str(lead.get("phone") or "").strip():
        at = str(lead.get("at") or "").strip()
        lead = {k: str(lead.get(k) or "").strip() for k in ("phone", "note", "when")}
        # Only a real date and time books anything: "ertaga 09:00" is a when.
        if _AT.fullmatch(at):
            lead["at"] = at.replace(" ", "T")
    else:
        lead = None
    known = data.get("known")
    if isinstance(known, dict):
        known = {
            k: (str(known.get(k)).strip() or None) if known.get(k) not in (None, "null") else None
            for k in ("name", "place", "visit")
        }
    else:
        known = None
    return Answer(
        messages=messages[:3],
        cards=cards,
        lead=lead,
        handoff=data.get("handoff") is True,
        known=known,
    )


async def ask_model(provider: LLMProvider, system: str, conversation: list[ChatMessage]) -> str:
    """The model's answer, held to JSON where the provider can."""
    as_json = getattr(provider, "generate_json", None)
    if as_json is not None:
        return str(await as_json(system, conversation))
    return await provider.generate(system, conversation)


SCRIPT_NAMES = {
    "uz-latn": "Uzbek in LATIN letters",
    "uz-cyrl": "Uzbek in CYRILLIC letters (ўқғҳ) -- not Russian",
    "ru": "Russian",
}
