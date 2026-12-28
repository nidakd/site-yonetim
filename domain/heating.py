"""Yakıt gideri paylaşımı: pay ölçer dağıtımı, okuma denetimi, eksik okuma için tahmin.

Merkezi ısıtmada toplam giderin %70'i ölçülen tüketime, %30'u kullanım alanına göre paylaşılır
(Merkezi Isıtma ve Sıhhi Sıcak Su Sistemlerinde Isınma ve Sıhhi Sıcak Su Giderlerinin Paylaştırılmasına
İlişkin Yönetmelik, Resmî Gazete 14.04.2008/26847 mükerrer, md. 8). Oran site ayarıdır. Ölçüm yoksa
dairenin önceki dönemleri ya da benzer dairelerin aynı dönemdeki tüketimi esas alınır (md. 11).

Para kuruş (int), tüketim ve alan Fraction/Decimal; float kullanılmaz.
"""

from __future__ import annotations

import re
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction

from .distribution import DistributionError, largest_remainder
from .money import round_half_up

DEFAULT_FIXED_PERCENT = 30
THOUSANDTH = Decimal("0.001")
UNUSUAL_RATIO = 2  # bina geneline göre iki kat fazla ya da yarıdan az
_QUANTITY_RE = re.compile(r"^\d{1,3}(\.\d{3})*(,\d{1,3})?$|^\d+(,\d{1,3})?$|^\d+(\.\d{1,3})?$")


class InvalidQuantity(ValueError):
    pass


def parse_quantity(text: str) -> Decimal:
    """Sayaç değerini okur: '1.234,5', '1234,5', '1234.5'. '1.234' binlik ayraçtır (para ile aynı kural)."""
    cleaned = text.strip().replace(" ", "")
    if not _QUANTITY_RE.match(cleaned):
        raise InvalidQuantity(f"Geçersiz sayı: {text!r}")
    if "," in cleaned or re.match(r"^\d{1,3}(\.\d{3})+$", cleaned):
        cleaned = cleaned.replace(".", "").replace(",", ".")
    return Decimal(cleaned)


def format_quantity(value: Decimal | None) -> str:
    """Decimal('1234.500') → '1.234,5'."""
    if value is None:
        return ""
    whole, _, fraction = f"{abs(value):.3f}".partition(".")
    grouped = f"{int(whole):,}".replace(",", ".")
    fraction = fraction.rstrip("0")
    return ("-" if value < 0 else "") + grouped + (f",{fraction}" if fraction else "")


@dataclass(frozen=True)
class HeatShare:
    fixed: int  # alana göre pay
    variable: int  # tüketime göre pay

    @property
    def amount(self) -> int:
        return self.fixed + self.variable


def distribute_metered[K: Hashable](
    total: int,
    areas: Mapping[K, Fraction | int],
    consumptions: Mapping[K, Fraction | int],
    fixed_percent: Fraction | int = DEFAULT_FIXED_PERCENT,
) -> dict[K, HeatShare]:
    """Toplamı alana ve tüketime göre böler. Σ(fixed + variable) == total, kuruş kaybı olmaz."""
    if not 0 <= fixed_percent <= 100:
        raise DistributionError("Sabit pay oranı 0 ile 100 arasında olmalı.")
    if set(areas) != set(consumptions):
        raise DistributionError("Alan ve tüketim aynı daireler için verilmeli.")
    fixed_total = round_half_up(Fraction(total) * Fraction(fixed_percent) / 100)
    variable_total = total - fixed_total
    if variable_total and not any(consumptions.values()):
        raise DistributionError("Toplam tüketim sıfır; tüketime göre pay hesaplanamaz.")
    zero = dict.fromkeys(areas, 0)
    fixed = largest_remainder(fixed_total, areas) if fixed_total else zero
    variable = largest_remainder(variable_total, consumptions) if variable_total else zero
    return {k: HeatShare(fixed[k], variable[k]) for k in areas}


class ReadingIssue(StrEnum):
    MISSING = "missing"  # ilk ya da son değer yok
    BACKWARDS = "backwards"  # son değer ilkten küçük
    UNUSUAL = "unusual"  # geçen aya göre çok farklı (uyarı; onayı engellemez)


@dataclass(frozen=True)
class Reading:
    first: Decimal | None
    last: Decimal | None
    previous: Decimal | None = None  # geçen dönemin tüketimi

    @property
    def consumption(self) -> Decimal | None:
        if self.first is None or self.last is None or self.last < self.first:
            return None
        return self.last - self.first


def check_readings[K: Hashable](readings: Mapping[K, Reading]) -> dict[K, ReadingIssue]:
    """Her daire için en önemli sorun. 'Çok farklı' ölçütü binanın ortak değişimine göredir: soğuyan
    havada herkesin tüketimi arttığında uyarı çıkmaz, yalnızca binadan ayrışan daire işaretlenir."""
    issues: dict[K, ReadingIssue] = {}
    ratios: dict[K, Fraction] = {}
    for key, r in readings.items():
        if r.first is None or r.last is None:
            issues[key] = ReadingIssue.MISSING
        elif r.last < r.first:
            issues[key] = ReadingIssue.BACKWARDS
        elif r.previous:
            ratios[key] = Fraction(r.last - r.first) / Fraction(r.previous)
    building = _median(list(ratios.values())) if len(ratios) >= 3 else Fraction(1)
    if building == 0:
        building = Fraction(1)
    for key, ratio in ratios.items():
        relative = ratio / building
        if relative > UNUSUAL_RATIO or relative < Fraction(1, UNUSUAL_RATIO):
            issues[key] = ReadingIssue.UNUSUAL
    return issues


def _median(values: list[Fraction]) -> Fraction:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def estimate_consumption(
    own_history: Sequence[Decimal], area: Decimal | None, neighbours: Sequence[tuple[Decimal | None, Decimal]]
) -> tuple[Decimal, str] | None:
    """Eksik okuma için tahmin ve dayanağı ('own' ya da 'similar'); dayanak yoksa None.

    Önce dairenin kendi geçmiş ortalaması (çağıran, varsa geçen yılın aynı ayını verir); yoksa okunan
    dairelerin (alan, tüketim) m² başına ortalaması, alan bilinmiyorsa düz ortalaması."""
    if own_history:
        mean = Fraction(sum(own_history, Decimal(0))) / len(own_history)
        return _round_quantity(mean), "own"
    if not neighbours:
        return None
    with_area = [(a, c) for a, c in neighbours if a]
    if area and with_area:
        per_m2 = Fraction(sum(c for _, c in with_area)) / Fraction(sum(a for a, _ in with_area))
        return _round_quantity(per_m2 * Fraction(area)), "similar"
    return _round_quantity(Fraction(sum(c for _, c in neighbours)) / len(neighbours)), "similar"


def _round_quantity(value: Fraction) -> Decimal:
    return Decimal(round_half_up(value * 1000)) * THOUSANDTH


def season_start(day, first_month: int = 10):
    """Günün ait olduğu yakıt sezonunun ilk günü. first_month=10: Ekim 2026 – Eylül 2027 tek sezondur."""
    year = day.year if day.month >= first_month else day.year - 1
    return day.replace(year=year, month=first_month, day=1)
