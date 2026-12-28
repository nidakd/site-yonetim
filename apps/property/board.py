"""Zil panosu: sitenin daireleri blok blok, borç durumuna göre renkli.

Durumlar raporlarla aynı kaynaktan gelir: borç defter bakiyesidir, "gecikmiş" ise 60 günü geçmiş açık borçtur.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .models import Unit


@dataclass(frozen=True)
class Bell:
    unit: Unit
    balance: int
    status: str  # "" (borcu yok), "debt", "late"


@dataclass
class BoardBlock:
    name: str
    bells: list[Bell] = field(default_factory=list)


@dataclass
class Board:
    blocks: list[BoardBlock]
    units: int = 0
    debtors: int = 0
    late: int = 0


def door_board(site, *, today: date) -> Board:
    """Sorgu sayısı daire sayısından bağımsızdır. Gerçek panodaki gibi üst katlar (büyük numaralar) üsttedir."""
    from apps.reports.figures import OLD_DEBT_DAYS, open_debts
    from apps.reports.services import unit_balances

    balances = unit_balances(site)
    old = {d["unit_id"] for d in open_debts([site.pk]) if (today - d["due_date"]).days > OLD_DEBT_DAYS}
    blocks: dict[int | None, BoardBlock] = {}
    board = Board([])
    for unit in Unit.objects.filter(site=site, is_archived=False).select_related("block"):
        balance = balances.get(unit.pk, 0)
        status = "" if balance <= 0 else "late" if unit.pk in old else "debt"
        block = blocks.setdefault(unit.block_id, BoardBlock(unit.block.name if unit.block_id else "Bloksuz daireler"))
        block.bells.append(Bell(unit, balance, status))
        board.units += 1
        board.debtors += bool(status)
        board.late += status == "late"
    for block in blocks.values():
        block.bells.reverse()
    board.blocks = list(blocks.values())
    return board
