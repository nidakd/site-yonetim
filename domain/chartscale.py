"""Grafik ekseni: yuvarlak bölmeler ve kısa Türkçe tutar etiketleri. Girdi kuruştur, çıktı tam sayıdır."""

from __future__ import annotations


def nice_ticks(low: int, high: int, count: int = 4) -> list[int]:
    """0'ı içeren, 1-2-2,5-5 adımlı eksen değerleri (kuruş). İlk ≤ low, son ≥ high."""
    low, high = min(low, 0), max(high, 0)
    if low == high:
        return [0, 10000]
    step = nice_step((high - low + count - 1) // count)
    start = low // step * step
    ticks = [start]
    while ticks[-1] < high:
        ticks.append(ticks[-1] + step)
    return ticks


def nice_step(raw: int) -> int:
    """raw'a eşit ya da ondan büyük en küçük 'yuvarlak' adım; en az 1 TL."""
    power = 100
    while True:
        for factor in (10, 20, 25, 50):
            step = power * factor // 10
            if step >= raw:
                return step
        power *= 10


def compact_try(kurus: int) -> str:
    """1.250.000 TL → '1,25 mn', 40.000 TL → '40 bin', 900 TL → '900'."""
    sign, lira = ("-" if kurus < 0 else ""), abs(kurus) // 100
    for size, word in ((1_000_000, "mn"), (1_000, "bin")):
        if lira >= size and (word == "mn" or lira >= 10_000 or lira % 1000 == 0):
            hundredths = (lira * 100 + size // 2) // size
            whole, rest = divmod(hundredths, 100)
            decimals = f",{rest:02d}".rstrip("0").rstrip(",") if rest else ""
            return f"{sign}{whole}{decimals} {word}"
    return f"{sign}{lira:,}".replace(",", ".")
