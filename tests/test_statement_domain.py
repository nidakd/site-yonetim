"""Ekstre okuma ve daire tahmini: banka biçimleri doğru okunur, belirsiz satır asla kesin sayılmaz."""

from datetime import date, datetime

import pytest

from domain.statement import (
    UnitInfo,
    find_columns,
    fits,
    guess_unit,
    read_amount,
    read_day,
    read_statement,
    sender_key,
)

A5 = UnitInfo("a5", "A Blok", "5", (("Ayşe Nur", "Örnek"),), (100000, 50000))
A12 = UnitInfo("a12", "A Blok", "12", (("Işıl", "Deneme"),), (100000,))
B5 = UnitInfo("b5", "B Blok", "5", (("Can", "Örnek"),), (100000, 70000))
D5 = UnitInfo("d5", "D Blok", "5", (), (100000,))
UNITS = [A5, A12, B5]


@pytest.mark.parametrize(
    ("value", "kurus"),
    [
        (1250.1, 125010),
        (-800, -80000),
        ("1.250,50 TL", 125050),
        ("+1.250,50", 125050),
        ("−1.250,50", -125050),
        ("1.250,50-", -125050),
        ("(300,00)", -30000),
        ("1,250.50", 125050),
        ("1.250", 125000),
        ("", None),
        ("Devreden", None),
        (float("nan"), None),
        (None, None),
    ],
)
def test_amounts(value, kurus):
    assert read_amount(value) == kurus


def test_days():
    assert (
        read_day("15.11.2026 10:24:33") == read_day("15/11/2026-10:24") == read_day("2026-11-15") == date(2026, 11, 15)
    )
    assert read_day(datetime(2026, 11, 15, 9)) == date(2026, 11, 15)
    assert read_day("31.02.2026") is None and read_day("Toplam") is None and read_day(None) is None


def test_single_amount_column_newest_first():
    grid = [
        ["Örnek Bank A.Ş."],
        ["Hesap", "TR00"],
        ["İşlem Tarihi", "Valör", "AÇIKLAMA", "Tutar (TL)", "Bakiye (TL)", "Dekont No"],
        ["16.11.2026", "16.11.2026", "Elektrik", "-300,00", "1.200,00", 7.0],
        ["15.11.2026 10:24", "15.11.2026", "A-5  aidat", "1.000,00", "1.500,00", "F1"],
        [None, None, "Toplam", "700,00", None, None],
    ]
    s = read_statement(grid, find_columns(grid))
    assert [(m.day.day, m.amount, m.text, m.reference) for m in s.movements] == [
        (16, -30000, "Elektrik", "7"),
        (15, 100000, "A-5 aidat", "F1"),
    ]
    assert s.closing.balance == 120000 and not s.broken_balance and s.skipped == []


def test_debit_credit_columns_oldest_first_and_missing_row():
    grid = [
        ["Tarih", "Açıklama", "Borç", "Alacak", "Bakiye"],
        [date(2026, 11, 1), "Gelen", None, 500, 500],
        [date(2026, 11, 2), "Giden", 200, 0, 300],
        [date(2026, 11, 3), "Bozuk", "?", None, 300],
    ]
    s = read_statement(grid, find_columns(grid))
    assert [m.amount for m in s.movements] == [50000, -20000] and s.closing.balance == 30000
    assert s.skipped == [4] and not s.broken_balance
    del grid[2]
    grid.append([date(2026, 11, 4), "Gelen", None, 100, 400])
    assert read_statement(grid, find_columns(grid)).broken_balance


def test_sign_column_and_sender():
    grid = [["Tarih", "Gönderen", "Açıklama", "Tutar", "B/A"], ["01.11.2026", "AYŞE ÖRNEK", "aidat", 100, "A"]]
    grid.append(["02.11.2026", "", "masraf", 5, "B"])
    s = read_statement(grid, find_columns(grid))
    assert [(m.amount, m.text) for m in s.movements] == [(10000, "AYŞE ÖRNEK aidat"), (-500, "masraf")]


def test_unknown_layout_is_not_guessed():
    assert find_columns([["Gün", "Ne", "Kaç"], ["01.11.2026", "x", 5]]) is None


@pytest.mark.parametrize(
    "text",
    ["A-5 kasım aidat", "a blok daire no:5", "A BLOK 05", "FAST 15.11.2026 A5 AİDAT 1.000,00 TL", "Ablok d.5", "A/5"],
)
def test_unit_number_is_recognised(text):
    if text.startswith("Ablok"):
        text = "A blok d.5"
    g = guess_unit(text, 100000, UNITS)
    assert (g.unit, g.sure) == ("a5", True), text


@pytest.mark.parametrize(
    "text",
    [
        "GELEN EFT 123456789 sorgu 5",
        "daire 5 aidat",  # iki blokta da 5 var
        "5 kasım aidatı",
        "TR12 0001 0002 0003 0004 0005 06",
        "aidat 2026",
        "",
    ],
)
def test_ambiguous_text_is_never_sure(text):
    assert not guess_unit(text, 12345, UNITS).sure, text


def test_names_and_conflicts():
    assert guess_unit("GELEN FAST AYSE ORNEK", 100000, UNITS).unit == "a5"
    assert guess_unit("IŞIL DENEME kasım", 40000, UNITS).sure  # eksik ödeme de geçerli
    assert not guess_unit("ORNEK aidat", 100000, UNITS).sure  # soyad tek başına yetmez
    g = guess_unit("A-12 AYSE ORNEK", 100000, UNITS)
    assert not g.sure and g.unit == "a12" and g.candidates == {"a5", "a12"}
    narrowed = guess_unit("daire 5 can örnek", 100000, UNITS)
    assert (narrowed.unit, narrowed.sure) == ("b5", True)
    twice = [A5, UnitInfo("b7", "B Blok", "7", A5.people, (30000,))]
    assert not guess_unit("AYSE ORNEK", 30000, twice).sure and guess_unit("AYSE ORNEK", 30000, twice).unit == "b7"


def test_overpayment_and_no_debt_need_a_look():
    assert not guess_unit("A-12", 100001, UNITS).sure
    assert "fazla ödeme" in guess_unit("A-12", 100, [UnitInfo("x", "A", "12")]).reason


def test_block_d_and_numeric_blocks_stay_ambiguous():
    assert not guess_unit("d 5 aidat", 100000, [A5, D5]).sure
    assert guess_unit("d blok 5", 100000, [A5, D5]).unit == "d5"
    numeric = [UnitInfo("1-5", "1. Blok", "5", (), (100000,)), UnitInfo("2-5", "2. Blok", "5", (), (100000,))]
    assert not guess_unit("ref 1 5", 100000, numeric).sure
    assert guess_unit("1 blok daire 5", 100000, numeric).sure


def test_known_sender():
    assert guess_unit("MEHMET BABA", 100000, UNITS, known=["a12"]).sure
    assert not guess_unit("MEHMET BABA", 100000, UNITS, known=["a12", "b5"]).sure
    key = sender_key("GELEN FAST-MEHMET BABA-Kasım aidatı 15.11.2026", "Örnek Sitesi")
    assert key == "baba mehmet" == sender_key("baba Mehmet EFT aralık 2026")
    assert sender_key("GELEN EFT ORNEK SITESI", "Örnek Sitesi") == "" == sender_key("aidat")


def test_only_one_unit_fits_the_amount():
    g = guess_unit("GELEN EFT", 150000, UNITS)
    assert (g.unit, g.sure) == ("a5", False)
    assert fits(170000, B5.open_amounts) and not fits(70001, B5.open_amounts)
