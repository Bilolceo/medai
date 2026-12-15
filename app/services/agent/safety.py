"""What is never left to the model's judgement: an emergency gets the doctor's
emergency line, a complaint about the clinic goes to a person."""

import json
import re
from functools import lru_cache

from app.services.agent.model import PROFILES

# "**op:falloprotez — Penile prosthesis …: 30 000 000 so'm**": which card a
# sum belongs to, read from the services text itself.
# Signs that cannot wait: two of them, or one of the gravest. The model is
# told what to say; this is the net under it -- an emergency is never left to
# a weak answer (a local model once echoed the patient's own words back).
_ALARM = re.compile(
    r"birdan|qattiq\s*og['‘ʻ’`]?ri|kuchli\s*og['‘ʻ’`]?ri|shishib|shishdi|qon\s*ket|siya\s*olma|"
    r"siyolma|isitma|harorat|chidab\s*bo['‘ʻ’`]?lma|"
    r"бирдан|қаттиқ\s*оғри|кучли\s*оғри|шишди|шишиб|қон\s*кет|сия\s*олма|иситма|ҳарорат|"
    r"внезапн|сильн\w*\s*бол|кровотеч|не\s*могу\s*помочит|температур|опух",
    re.IGNORECASE,
)

_GRAVE = re.compile(
    r"qon\s*ket|siya\s*olma|siyolma|қон\s*кет|сия\s*олма|кровотеч|не\s*могу\s*помочит",
    re.IGNORECASE,
)

EMERGENCY_SAID = re.compile(
    r"kechiktirib\s+bo['‘ʻ’`]?lmaydigan|кечиктириб\s+бўлмайдиган|откладывать|неотложн|bugunoq|бугуноқ",
    re.IGNORECASE,
)

# "Pulimni qaytaring", "aldadinglar", "верните деньги": a complaint about the
# clinic -- a person takes it, whatever the model thought.
COMPLAINT_ABOUT_US = re.compile(
    r"pul\w*\s+qaytar|aldad|aldov|firibgar|shikoyat\s+qil(aman|amiz)|sudga|"
    r"пул\w*\s+қайтар|пул\w*\s+кайтар|алдад|фирибгар|"
    r"верните\s+деньг|обман|мошенни|жалоб|в\s+суд|развод\w*|кидал\w*|лохотрон"
    r"|aldamchi|алдамчи|алдов",
    re.IGNORECASE,
)


def is_emergency(message: str) -> bool:
    alarms = {m.group(0).lower() for m in _ALARM.finditer(message)}
    return bool(_GRAVE.search(message)) or len(alarms) >= 2


@lru_cache
def emergency_lines(profile: str) -> dict[str, str]:
    path = PROFILES / profile / "emergency.json"
    return json.loads(path.read_text()) if path.is_file() else {}
