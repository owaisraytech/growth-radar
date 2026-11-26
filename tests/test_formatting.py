import pytest

from radar.formatting import MINUS, count, days, eur, pct, pp


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (4_210_000, "€4.2m"),
        (850_000, "€850k"),
        (12_400, "€12k"),
        (1_250, "€1.2k"),
        (640, "€640"),
        (-1_500_000, f"{MINUS}€1.5m"),
    ],
)
def test_eur(value: float, expected: str):
    assert eur(value) == expected


def test_eur_signed():
    assert eur(250_000, signed=True) == "+€250k"


@pytest.mark.parametrize(
    ("value", "expected"),
    [(-0.583, f"{MINUS}58%"), (0.054, "+5.4%"), (0.0, "0%"), (0.0004, "0%")],
)
def test_pct(value: float, expected: str):
    assert pct(value) == expected


def test_pct_unsigned():
    assert pct(0.25, signed=False) == "25%"


def test_pp_days_count():
    assert pp(-0.16) == f"{MINUS}16 pp"
    assert days(11) == "11 days"
    assert days(1) == "1 day"
    assert count(12345) == "12,345"
