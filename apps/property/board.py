"""Zil panosu: sitenin daireleri blok blok, borç durumuna göre renkli.

Durumlar raporlarla aynı kaynaktan gelir: borç defter bakiyesidir, "gecikmiş" ise 60 günü geçmiş açık borçtur.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .models import Block, Unit


@dataclass(frozen=True)
class Bell:
    unit: Unit
    balance: int
    status: str  # "" (borcu yok), "debt", "late"


@dataclass
class BoardBlock:
    name: str
    block: Block | None = None
    bells: list[Bell] = field(default_factory=list)
    debtors: int = 0
    debt: int = 0


@dataclass
class Board:
    blocks: list[BoardBlock]
    money: bool = True  # False: mali bilgi görülemez; ziller renksizdir ve borç hakkında bir şey söylemez
    units: int = 0
    debtors: int = 0
    late: int = 0


def is_late(due_date: date, today: date) -> bool:
    from apps.reports.figures import OLD_DEBT_DAYS

    return (today - due_date).days > OLD_DEBT_DAYS


def bell_status(balance: int, late: bool) -> str:
    return "" if balance <= 0 else "late" if late else "debt"


def late_unit_ids(site, today: date) -> set[int]:
    from apps.reports.figures import open_debts

    return {d["unit_id"] for d in open_debts([site.pk]) if is_late(d["due_date"], today)}


def door_board(site, *, today: date, money: bool = True) -> Board:
    """Sorgu sayısı daire sayısından bağımsızdır. Gerçek panodaki gibi üst katlar (büyük numaralar) üsttedir."""
    from apps.reports.services import unit_balances

    balances = unit_balances(site) if money else {}
    old = late_unit_ids(site, today) if money else set()
    blocks: dict[int | None, BoardBlock] = {}
    board = Board([], money=money)
    for unit in Unit.objects.filter(site=site, is_archived=False).select_related("block"):
        balance = balances.get(unit.pk, 0)
        status = bell_status(balance, unit.pk in old)
        block = blocks.setdefault(
            unit.block_id, BoardBlock(unit.block.name if unit.block_id else "Bloksuz daireler", unit.block)
        )
        block.bells.append(Bell(unit, balance, status))
        board.units += 1
        if status:
            block.debtors += 1
            block.debt += balance
            board.debtors += 1
            board.late += status == "late"
    for block in blocks.values():
        block.bells.reverse()
    board.blocks = list(blocks.values())
    return board
