"""Sunucuda üretilen SVG grafikler (dış kütüphane yok).

Her grafik `components/chart.html` ile çizilir: başlık, gösterge, geniş ve dar iki SVG (telefonda yazılar
küçülmesin diye), üzerine gelince değer ve ekran okuyucu/klavye için tablo karşılığı. Renkler sabit
anlam taşır: mavi borçlandırma, yeşil para girişi, turuncu gider. Metinler hiçbir zaman seri renginde değildir.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from domain.chartscale import compact_try, nice_ticks
from domain.money import format_try

BLUE, TEAL, AMBER, GRAY = "#1f5bd8", "#0d9488", "#d97706", "#98a2b3"
INK, MUTED, GRID, AXIS = "#1d2433", "#5b6475", "#e4e7ec", "#98a2b3"
WIDE, NARROW = 560, 340


@dataclass(frozen=True)
class Series:
    name: str
    color: str
    values: Sequence[int | None]


@dataclass
class Chart:
    title: str
    subtitle: str
    headers: list[str]
    rows: list[list[str]]  # tablo karşılığı
    wide: SafeString
    narrow: SafeString
    legend: list[Series] = field(default_factory=list)
    is_empty: bool = False
    empty_text: str = "Gösterilecek kayıt yok."


def _text(x, y, text, *, anchor="middle", color=MUTED, size=12, weight=400) -> str:
    return (
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="{color}" font-size="{size}" '
        f'font-weight="{weight}">{escape(text)}</text>'
    )


def _svg(width: int, height: int, body: list[str], label: str) -> SafeString:
    # Tüm değişken metinler escape edilir; geri kalanı bu modülün ürettiği sayılardır.
    return mark_safe(  # noqa: S308
        f'<svg viewBox="0 0 {width} {height}" class="viz w-full" role="group" aria-label="{escape(label)}">'
        + "".join(body)
        + "</svg>"
    )


def _band(tip: list[str], inner: str, hit: str) -> str:
    text = escape("\n".join(tip))
    return f'<g class="viz-band" tabindex="0" role="img" aria-label="{text}" data-tip="{text}">{hit}{inner}</g>'


def _column(x: int, width: int, base: int, top: int, color: str) -> str:
    """Tabanda köşeli, veri ucunda 4 px yuvarlak sütun; negatif değerde aşağı uzar."""
    height = abs(base - top)
    if height == 0:
        return ""
    r = min(4, height, width // 2)
    d = -1 if top < base else 1
    return (
        f'<path fill="{color}" d="M{x} {base}V{top - d * r}Q{x} {top} {x + r} {top}H{x + width - r}'
        f'Q{x + width} {top} {x + width} {top - d * r}V{base}Z"/>'
    )


def columns(
    title: str,
    categories: Sequence[tuple[str, str]],
    series: Sequence[Series],
    *,
    subtitle: str = "",
    head: str = "Ay",
    empty_text: str = "Gösterilecek kayıt yok.",
) -> Chart:
    """Yan yana sütunlar. `categories`: (eksende kısa ad, ipucu ve tabloda tam ad). Değerler kuruş."""
    values = [v for s in series for v in s.values if v is not None]
    ticks = nice_ticks(min(values, default=0), max(values, default=0))
    low, high = ticks[0], ticks[-1]

    def draw(width: int) -> SafeString:
        height, left, right, top, bottom = 230, 54, 6, 24, 26
        plot = height - top - bottom

        def y(v: int) -> int:
            return top + (high - v) * plot // (high - low)

        body = [_text(left - 8, 12, "TL", anchor="end")]
        for t in ticks:
            color = AXIS if t == 0 else GRID
            body.append(f'<line x1="{left}" x2="{width - right}" y1="{y(t)}" y2="{y(t)}" stroke="{color}"/>')
            body.append(_text(left - 8, y(t) + 4, compact_try(t), anchor="end"))
        slot = (width - left - right) / max(len(categories), 1)
        bar = max(3, min(24, int((slot - 6 - 2 * (len(series) - 1)) / len(series))))
        every = 2 if width == NARROW and len(categories) > 7 else 1
        for i, (short, full) in enumerate(categories):
            x0 = left + i * slot
            start = int(x0 + (slot - bar * len(series) - 2 * (len(series) - 1)) / 2)
            marks = "".join(
                _column(start + n * (bar + 2), bar, y(0), y(s.values[i]), s.color)
                for n, s in enumerate(series)
                if s.values[i] is not None
            )
            hit = (
                f'<rect class="viz-hit" x="{x0:.1f}" y="{top}" width="{slot:.1f}" height="{plot}" fill="transparent"/>'
            )
            tip = [full, *(f"{s.name}: {_value(s.values[i])}" for s in series)]
            body.append(_band(tip, marks, hit))
            if (len(categories) - 1 - i) % every == 0:
                body.append(_text(f"{x0 + slot / 2:.1f}", height - 8, short))
        return _svg(width, height, body, title)

    return Chart(
        title=title,
        subtitle=subtitle,
        headers=[head, *(s.name for s in series)],
        rows=[[full, *(_value(s.values[i]) for s in series)] for i, (_, full) in enumerate(categories)],
        wide=draw(WIDE),
        narrow=draw(NARROW),
        legend=list(series) if len(series) > 1 else [],
        is_empty=not any(values),
        empty_text=empty_text,
    )


def _value(v: int | None) -> str:
    return "—" if v is None else format_try(v)


@dataclass(frozen=True)
class Bar:
    label: str
    value: int
    note: str = ""  # ipucunda ve tabloda ek bilgi


def bars(
    title: str,
    items: Sequence[Bar],
    *,
    color: str = BLUE,
    subtitle: str = "",
    head: str = "",
    value_head: str = "Tutar",
    note_head: str = "",
    maximum: int | None = None,
    show: Callable[[int], str] = format_try,
    empty_text: str = "Gösterilecek kayıt yok.",
) -> Chart:
    """Yatay çubuklar; değer çubuğun ucunda yazar. `maximum` oranlarda 100'dür (arkada iz çizilir)."""
    top_value = maximum or max([i.value for i in items], default=0) or 1

    def draw(width: int) -> SafeString:
        row, label_w = 34, 150 if width == WIDE else 112
        value_w = 104 if maximum is None else 52
        room = width - label_w - value_w
        limit = 22 if width == WIDE else 16
        body = []
        for i, item in enumerate(items):
            y0 = i * row
            length = max(item.value, 0) * room // top_value
            mark = ""
            if maximum is not None:
                mark += f'<rect x="{label_w}" y="{y0 + 10}" width="{room}" height="14" rx="4" fill="#dce7fe"/>'
            if length:
                r = min(4, length)
                mark += (
                    f'<path fill="{color}" d="M{label_w} {y0 + 10}h{length - r}q{r} 0 {r} {r}v{14 - 2 * r}'
                    f'q0 {r} -{r} {r}h-{length - r}z"/>'
                )
            name = item.label if len(item.label) <= limit else item.label[: limit - 1].rstrip() + "…"
            end = room if maximum is not None else length
            mark += _text(0, y0 + 21, name, anchor="start", color=INK, size=13)
            mark += _text(label_w + end + 8, y0 + 21, show(item.value), anchor="start", color=INK, weight=600)
            hit = f'<rect class="viz-hit" x="0" y="{y0}" width="{width}" height="{row}" rx="4" fill="transparent"/>'
            tip = [item.label, f"{value_head}: {show(item.value)}", *([item.note] if item.note else [])]
            body.append(_band(tip, mark, hit))
        return _svg(width, max(len(items), 1) * row, body, title)

    with_note = any(i.note for i in items)
    return Chart(
        title=title,
        subtitle=subtitle,
        headers=[head, value_head, *([note_head] if with_note else [])],
        rows=[[i.label, show(i.value), *([i.note] if with_note else [])] for i in items],
        wide=draw(WIDE),
        narrow=draw(NARROW),
        is_empty=not any(i.value for i in items) and maximum is None or not items,
        empty_text=empty_text,
    )


