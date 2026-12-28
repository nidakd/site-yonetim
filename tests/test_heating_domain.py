"""Yakıt paylaşımı: toplam korunur, okuma sorunları yakalanır, yapıştırılan liste doğru daireye gider."""

from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from domain.chartscale import compact_try, nice_ticks
from domain.distribution import DistributionError
from domain.heating import (
    InvalidQuantity,
    Reading,
    ReadingIssue,
    check_readings,
    distribute_metered,
    estimate_consumption,
    format_quantity,
    parse_quantity,
    season_start,
)
from domain.paste import parse_unit_table, unit_key

quantities = st.decimals(min_value=0, max_value=10**6, places=3)
areas = st.decimals(min_value=1, max_value=2000, places=2)


@given(
    total=st.integers(1, 10**11),
    rows=st.lists(st.tuples(areas, quantities), min_size=1, max_size=80),
    percent=st.integers(0, 100),
)
def test_metered_total_always_equals_bill(total, rows, percent):
    if not any(c for _, c in rows):
        rows[0] = (rows[0][0], Decimal(1))
    shares = distribute_metered(
        total,
        {i: Fraction(a) for i, (a, _) in enumerate(rows)},
        {i: Fraction(c) for i, (_, c) in enumerate(rows)},
        percent,
    )
    assert sum(s.amount for s in shares.values()) == total
    assert all(s.fixed >= 0 and s.variable >= 0 for s in shares.values())
    assert all(shares[i].variable == 0 for i, (_, c) in enumerate(rows) if c == 0)


def test_metered_thirty_seventy():
    shares = distribute_metered(100000, {"a": 100, "b": 100}, {"a": 30, "b": 10}, 30)
    assert (shares["a"].fixed, shares["a"].variable) == (15000, 52500)
    assert (shares["b"].fixed, shares["b"].variable) == (15000, 17500)


def test_metered_rejects_impossible_input():
    with pytest.raises(DistributionError, match="tüketim sıfır"):
        distribute_metered(100, {"a": 1}, {"a": 0}, 30)
    assert distribute_metered(100, {"a": 1}, {"a": 0}, 100)["a"].amount == 100  # tüketim payı yoksa sorun değil
    with pytest.raises(DistributionError):
        distribute_metered(100, {"a": 1}, {"b": 1}, 30)
    with pytest.raises(DistributionError):
        distribute_metered(100, {"a": 1}, {"a": 1}, 101)


def test_reading_issues():
    d = Decimal
    issues = check_readings(
        {
            "missing": Reading(d(10), None),
            "backwards": Reading(d(10), d(9)),
            "zero": Reading(d(10), d(10)),
            "fine": Reading(d(0), d(12), d(10)),
        }
    )
    assert issues == {"missing": ReadingIssue.MISSING, "backwards": ReadingIssue.BACKWARDS}
    assert Reading(d(10), d(9)).consumption is None


def test_unusual_is_relative_to_the_building():
    d = Decimal
    readings = {i: Reading(d(0), d(30), d(10)) for i in range(9)}  # soğudu: herkes üç kat
    readings["same"] = Reading(d(0), d(10), d(10))  # bina üç katına çıkarken yerinde saydı
    readings["huge"] = Reading(d(0), d(90), d(10))
    assert check_readings(readings) == {"same": ReadingIssue.UNUSUAL, "huge": ReadingIssue.UNUSUAL}


def test_estimates():
    d = Decimal
    assert estimate_consumption([d(10), d(20)], d(100), []) == (d("15.000"), "own")
    assert estimate_consumption([], d(50), [(d(100), d(10)), (d(100), d(30))]) == (d("10.000"), "similar")
    assert estimate_consumption([], None, [(None, d(10)), (d(100), d(30))]) == (d("20.000"), "similar")
    assert estimate_consumption([], d(50), []) is None


@pytest.mark.parametrize(
    ("text", "value"),
    [("1.234,5", "1234.5"), ("1234,567", "1234.567"), ("1234.5", "1234.5"), ("1.234", "1234"), ("0", "0")],
)
def test_parse_quantity(text, value):
    assert parse_quantity(text) == Decimal(value)


@pytest.mark.parametrize("text", ["", "-5", "abc", "1,2345", "1e5", "NaN", "1,2,3"])
def test_parse_quantity_rejects(text):
    with pytest.raises(InvalidQuantity):
        parse_quantity(text)


@given(quantities)
def test_quantity_roundtrip(value):
    assert parse_quantity(format_quantity(value)) == value


def test_season_start():
    assert season_start(date(2026, 12, 28)) == date(2026, 10, 1)
    assert season_start(date(2027, 3, 31)) == date(2026, 10, 1)
    assert season_start(date(2026, 9, 30)) == date(2025, 10, 1)


UNITS = [(1, "A Blok", "1"), (2, "A Blok", "2"), (3, "B Blok", "1")]


@pytest.mark.parametrize("text", ["A-1", "a blok · 1", "A Blok No 1", "A / 01", "A BLOK DAİRE 1"])
def test_unit_key(text):
    assert unit_key(text) == "a-1"


def test_paste_by_name_and_block_column():
    result = parse_unit_table("Daire\tTutar\nB-1\t30\nA Blok 2\t20\n", UNITS, 1)
    assert result.values == {3: ["30"], 2: ["20"]} and not result.errors and not result.by_order
    result = parse_unit_table("A Blok;1;100;120", UNITS, 2)
    assert result.values == {1: ["100", "120"]}


def test_paste_in_screen_order():
    result = parse_unit_table("10\n20\n30", UNITS, 1)
    assert result.by_order and result.values == {1: ["10"], 2: ["20"], 3: ["30"]}
    assert "eşit değil" in parse_unit_table("10\n20", UNITS, 1).errors[0]


def test_paste_errors():
    result = parse_unit_table("A-1\t5\nC-9\t5\nA-1\t6\nA-2\t1\t2\t3", UNITS, 1)
    assert len(result.errors) == 3 and "bulunamadı" in result.errors[0] and "iki kez" in result.errors[1]
    twins = [(1, "A", "1"), (2, "A Blok", "1")]
    assert "birden çok" in parse_unit_table("A-1\t5", twins, 1).errors[0]


@given(st.integers(-(10**12), 10**12), st.integers(0, 10**12))
def test_ticks_cover_the_data(low, high):
    if low > high:
        low, high = high, low
    ticks = nice_ticks(low, high)
    assert ticks[0] <= min(low, 0) and ticks[-1] >= max(high, 0) and 0 in ticks and 2 <= len(ticks) <= 7


def test_compact_amounts():
    assert [compact_try(v * 100) for v in (0, 900, 2500, 40000, 1250000, -30000)] == [
        "0",
        "900",
        "2.500",
        "40 bin",
        "1,25 mn",
        "-30 bin",
    ]
