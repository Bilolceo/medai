"""A new doctor's bot, from a template and a short list of facts.

What makes the bot *this doctor's* is a handful of settings kept in the
database: the prompt and the worked examples the model copies its style from,
the strict rules (prices, the numbers it may give), and the practice facts
(address, hours, phones). Writing those by hand for each doctor is how a
price from one doctor's rules ends up in another's replies.

A template (``app/doctor_templates/<name>/``) holds them once, with
``<<PLACEHOLDERS>>`` where the doctor's own facts go, and as small modules: an
example or a rule that needs a fact the doctor does not have -- a price for a
service they do not offer -- is left out rather than written with a gap. This
module fills a template from a doctor's facts and returns the settings; it
touches no database, so what it makes can be read and tested before it is
applied (see ``scripts/apply_template.py``).
"""

import json
import re
from collections.abc import Mapping
from datetime import time
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.tenant import Tenant
from app.services.appointment import _SLOT_MINUTES_RANGE

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "doctor_templates"
_TOKEN = re.compile(r"<<([A-Z0-9_]+)>>")

# The practice facts live in their own settings, which the answer pipeline
# already reads (see app.services.answer._clinic_facts).
DEFAULT_DEBOUNCE_SECONDS = 15

# The doctor's week, as the appointment book reads it (see
# app.services.appointment.schedule_from): the fact name on the left, the
# setting it becomes on the right.
_SCHEDULE_FACTS = {
    "WORK_DAYS": "work_days",
    "WORK_START": "work_start",
    "WORK_END": "work_end",
    "SLOT_MINUTES": "slot_minutes",
}


class TemplateError(ValueError):
    """The template or the doctor's facts cannot make a bot."""


def available() -> list[str]:
    return sorted(p.name for p in TEMPLATES_DIR.iterdir() if (p / "template.json").is_file())


def _clean(facts: Mapping[str, Any]) -> dict[str, str]:
    return {
        key: value.strip()
        for key, value in facts.items()
        if isinstance(value, str) and value.strip()
    }


