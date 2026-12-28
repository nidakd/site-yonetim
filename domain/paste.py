"""Excel'den yapıştırılan daire listesini okur: daire adını tanır, değerleri metin olarak ayırır.

Kabul edilen satırlar (sütunlar sekme ya da noktalı virgülle ayrılır):
    A-12 <sekme> 1.250,00            daire, değer
    A Blok <sekme> 12 <sekme> 1250   blok, daire no, değer
    1.250,00                         yalnızca değer; satır sayısı daire sayısına eşitse sırayla
"""

from __future__ import annotations

import re
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field

_LOWER = str.maketrans("ıİIÇĞÖŞÜçğöşü", "iiicgosucgosu")
_SKIP = {"blok", "blogu", "daire", "no", "d"}


def unit_key(text: str) -> str:
    """'A Blok · 12', 'A-12', 'a / 12' → 'a-12'."""
    words = re.findall(r"[a-z0-9]+", text.translate(_LOWER).lower())
    kept = [w for w in words if w not in _SKIP]
    return "-".join(w.lstrip("0") or "0" if w.isdigit() else w for w in kept)


@dataclass
class PasteResult[K: Hashable]:
    values: dict[K, list[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    by_order: bool = False  # daire adı yoktu; satırlar sırayla eşleşti


def parse_unit_table[K: Hashable](
    text: str, units: Sequence[tuple[K, str | None, str]], columns: int
) -> PasteResult[K]:
    """`units`: (kimlik, blok adı, daire no), ekrandaki sırayla. `columns`: daireden sonra beklenen değer sayısı."""
    result: PasteResult[K] = PasteResult()
    lines = [(n, _cells(line)) for n, line in enumerate(text.splitlines(), 1) if line.strip()]
    if not lines:
        result.errors.append("Yapıştırılan alan boş.")
        return result
    keys: dict[str, list[K]] = {}
    for key, block, number in units:
        keys.setdefault(unit_key(f"{block or ''} {number}"), []).append(key)

    if all(len(cells) == columns for _, cells in lines):
        if len(lines) != len(units):
            result.errors.append(
                f"Daire adı yok ve satır sayısı ({len(lines)}) daire sayısına ({len(units)}) eşit değil."
            )
            return result
        result.by_order = True
        result.values = {key: cells for (key, _, _), (_, cells) in zip(units, lines, strict=True)}
        return result

    for number, cells in lines:
        if len(cells) not in (columns + 1, columns + 2):
            result.errors.append(f"{number}. satır: {columns + 1} sütun bekleniyordu, {len(cells)} sütun var.")
            continue
        name = " ".join(cells[:-columns])
        found = keys.get(unit_key(name), [])
        if not found:
            if number == lines[0][0] and not any(ch.isdigit() for ch in "".join(cells[-columns:])):
                continue  # başlık satırı
            result.errors.append(f"{number}. satır: “{name}” adlı daire bulunamadı.")
        elif len(found) > 1:
            result.errors.append(f"{number}. satır: “{name}” birden çok daireye uyuyor; blok adını da yazın.")
        elif found[0] in result.values:
            result.errors.append(f"{number}. satır: “{name}” listede iki kez geçiyor.")
        else:
            result.values[found[0]] = cells[-columns:]
    return result


def _cells(line: str) -> list[str]:
    separator = "\t" if "\t" in line else ";"
    return [cell.strip() for cell in line.strip("\r\n").split(separator)]
