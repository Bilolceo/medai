"""The administrator as an agent: the model reads the whole conversation, the
doctor's rules and the clinic's services, and writes the reply itself.

The owner, 2026-11-21: the scripted flow (app.services.scripted_flow) answered
with fixed texts chosen by patterns, and every new way a patient wrote broke
it ("inplant narxi" got the consultation's price). Here the model decides
what to say -- in the doctor's order, from his rules -- and the code keeps
only the guards the model must never be trusted with:

- a sum of money no service names is never sent (asked once to correct it,
  then the sentence is dropped);
- a telephone number that is not the clinic's is never sent;
- a card is one the clinic has, sent once a conversation;
- a time offered is one the appointment book has free;
- the patient's paid booking or wish to be called is written down for the
  administrator ([[CALLBACK]]), and a hand-over flags the conversation.

A clinic uses it when its settings name an agent profile: the rules and the
services live as text in app/agent_profiles/<profile>/, which the doctor's
corrections change -- not the code.

The package, by what each part looks after (app/services/agent/):

- model.py     the prompt, the call and the JSON answer;
- pipeline.py  decide(): the turn, stage by stage, in this order --
               the draft, the conversation steps, the alphabet, the text,
               the prices, the cards and the card number, safety last;
- steps.py     the doctor's order of questions: none asked again, none
               skipped, a reply never left without its next step;
- booking.py   the visit and its time;
- payment.py   the card and the prices;
- wording.py   the greeting, the introduction, the text tidied, silence;
- safety.py    emergencies and complaints;
- patterns.py  the words several of them read the same way.

A clinic on the agent gets nothing else: no scripted flow, none of the
older reply filters (app.services.turn, app.services.answer).
"""

from app.services.agent.model import (
    Answer,
    load_profile,
    parse,
    profile_of,
    sent_cards,
    system_prompt,
)
from app.services.agent.payment import card_prices, payment_card
from app.services.agent.pipeline import decide, render
from app.services.agent.safety import emergency_lines, is_emergency
from app.services.agent.wording import introduction, stays_silent

__all__ = [
    "Answer",
    "card_prices",
    "decide",
    "emergency_lines",
    "introduction",
    "is_emergency",
    "load_profile",
    "parse",
    "payment_card",
    "profile_of",
    "render",
    "sent_cards",
    "stays_silent",
    "system_prompt",
]
