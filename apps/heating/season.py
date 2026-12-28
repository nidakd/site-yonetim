"""Yakıt sezonu özeti. Gider defterden (yakıt gider hesabı), borçlandırma ve tahsilat borç kayıtlarından gelir."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction

from django.db.models import Q, Sum

from apps.billing.models import Charge
from apps.ledger.models import JournalEntry, JournalLine
from domain.calendar import add_months
from domain.heating import season_start
from domain.money import round_half_up

from .models import HeatingPeriod
from .services import LIVE, fuel_account, fuel_charge_type, settings_for


@dataclass
class MonthRow:
    month: date
    cost: int = 0
    charged: int = 0
    collected: int = 0

    @property
    def remaining(self) -> int:
        return self.charged - self.collected


@dataclass
class Season:
    start: date
    months: list[MonthRow]
    blocks: list[dict] = field(default_factory=list)
    debtors: list[dict] = field(default_factory=list)

    @property
    def end(self) -> date:
        return add_months(self.start, 12)

    @property
    def label(self) -> str:
        last = add_months(self.start, 11)
        return f"{self.start.year}" if last.year == self.start.year else f"{self.start.year}–{last.year}"

    @property
    def cost(self) -> int:
        return sum(m.cost for m in self.months)

    @property
    def charged(self) -> int:
        return sum(m.charged for m in self.months)

    @property
    def collected(self) -> int:
        return sum(m.collected for m in self.months)

    @property
    def remaining(self) -> int:
        return self.charged - self.collected

    @property
    def rate(self) -> int | None:
        return 100 * self.collected // self.charged if self.charged else None


def fuel_costs(site) -> dict[date, int]:
    """Ay → yakıt gideri. Döneme bağlı fatura, faturanın tarihine değil ait olduğu aya yazılır;
    iptal (ters kayıt) aslının ayından düşer."""
    lines = list(
        JournalLine.objects.filter(account=fuel_account(site), entry__site=site).values_list(
            "entry_id", "entry__date", "entry__reverses_id", "debit", "credit"
        )
    )
    # Bir fatura birden çok bloğa bölünebilir; hepsi aynı aydadır. Borçlandırması iptal edilen dönem de
    # faturanın ayını söyler, ama aynı faturaya bağlı geçerli dönem varsa onun ayı esastır.
    linked = HeatingPeriod.objects.filter(site=site, bill__isnull=False)
    period_of = dict(linked.values_list("bill__entry_id", "period"))
    period_of |= dict(linked.filter(LIVE).values_list("bill__entry_id", "period"))
    originals = {rev for _, _, rev, _, _ in lines if rev}
    dates = dict(JournalEntry.objects.filter(pk__in=originals).values_list("pk", "date"))
    out: dict[date, int] = {}
    for entry_id, day, reverses, debit, credit in lines:
        source = reverses or entry_id
        month = period_of.get(source) or dates.get(source, day).replace(day=1)
        out[month] = out.get(month, 0) + debit - credit
    return out


def seasons_with_data(site, *, today: date) -> list[date]:
    """Verisi olan sezonların başlangıçları (yeniden eskiye); içinde bulunulan sezon her zaman vardır."""
    first = settings_for(site).season_month
    months = {m for m, amount in fuel_costs(site).items() if amount}
    months |= set(
        Charge.objects.filter(site=site, charge_type=fuel_charge_type(site), is_cancelled=False)
        .values_list("period", flat=True)
        .distinct()
    )
    return sorted({season_start(m, first) for m in months} | {season_start(today, first)}, reverse=True)


def _charges(site, start: date):
    return Charge.objects.filter(
        site=site,
        charge_type=fuel_charge_type(site),
        is_cancelled=False,
        period__gte=start,
        period__lt=add_months(start, 12),
    )


ACTIVE = Q(allocations__is_active=True)


def season_summary(site, start: date, *, details: bool = True) -> Season:
    costs = fuel_costs(site)
    months = {m: MonthRow(m, cost=costs.get(m, 0)) for m in (add_months(start, n) for n in range(12))}
    charges = _charges(site, start)
    for row in charges.values("period").annotate(s=Sum("amount")).order_by():
        months[row["period"].replace(day=1)].charged += row["s"]
    for row in charges.values("period").annotate(s=Sum("allocations__amount", filter=ACTIVE)).order_by():
        months[row["period"].replace(day=1)].collected += row["s"] or 0
    season = Season(start, list(months.values()))
    if details:
        per_unit: dict[int, dict] = {}
        for c in charges.annotate(paid=Sum("allocations__amount", filter=ACTIVE)).select_related("unit__block"):
            item = per_unit.setdefault(c.unit_id, {"unit": c.unit, "charged": 0, "paid": 0, "oldest": None})
            item["charged"] += c.amount
            item["paid"] += c.paid or 0
            if c.amount > (c.paid or 0) and (item["oldest"] is None or c.due_date < item["oldest"]):
                item["oldest"] = c.due_date
        blocks: dict[int | None, dict] = {}
        for item in per_unit.values():
            item["remaining"] = item["charged"] - item["paid"]
            block = blocks.setdefault(
                item["unit"].block_id,
                {"block": item["unit"].block, "units": 0, "debtors": 0, "charged": 0, "paid": 0, "remaining": 0},
            )
            block["units"] += 1
            block["debtors"] += item["remaining"] > 0
            for key in ("charged", "paid", "remaining"):
                block[key] += item[key]
        for block in blocks.values():
            block["rate"] = 100 * block["paid"] // block["charged"] if block["charged"] else None
        season.blocks = sorted(
            blocks.values(), key=lambda b: (b["block"] is None, b["block"].order if b["block"] else 0)
        )
        season.debtors = sorted(
            (i for i in per_unit.values() if i["remaining"] > 0), key=lambda i: (-i["remaining"], i["oldest"])
        )
    return season


def compare(current: Season, previous: Season, *, until: date) -> dict | None:
    """İki sezonu yalnızca ikisinde de geçen aylarla karşılaştırır (yarım sezon tam sezonla kıyaslanmaz).

    `until`: karşılaştırmaya giren son ay; yalnızca bu sezonda gideri ya da borcu olan aylar sayılır."""
    pairs = [
        (c, p)
        for c, p in zip(current.months, previous.months, strict=True)
        if c.month <= until and (c.cost or c.charged)
    ]
    before = sum(p.cost for _, p in pairs)
    now = sum(c.cost for c, _ in pairs)
    if not pairs or not before:
        return None
    return {
        "now": now,
        "before": before,
        "percent": round_half_up(Fraction(100 * (now - before), before)),
        "months": len(pairs),
        "label": previous.label,
    }
