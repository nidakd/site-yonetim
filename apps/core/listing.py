"""Uzun listeler için ortak arama, süzme, sıralama ve sayfalama.

Adres çubuğundaki parametreler: `q` arama, `sirala` alan (`-` ile azalan), `sayfa` sayfa no. Tanınmayan değer
yok sayılır; adres elle bozulsa da sayfa hata vermez.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from django.core.paginator import Paginator

SortKey = Sequence[str] | Callable[[Any], Any]


class Listing:
    """`sorts`: ad → sorgu alanları (sorgu kümesi) ya da anahtar fonksiyonu (liste)."""

    def __init__(
        self, request, items, *, sorts: Mapping[str, SortKey] | None = None, default: str = "", size: int = 50
    ):
        self.params = request.GET.copy()
        self.params.pop("sayfa", None)
        self.sorts = sorts or {}
        raw = request.GET.get("sirala", "")
        self.sort = raw if raw.lstrip("-") in self.sorts and raw.count("-") <= 1 else default
        self.page = Paginator(self._sorted(items), size).get_page(request.GET.get("sayfa"))

    def _sorted(self, items):
        key = self.sorts.get(self.sort.lstrip("-"))
        if key is None:
            return items
        down = self.sort.startswith("-")
        if callable(key):
            return sorted(items, key=key, reverse=down)
        fields = [f[1:] if f.startswith("-") else f"-{f}" for f in key] if down else list(key)
        return items.order_by(*fields, "-pk" if down else "pk")

    @property
    def count(self) -> int:
        return self.page.paginator.count

    def url(self, **changes) -> str:
        params = self.params.copy()
        for name, value in changes.items():
            if value in (None, ""):
                params.pop(name, None)
            else:
                params[name] = value
        return f"?{params.urlencode()}"

    def sort_state(self, name: str) -> tuple[str, str]:
        """Başlığa tıklanınca gidilecek adres ve `aria-sort` değeri."""
        if self.sort == name:
            return self.url(sirala=f"-{name}"), "ascending"
        if self.sort == f"-{name}":
            return self.url(sirala=name), "descending"
        return self.url(sirala=name), "none"

    def previous_url(self) -> str:
        return self.url(sayfa=self.page.previous_page_number())

    def next_url(self) -> str:
        return self.url(sayfa=self.page.next_page_number())


def choice(request, name: str, allowed) -> str:
    """Süzgeç değeri; izin verilenlerden değilse boş."""
    value = request.GET.get(name, "")
    return value if value in allowed else ""


def number(request, name: str) -> int | None:
    value = request.GET.get(name, "")
    return int(value) if value.isascii() and value.isdigit() and len(value) < 10 else None


def search_text(request) -> str:
    """Arama kutusunun metni; veritabanının kabul etmediği NUL karakteri atılır, uzunluk sınırlanır."""
    return request.GET.get("q", "").replace("\x00", "").strip()[:100]
