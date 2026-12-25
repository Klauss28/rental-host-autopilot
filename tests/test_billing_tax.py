from datetime import date

import pytest

from hostpilot.billing import tax_rules as rules

LAST_OLD, FIRST_NEW = date(2026, 12, 31), date(2027, 1, 1)


@pytest.mark.parametrize(
    ("certification", "before", "after"),
    [("accommodation", 6, 10), ("agritourism", 6, 6), ("none", 20, 21)],
)
def test_room_rate_changes_on_the_night(certification, before, after):
    assert rules.room_rate_percent(certification, LAST_OLD) == before
    assert rules.room_rate_percent(certification, FIRST_NEW) == after


@pytest.mark.parametrize(
    ("kind", "certification", "before", "after"),
    [
        ("restaurant", "agritourism", 6, 6),
        ("drinks", "agritourism", 20, 21),
        ("restaurant", "accommodation", 20, 21),
        ("restaurant", "none", 20, 21),
        ("sunbed", "agritourism", 20, 21),
        ("transfer", "accommodation", 20, 21),
    ],
)
def test_extra_rates(kind, certification, before, after):
    assert rules.extra_rate_percent(kind, certification, LAST_OLD) == before
    assert rules.extra_rate_percent(kind, certification, FIRST_NEW) == after


def test_host_not_registered_for_vat_pays_nothing_on_everything():
    for day in (LAST_OLD, FIRST_NEW):
        assert rules.room_rate_percent("none", day, vat_registered=False) == 0
        assert rules.extra_rate_percent("drinks", "none", day, vat_registered=False) == 0


def test_unknown_certification_is_an_error():
    with pytest.raises(ValueError):
        rules.room_rate_percent("five-star", LAST_OLD)


@pytest.mark.parametrize(
    ("year", "cents"),
    [(2025, 1_000_000_000), (2026, 1_000_000_000), (2027, 500_000_000), (2030, 500_000_000)],
)
def test_vat_threshold_by_year(year, cents):
    assert rules.vat_threshold_cents(year) == cents


def test_diva_constants():
    assert rules.DIVA_RATE_PERCENT == 15
    assert rules.DIVA_DECLARATION_LINE_CENTS == 5_000_000
    assert rules.diva_due_date(2026) == date(2027, 3, 31)
