"""The owner's question of 2026-12-20: does the bot say only the prices on
the doctor's cards? The price list is checked against the cards, and the
guard against what slipped through it."""

from decimal import Decimal

import pytest

from app.services import price_guard
from app.services.agent.model import Answer, load_profile
from app.services.agent.pipeline import _price_problems

# Read off the twelve cards the dashboard sends (tenant settings
# promo_images), and the doctor's own words: 50% ahead for each
# consultation, varicocele on both sides 7 000 000 (2026-12-18), the
# three-component prosthesis $12 000.
CARDS = {
    330_000,  # day consultation
    165_000,  # its 50% ahead
    990_000,  # evening online consultation
    495_000,  # its 50% ahead
    500_000,  # steroids and hormones
    250_000,  # its 50% ahead
    4_500_000,  # varicocele
    7_000_000,  # varicocele, both sides
    5_000_000,  # hydrocele
    2_000_000,  # hydrocele: anaesthesia and its tests, if needed
    6_000_000,  # scrotoplasty
    12_000_000,  # ligamentotomy
    24_000_000,  # complex enlargement
    30_000_000,  # prosthesis, one-component
    12_000,  # prosthesis, three-component, US dollars
    10_000_000,  # micro-TESE
    9_000_000,  # selective denervation
}

SERVICES = load_profile("sultonbek")[1]


def test_the_price_list_names_the_cards_sums_and_nothing_else() -> None:
    assert price_guard.allowed([SERVICES]) == {Decimal(n) for n in CARDS}


@pytest.mark.parametrize(
    "said",
    [
        "Chegirma bilan 20 000 000 so'mga qilib beramiz.",  # the patient's sum in the rules
        "Narkoz kerak bo'lsa, +3 000 000 so'm qo'shiladi.",
        "Konsultatsiya 0 so'm.",
        "Varikosele 4 000 000 so'm.",
        "Narxi o'n so'm.",
    ],
)
def test_a_sum_not_on_a_card_is_caught(said: str) -> None:
    assert _price_problems(Answer(messages=[said]), [SERVICES])


@pytest.mark.parametrize(
    "said",
    [
        "Narkoz va unga tahlillar kerak bo'lsa, +2 000 000 so'm qo'shiladi.",
        "Kompleks operatsiya 24 000 000 so'm.",
        "3 komponentli protez $12 000 (12 000 AQSh dollari).",
        "Qabulga yozilish uchun 50% — 165 000 so'm oldindan to'lanadi.",
    ],
)
def test_a_card_sum_passes(said: str) -> None:
    assert _price_problems(Answer(messages=[said]), [SERVICES]) == []


def test_a_plus_before_a_sum_is_part_of_it() -> None:
    assert price_guard.amounts("+2 000 000 so'm") == [("2 000 000 so'm", Decimal(2_000_000))]


def test_the_sport_cards_second_visit_is_in_the_list() -> None:
    assert "1,5 oy (6 hafta)" in SERVICES
    assert "330 000 so'm bo'ladi" in SERVICES