def sparkline(values: Sequence[int | None], label: str, *, maximum: int = 100) -> SafeString:
    """Küçük eğilim çizgisi; yalnızca eğilimi gösterir, son değer yanında yazıyla verilir."""
    points = [(i, v) for i, v in enumerate(values) if v is not None]
    if len(points) < 2:
        return mark_safe("")
    width, height, pad = 96, 28, 4
    step = (width - 2 * pad) / max(len(values) - 1, 1)

    def xy(i: int, v: int) -> str:
        return f"{pad + i * step:.1f},{height - pad - min(v, maximum) * (height - 2 * pad) // maximum}"

    line = " ".join(xy(i, v) for i, v in points)
    x, y = xy(*points[-1]).split(",")
    return mark_safe(  # noqa: S308 - etiket escape edilir, gerisi sayıdır
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
        f'aria-label="{escape(label)}">'
        f'<polyline points="{line}" fill="none" stroke="{GRAY}" stroke-width="2" stroke-linejoin="round" '
        f'stroke-linecap="round"/><circle cx="{x}" cy="{y}" r="4" fill="{BLUE}" stroke="#fff" stroke-width="2"/></svg>'
    )


MONTHS_SHORT = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()


def month_categories(months) -> list[tuple[str, str]]:
    from .templatetags.ui import period

    return [(MONTHS_SHORT[m.month - 1], period(m)) for m in months]