def _derived(facts: dict[str, str]) -> dict[str, str]:
    """Spellings of a fact the template uses in another place, made here so
    the doctor writes each fact once."""
    out = dict(facts)
    if "PRICE_FAST" in facts:
        out["PRICE_FAST_CAP"] = facts["PRICE_FAST"][:1].upper() + facts["PRICE_FAST"][1:]
    # "administratoriman, ismim Dildora" when the clinic gave the
    # administrator a name; just "administratoriman" when it did not.
    out["ADMIN_NAME_PART"] = f", ismim {facts['ADMIN_NAME']}" if "ADMIN_NAME" in facts else ""
    out["ADMIN_NAME_PART_SHORT"] = f" {facts['ADMIN_NAME']}" if "ADMIN_NAME" in facts else ""
    # The same facts in Cyrillic and Russian, for the scripted flows, which
    # say their lines in the patient's own alphabet word for word.
    admin = to_cyrillic(facts["ADMIN_NAME"]) if "ADMIN_NAME" in facts else ""
    out["ADMIN_NAME_PART_CYR"] = f", исмим {admin}" if admin else ""
    out["ADMIN_NAME_PART_RU"] = f", меня зовут {admin}" if admin else ""
    # Steroids and hormones: with their own price (Dr Sultonbek's card,
    # 2026-11-09) a daytime consultation, online or in the clinic, the evening
    # still there; without one, the evening online consultation only.
    if "SPORT_PRICE" in facts and "SPORT_PREPAY" in facts:
        sport = (
            "Sport farmakologiyasi va gormonal muammolar (steroid, anabolik, testosteron, "
            f"gormon) -- kunduzgi 2 bosqichli konsultatsiya, narxi {facts['SPORT_PRICE']}, "
            f"50% -- {facts['SPORT_PREPAY']} oldindan; Toshkentda klinikaga yoki onlayn, "
            "viloyat va chet elda onlayn. Bemor kechqurun xohlasa -- kechki onlayn "
            "konsultatsiya, uning narxi alohida."
        )
        out["SPORT_RULE"] = sport
        out["SPORT_RULE_SHORT"] = (
            "sport farmakologiyasi va gormonal muammolar -- boshqa shikoyatlar kabi "
            "(kunduzi, Toshkentda klinika yoki onlayn), narxi alohida"
        )
        out["SPORT_PRICE_LINE"] = (
            f" Sport farmakologiyasi, steroid va gormonal muammolar bo'yicha kunduzgi 2 "
            f"bosqichli konsultatsiya -- {facts['SPORT_PRICE']}, 50% -- "
            f"{facts['SPORT_PREPAY']} oldindan."
        )
    else:
        out["SPORT_RULE"] = "Sport farmakologiyasi (steroid, sport) -- faqat onlayn, kechki vaqtda."
        out["SPORT_RULE_SHORT"] = "sport farmakologiyasi -- faqat onlayn, kechki vaqtda"
        out["SPORT_PRICE_LINE"] = ""
    if "DOCTOR_SHORT" in facts:
        out["DOCTOR_SHORT_CYR"] = to_cyrillic(facts["DOCTOR_SHORT"])
        bare = re.sub(r"(?i)^doktor\s+", "", facts["DOCTOR_SHORT"]).strip()
        out["DOCTOR_RU_GEN"] = f"доктора {to_cyrillic(bare)}а"
        out["DOCTOR_RU_INS"] = f"доктором {to_cyrillic(bare)}ом"
    for key in (
        "ONLINE_PRICE",
        "ONLINE_PREPAY",
        "EVENING_PRICE",
        "EVENING_PREPAY",
        "SPORT_PRICE",
        "SPORT_PREPAY",
    ):
        if key in facts:
            out[f"{key}_CYR"] = to_cyrillic(facts[key])
            out[f"{key}_RU"] = re.sub(r"(?i)so['‘ʻ’`]?m", "сум", facts[key])
    if "CARD_NAME" in facts:
        out["CARD_NAME_CYR"] = to_cyrillic(facts["CARD_NAME"])
    if "ADDRESS" in facts:
        # Brand names stay as written: given by the clinic, or derived.
        out["ADDRESS_CYR"] = facts.get("ADDRESS_CYR") or to_cyrillic(facts["ADDRESS"])
        out["ADDRESS_RU"] = facts.get("ADDRESS_RU") or out["ADDRESS_CYR"]
    for key, prefix in (("ONLINE_HOURS", "ONLINE"), ("EVENING_HOURS", "EVENING")):
        if key in facts:
            times = re.findall(r"\d{1,2}:\d{2}", facts[key])
            if len(times) == 2:
                out[f"{prefix}_START"], out[f"{prefix}_END"] = times
    return out


_CYRILLIC_PAIRS = [
    ("o'", "ў"),
    ("g'", "ғ"),
    ("sh", "ш"),
    ("ch", "ч"),
    ("yo", "ё"),
    ("yu", "ю"),
    ("ya", "я"),
    ("ye", "е"),
    ("ts", "ц"),
]
_CYRILLIC_SINGLE = dict(zip("abcdfghijklmnopqrstuvxyz", "абцдфгҳижклмнопқрстувхйз", strict=True))


def to_cyrillic(text: str) -> str:
    """Uzbek Latin in Cyrillic, as a person would write a name or a price:
    "Sultonbek Norkuziev" -> "Султонбек Норкузиев", "500 000 so'm" ->
    "500 000 сўм". Enough for names and sums; not a general transliterator."""
    text = re.sub(r"[‘ʻ’`]", "'", text)
    out: list[str] = []
    i = 0
    while i < len(text):
        pair = text[i : i + 2]
        hit = next((cyr for lat, cyr in _CYRILLIC_PAIRS if pair.lower() == lat), None)
        if hit:
            out.append(hit.upper() if pair[0].isupper() else hit)
            i += 2
            continue
        ch = text[i]
        low = ch.lower()
        if low == "e":
            # "e" opens a word as "э" and is "е" inside it.
            cyr = "э" if i == 0 or not text[i - 1].isalpha() else "е"
        elif low == "'":
            cyr = "ъ"
        else:
            cyr = _CYRILLIC_SINGLE.get(low, ch)
        out.append(cyr.upper() if ch.isupper() else cyr)
        i += 1
    return "".join(out)


