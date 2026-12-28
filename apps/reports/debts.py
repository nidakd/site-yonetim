"""Bir ayın sonundaki borçlar: daire bazında (yönetim için) ve blok bazında (sakin grubu için).

Dairenin toplamı her zaman defter bakiyesidir (sakin alacağı − avans). Tür ve dönem kırılımı borç kayıtlarından
gelir; ay sonundan sonra girilen borç, ödeme ve iptaller geçmiş ayın raporunu değiştirmez.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, fields
from datetime import date, timedelta

from django.db.models import F, Q
from django.utils import timezone

from apps.billing.models import Charge
from apps.heating.services import HeatingError, fuel_charge_type, settings_for
from apps.ledger.models import Account, JournalEntry, JournalLine
from apps.people.models import Occupancy, active_on
from apps.property.models import Unit
from domain.allocation import OpenItem
from domain.calendar import add_months
from domain.debts import split_net
from domain.heating import season_start

from . import analysis, charts
from .figures import Rate, total

MIN_BLOCK_UNITS = 3  # daha küçük blokta blok toplamı, tek bir dairenin borcunu ele verir


@dataclass(frozen=True)
class Debt:
    """Net borcun kırılımı (kuruş)."""

    fuel_old: int = 0
    fuel_new: int = 0
    dues_old: int = 0
    dues_new: int = 0
    other: int = 0  # devreden borç, özel toplama...

    @property
    def fuel(self) -> int:
        return self.fuel_old + self.fuel_new

    @property
    def dues(self) -> int:
        return self.dues_old + self.dues_new

    @property
    def total(self) -> int:
        return self.fuel + self.dues + self.other

    def __add__(self, other: Debt) -> Debt:
        return Debt(*(getattr(self, f.name) + getattr(other, f.name) for f in fields(Debt)))


@dataclass
class UnitDebt:
    unit: Unit
    debt: Debt
    people: list[str] = field(default_factory=list)

    @property
    def names(self) -> str:
        return ", ".join(self.people)


@dataclass
class DebtReport:
    month: date
    as_of: date  # rakamların geçerli olduğu gün: ay sonu, devam eden ayda bugün
    season: date  # raporun ayını içeren yakıt sezonunun ilk günü
    rows: list[UnitDebt]

    @property
    def name(self) -> str:
        return charts.month_name(self.month)

    @property
    def total(self) -> Debt:
        return sum((r.debt for r in self.rows), Debt())

    @property
    def labels(self) -> dict[str, str]:
        last = add_months(self.season, 11)
        season = f"{self.season.year}" if last.year == self.season.year else f"{self.season.year}–{last.year}"
        return {
            "fuel_old": "Eski yakıt",
            "fuel_new": f"Yakıt {season}",
            "dues_old": f"Aidat {self.month.year - 1} ve öncesi",
            "dues_new": f"Aidat {self.month.year}",
            "other": "Devreden ve diğer",
        }


@dataclass(frozen=True)
class BlockDebt:
    name: str
    debt: Debt


@dataclass
class BuildingReport:
    month: date
    as_of: date
    blocks: list[BlockDebt]  # boşsa yalnızca site toplamı gösterilir
    total: Debt
    rate: Rate

    @property
    def name(self) -> str:
        return charts.month_name(self.month)


def _nets(site, end: date) -> dict[int, int]:
    """Daire → `end` gününden önceki kayıtlarla net bakiye."""
    lines = JournalLine.objects.filter(
        account__role__in=[Account.Role.RECEIVABLES, Account.Role.ADVANCES],
        account__site=site,
        unit__isnull=False,
        entry__date__lt=end,
    )
    return {
        r["unit_id"]: r["net"] for r in lines.values("unit_id").annotate(net=total(F("debit") - F("credit"))).order_by()
    }


def _open_charges(site, end: date) -> dict[int, list[Charge]]:
    """Daire → `end` gününden önce yazılmış, o gün iptal edilmemiş ve kalanı olan borçlar."""
    cancelled = JournalEntry.objects.filter(site=site, reverses__isnull=False, date__lt=end).values("reverses_id")
    charges = (
        Charge.objects.filter(site=site, batch__entry__date__lt=end)
        .exclude(batch__entry__in=cancelled)
        .annotate(
            paid=total("allocations__amount", filter=Q(allocations__is_active=True, allocations__payment__date__lt=end))
        )
        .filter(amount__gt=F("paid"))
        .select_related("charge_type__income_account")
    )
    out = defaultdict(list)
    for charge in charges:
        out[charge.unit_id].append(charge)
    return out


def _liable_names(unit_ids, day: date) -> dict[int, list[str]]:
    """Daire → o gün borç sorumlusu olan kişiler; sorumlu işaretlenmemişse dairede kayıtlı herkes."""
    liable, everyone = defaultdict(list), defaultdict(list)
    rows = Occupancy.objects.filter(active_on(day), unit__in=unit_ids).select_related("person")
    for o in rows.order_by("relation", "start_date", "id"):
        for names in (everyone, liable) if o.is_liable else (everyone,):
            if o.person.full_name not in names[o.unit_id]:
                names[o.unit_id].append(o.person.full_name)
    return {**everyone, **liable}


def debt_report(site, month: date, *, today: date | None = None) -> DebtReport:
    """Borcu olan daireler, büyükten küçüğe."""
    end = add_months(month, 1)
    as_of = min(end - timedelta(days=1), max(today or timezone.localdate(), month))
    conf = settings_for(site)
    season = season_start(month, conf.season_month)
    try:
        fuel_id = fuel_charge_type(site, conf).pk
    except HeatingError:
        fuel_id = None

    def bucket(charge: Charge) -> str:
        if charge.charge_type_id == fuel_id:
            return "fuel_new" if charge.period >= season else "fuel_old"
        if charge.charge_type.apply_agreements or charge.charge_type.income_account.code == "600":
            return "dues_new" if charge.period.year >= month.year else "dues_old"
        return "other"

    nets = {pk: net for pk, net in _nets(site, end).items() if net > 0}
    charges = _open_charges(site, end)
    units = Unit.objects.select_related("block").in_bulk(nets)
    names = _liable_names(nets, as_of)
    rows = []
    for pk, net in nets.items():
        items = [
            OpenItem(c.pk, c.due_date, c.charge_type.priority, c.amount - c.paid, c.pk) for c in charges.get(pk, [])
        ]
        left, unmatched = split_net(net, items)
        amounts = defaultdict(int, other=unmatched)
        for charge in charges.get(pk, []):
            amounts[bucket(charge)] += left.get(charge.pk, 0)
        rows.append(UnitDebt(units[pk], Debt(**amounts), names.get(pk, [])))
    rows.sort(key=lambda r: (-r.debt.total, r.unit.block.order if r.unit.block else 0, r.unit.sort_key, r.unit.pk))
    return DebtReport(month, as_of, season, rows)


def building_report(site, month: date, *, today: date | None = None) -> BuildingReport:
    """Sakin grubuna atılabilen özet: kişi adı, daire no ya da tek daireye bağlanabilecek tutar içermez."""
    report = debt_report(site, month, today=today)
    sizes: dict[int | None, int] = defaultdict(int)
    blocks = {}
    for unit in Unit.objects.filter(site=site, is_archived=False).select_related("block"):
        sizes[unit.block_id] += 1
        blocks[unit.block_id] = unit.block
    debts = defaultdict(Debt)
    for row in report.rows:
        debts[row.unit.block_id] += row.debt
        blocks.setdefault(row.unit.block_id, row.unit.block)

    # Bloğu yazılmamış daireler ve küçük bloklar tek satırda birleşir. Birleşen satır da küçükse bloklar hiç
    # gösterilmez: aksi halde o tutar, site toplamından diğer bloklar çıkarılarak bulunabilirdi.
    big = {pk for pk in blocks if pk is not None and sizes[pk] >= MIN_BLOCK_UNITS}
    rest = blocks.keys() - big
    rows = [
        BlockDebt(blocks[pk].name, debts[pk]) for pk in sorted(big, key=lambda pk: (blocks[pk].order, blocks[pk].name))
    ]
    if rest:
        rows.append(BlockDebt("Diğer", sum((debts[pk] for pk in rest), Debt())))
        if sum(sizes[pk] for pk in rest) < MIN_BLOCK_UNITS:
            rows = []
    flow = analysis.monthly_flow(site, last=month, months=1)[0]
    return BuildingReport(
        month, report.as_of, rows if len(rows) > 1 else [], report.total, Rate(flow.due, flow.due_paid)
    )