def _fill(text: str, facts: Mapping[str, str], where: str) -> str:
    def put(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in facts:
            raise TemplateError(f"{where}: <<{key}>> has no value")
        return facts[key]

    return _TOKEN.sub(put, text)


def _wanted(item: Mapping[str, Any], facts: Mapping[str, str]) -> bool:
    """An example, rule or prompt section is used when every fact it
    ``needs`` is given and none it is ``unless`` is -- so a clinic without,
    say, an online consultation never sees the lines about one."""
    return all(key in facts for key in item.get("needs", [])) and not any(
        key in facts for key in item.get("unless", [])
    )


# key, card title, name in Uzbek, name in Russian.
_OPERATION_PRICES = (
    (
        "VARIKOSELE",
        "Varikosele operatsiyasi: narx va paket",
        "Varikotsele operatsiyasi (Marmar usuli)",
        "Операция при варикоцеле (по Мармару)",
    ),
    ("SKROTOPLASTIKA", "Skrotoplastika: narx va paket", "Skrotoplastika", "Скротопластика"),
    (
        "LIGAMENTOTOMIYA",
        "Ligamentotomiya: narx va paket",
        "Ligamentotomiya (kattalashtirish operatsiyasi)",
        "Лигаментотомия (операция увеличения)",
    ),
    (
        "KOMPLEKS",
        "Kompleks operatsiya: narx va paket",
        "Kompleks operatsiya (uchta amaliyot)",
        "Комплексная операция (три вмешательства)",
    ),
    (
        "FALLOPROTEZ",
        "Falloprotez: narx va paket",
        "Falloprotez (bir komponentli protez)",
        "Фаллопротез (однокомпонентный)",
    ),
    ("MICRO_TESE", "Micro-TESE: narx va paket", "Micro-TESE", "Micro-TESE"),
    (
        "DENERVATSIYA",
        "Selektiv denervatsiya: narx va paket",
        "Selektiv denervatsiya",
        "Селективная денервация",
    ),
)


def build_settings(template: str, doctor: Mapping[str, Any]) -> dict[str, Any]:
    """The tenant settings for this doctor, made from ``template``.

    ``doctor`` maps the template's placeholder names to the doctor's facts
    (see data/doctor.example.json). Raises TemplateError when a required fact
    is missing or a placeholder is left unfilled.
    """
    root = TEMPLATES_DIR / template
    manifest_path = root / "template.json"
    if not manifest_path.is_file():
        raise TemplateError(f"no template named {template!r}; there are {available()}")
    manifest = json.loads(manifest_path.read_text())

    facts = _derived(_clean(doctor))
    missing = [key for key in manifest["required"] if key not in facts]
    if missing:
        raise TemplateError("missing facts: " + ", ".join(missing))
    unknown = sorted(
        key
        for key in doctor
        if key not in manifest["required"]
        and key not in manifest["optional"]
        and not key.startswith("_")
        and key not in _EXTRA_KEYS
    )
    if unknown:
        raise TemplateError("unknown facts (a typo?): " + ", ".join(unknown))

    prompt = _fill((root / manifest["prompt"]).read_text(), facts, "prompt")
    # Optional sections -- a flow the clinic only has when it gave the facts
    # for it -- follow the prompt, each filled like the prompt itself.
    for item in manifest.get("prompt_sections", []):
        if _wanted(item, facts):
            section = _fill((root / item["file"]).read_text().strip(), facts, item["file"])
            prompt = prompt.rstrip() + "\n\n" + section + "\n"

    examples = []
    for item in manifest["examples"]:
        if _wanted(item, facts):
            examples.append(_fill((root / item["file"]).read_text().strip(), facts, item["file"]))
    numbered = []
    for number, example in enumerate(examples, start=1):
        title, _, body = example.partition("\n")
        numbered.append(f"{number}. {title.strip()}\n{body}".rstrip())

    rules = [
        _fill((root / item["file"]).read_text().strip(), facts, item["file"])
        for item in manifest["rules"]
        if _wanted(item, facts)
    ]

    subtitle = facts["SPECIALTY"][:1].upper() + facts["SPECIALTY"][1:]
    settings: dict[str, Any] = {
        "assistant_prompt": prompt,
        "assistant_examples": "\n\n".join(numbered),
        "strict_rules": rules,
        "clinic_address": facts["ADDRESS"],
        "clinic_work_hours": facts["WORK_HOURS"],
        "clinic_phone_numbers": facts["PHONES"],
        "brand_title": facts.get("BRAND_TITLE", facts["DOCTOR_SHORT"].replace("doktor", "Dr.")),
        "brand_subtitle": subtitle,
        "debounce_seconds": DEFAULT_DEBOUNCE_SECONDS,
        # A new doctor's bot starts off: it is switched on after the test
        # questions have been read, not before.
        "bot_replies_enabled": str(doctor.get("BOT_ENABLED", "")).lower() == "true",
    }
    if "LANDMARK" in facts:
        settings["clinic_landmark"] = facts["LANDMARK"]
    # The price cards a patient asking the price is sent (app.services.promo_images).
    cards = [
        {"topic": topic, "title": title, "url": facts[key]}
        for key, topic, title in (
            ("PROMO_DAY_URL", "day", "Kunduzgi konsultatsiya: narx va tartib"),
            ("PROMO_EVENING_URL", "evening", "Kechki onlayn konsultatsiya: narx va tartib"),
            # Steroids and hormones: sent when the patient writes about them.
            (
                "PROMO_SPORT_URL",
                "sport",
                "Anabolik steroidlar va gormonal muammolar: konsultatsiya",
            ),
            # Operation packages: sent only when the patient names the operation.
            ("PROMO_OP_VARIKOSELE_URL", "op:varikosele", "Varikosele operatsiyasi: narx va paket"),
            ("PROMO_OP_SKROTOPLASTIKA_URL", "op:skrotoplastika", "Skrotoplastika: narx va paket"),
            (
                "PROMO_OP_LIGAMENTOTOMIYA_URL",
                "op:ligamentotomiya",
                "Ligamentotomiya: narx va paket",
            ),
            ("PROMO_OP_KOMPLEKS_URL", "op:kompleks", "Kompleks operatsiya: narx va paket"),
            ("PROMO_OP_FALLOPROTEZ_URL", "op:falloprotez", "Falloprotez: narx va paket"),
            ("PROMO_OP_MICRO_TESE_URL", "op:micro-tese", "Micro-TESE: narx va paket"),
            (
                "PROMO_OP_DENERVATSIYA_URL",
                "op:denervatsiya",
                "Selektiv denervatsiya: narx va paket",
            ),
            # Added later, at the end of the list as they were added in prod;
            # the titles are the ones the patients' chats already carry.
            (
                "PROMO_OP_FALLOPROTEZ_UCH_URL",
                "op:falloprotez-uch",
                "Falloprotez, 3 komponentli implant: narx va paket",
            ),
            (
                "PROMO_OP_GIDROTSELE_URL",
                "op:gidrotsele",
                "Gidrotsele (vodyanka) operatsiyasi: narx va paket",
            ),
        )
        if key in facts
    ]
    if cards:
        settings["promo_images"] = cards
    # The operations' prices in words, for a patient asking again after the card.
    operation_prices: dict[str, dict[str, str]] = {}
    for key, title, name_uz, name_ru in _OPERATION_PRICES:
        price = facts.get(f"OP_PRICE_{key}")
        if not price or f"PROMO_OP_{key}_URL" not in facts:
            continue
        line = f"{name_uz} narxi {price}, barcha xarajatlar narx ichida."
        price_ru = re.sub(r"(?i)so['‘ʻ’`]?m", "сум", price)
        operation_prices[title] = {
            "topic": "op:" + key.lower().replace("_", "-"),
            "uz-latn": line,
            # "Micro-TESE" letter by letter would be "Мицро-ТЕСЕ".
            "uz-cyrl": to_cyrillic(line).replace("Мицро-ТЕСЕ", "Микро-TESE"),
            "ru": f"{name_ru}: {price_ru}, все расходы включены.",
        }
    # A scripted flow: lines the clinic wants said word for word and in
    # order, run by app.services.scripted_flow instead of the model.
    flows: dict[str, Any] = {}
    for item in manifest.get("flows", []):
        if _wanted(item, facts):
            raw = _fill((root / item["file"]).read_text(), facts, item["file"])
            flow = json.loads(raw)
            flows[flow["name"]] = flow
    if "intake" in flows:
        # Without the consultation price card the flow says the price in words.
        flows["intake"]["price_cards"] = "PROMO_DAY_URL" in facts
    if "intake" in flows and "SPORT_PRICE" in facts and "SPORT_PREPAY" in facts:
        # Steroids and hormones at their own daytime price (the evening keeps its own).
        flows["intake"].setdefault("prices", {})["sport"] = {
            "price": facts["SPORT_PRICE"],
            "prepay": facts["SPORT_PREPAY"],
            "price_cyr": facts["SPORT_PRICE_CYR"],
            "prepay_cyr": facts["SPORT_PREPAY_CYR"],
            "price_ru": facts["SPORT_PRICE_RU"],
            "prepay_ru": facts["SPORT_PREPAY_RU"],
        }
    if operation_prices and "intake" in flows:
        flows["intake"]["operation_prices"] = operation_prices
    if flows:
        settings["scripted_flows"] = flows
        # The single flow the first release read, kept so a deployment that
        # has not caught up still finds it.
        if "libido" in flows:
            settings["scripted_flow"] = flows["libido"]
    settings.update(_schedule_settings(facts))
    return settings


def _schedule_settings(facts: Mapping[str, str]) -> dict[str, Any]:
    """The week's settings from the schedule facts, each checked here: a value
    the appointment book would shrug off and replace with the default is an
    error at this desk, not a clinic silently open on another clinic's hours."""
    out: dict[str, Any] = {}
    if "WORK_DAYS" in facts:
        days = [int(part) for part in re.findall(r"\d+", facts["WORK_DAYS"])]
        if not days or any(day not in range(1, 8) for day in days):
            raise TemplateError(
                f"WORK_DAYS: {facts['WORK_DAYS']!r} -- write the ISO weekday numbers, "
                '1 (Monday) to 7 (Sunday), like "1,2,3,4,5,6"'
            )
        out["work_days"] = sorted(set(days))
    clock: dict[str, time] = {}
    for fact in ("WORK_START", "WORK_END"):
        if fact in facts:
            try:
                clock[fact] = time.fromisoformat(facts[fact])
            except ValueError:
                raise TemplateError(f"{fact}: {facts[fact]!r} is not HH:MM") from None
            out[_SCHEDULE_FACTS[fact]] = clock[fact].strftime("%H:%M")
    if len(clock) == 2 and clock["WORK_START"] >= clock["WORK_END"]:
        raise TemplateError("WORK_START must be before WORK_END")
    if "EVENING_HOURS" in facts:
        # "19:00–22:00": the evening online window the appointment book
        # accepts a booking in (app.services.appointment.Schedule.in_evening).
        bounds = re.findall(r"\d{1,2}:\d{2}", facts["EVENING_HOURS"])
        try:
            first, last = (time.fromisoformat(f"{int(b[:-3]):02d}{b[-3:]}") for b in bounds)
        except ValueError:
            raise TemplateError(
                f"EVENING_HOURS: {facts['EVENING_HOURS']!r} -- write it like \"19:00–22:00\""
            ) from None
        if first >= last:
            raise TemplateError("EVENING_HOURS: the start must be before the end")
        out["evening_start"], out["evening_end"] = f"{first:%H:%M}", f"{last:%H:%M}"
    if "SLOT_MINUTES" in facts:
        try:
            minutes = int(facts["SLOT_MINUTES"])
        except ValueError:
            minutes = -1
        if minutes not in _SLOT_MINUTES_RANGE:
            raise TemplateError(f"SLOT_MINUTES: {facts['SLOT_MINUTES']!r} is not 5 to 240")
        out["slot_minutes"] = minutes
    return out


# Facts that configure the account rather than fill a placeholder.
_EXTRA_KEYS = frozenset({"BRAND_TITLE", "BOT_ENABLED"})


async def apply_to_tenant(
    session: AsyncSession,
    settings: Mapping[str, Any],
    *,
    tenant_name: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Store ``settings`` on the tenant and return what it had before.

    Merges over the tenant's settings, so keys the template does not make (a
    review's last run, say) survive. A tenant that already has a prompt is
    refused unless ``force``: a running doctor's hand-tuned bot is worth more
    than a template, and this is the kind of call made against the wrong
    deployment once.
    """
    query = select(Tenant)
    if tenant_name:
        query = query.where(Tenant.name == tenant_name)
    tenants = list((await session.execute(query)).scalars())
    if len(tenants) != 1:
        raise TemplateError(f"expected exactly one tenant, found {len(tenants)}; name one")
    tenant = tenants[0]
    before = dict(tenant.settings or {})
    if before.get("assistant_prompt") and not force:
        raise TemplateError(f"tenant {tenant.name!r} already has a prompt; use force to replace it")
    tenant.settings = {**before, **settings}
    flag_modified(tenant, "settings")
    await session.commit()
    return before
