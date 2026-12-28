"""Yakıt dönemi: taslak → dağıtım önizlemesi → onay → iptal.

Muhasebe tek yoldan geçer: onay, dağıtım sonucunu LIST yöntemli bir `ChargeBatch` olarak
`billing.approve`a verir; iptal `billing.cancel`dır. Burada deftere doğrudan kayıt atılmaz.
Fatura gideri de yalnızca `expenses.create_bill` ile, en çok bir kez yazılır.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from django.db import transaction
from django.db.models import Q, Sum

from apps.audit.services import record
from apps.billing import services as billing
from apps.billing.models import BatchLine, Charge, ChargeBatch, ChargeType
from apps.expenses import services as expenses
from apps.expenses.models import Bill, Expense
from apps.ledger.models import Account
from apps.property.models import Unit
from apps.tenancy.models import Site
from domain.distribution import DistributionError, distribute_total
from domain.heating import (
    HeatShare,
    Reading,
    ReadingIssue,
    check_readings,
    distribute_metered,
    estimate_consumption,
)
from domain.money import format_try

from .models import HeatingPeriod, HeatingRow, HeatingSettings

HISTORY_PERIODS = 3
Method, Resolution = HeatingPeriod.Method, HeatingRow.Resolution
LIVE = Q(batch__isnull=True) | Q(batch__status=ChargeBatch.Status.APPROVED)


class HeatingError(ValueError):
    pass


# --- ayarlar ----------------------------------------------------------------------------------


def settings_for(site) -> HeatingSettings:
    return HeatingSettings.objects.filter(site=site).first() or HeatingSettings(site=site)


def fuel_charge_type(site, conf: HeatingSettings | None = None) -> ChargeType:
    conf = conf or settings_for(site)
    if conf.charge_type_id:
        return conf.charge_type
    found = (
        ChargeType.objects.filter(site=site, name__iexact="Yakıt").first()
        or ChargeType.objects.filter(site=site, income_account__code="601").first()
    )
    if found is None:
        raise HeatingError("Yakıt borç türü bulunamadı; Yakıt ayarlarından seçin.")
    return found


def fuel_account(site, conf: HeatingSettings | None = None) -> Account:
    conf = conf or settings_for(site)
    if conf.expense_account_id:
        return conf.expense_account
    accounts = Account.objects.filter(site=site, kind=Account.Kind.EXPENSE)
    found = accounts.filter(name__iexact="Doğalgaz ve yakıt").first() or accounts.filter(code="770.03").first()
    if found is None:
        raise HeatingError("Yakıt gider kalemi bulunamadı; Yakıt ayarlarından seçin.")
    return found


# --- dönem ------------------------------------------------------------------------------------


def scope_units(period: HeatingPeriod) -> list[Unit]:
    units = Unit.objects.filter(site_id=period.site_id, is_archived=False).select_related("block")
    return list(units.filter(block_id=period.block_id) if period.block_id else units)


def undistributed(bill: Bill, *, exclude: HeatingPeriod | None = None) -> int:
    """Faturanın henüz hiçbir yakıt dönemine bağlanmamış tutarı."""
    linked = HeatingPeriod.objects.filter(LIVE, bill=bill).exclude(pk=exclude.pk if exclude else None)
    return bill.amount - (linked.aggregate(s=Sum("amount"))["s"] or 0)


def linkable_bills(site, *, current: HeatingPeriod | None = None) -> list[Bill]:
    """Yakıt kaleminde, iptal edilmemiş ve tamamı dağıtılmamış faturalar."""
    bills = (
        Bill.objects.filter(site=site, status=Bill.Status.VALID, category=fuel_account(site))
        .annotate(linked=Sum("heating_periods__amount", filter=_live_link(current)))
        .order_by("-date", "-id")
    )
    out = []
    for bill in bills:
        bill.available = bill.amount - (bill.linked or 0)
        if bill.available > 0:
            out.append(bill)
    return out


def _live_link(current: HeatingPeriod | None) -> Q:
    live = Q(heating_periods__batch__isnull=True) | Q(heating_periods__batch__status=ChargeBatch.Status.APPROVED)
    return live & ~Q(heating_periods__pk=current.pk) if current and current.pk else live


def _check_scope_free(period: HeatingPeriod) -> None:
    others = HeatingPeriod.objects.filter(LIVE, site_id=period.site_id, period=period.period).exclude(pk=period.pk)
    if period.block_id:
        others = others.filter(Q(block_id=period.block_id) | Q(block__isnull=True))
    other = others.select_related("block", "batch").first()
    if other:
        state = "taslağı" if other.is_draft else "borçlandırması"
        raise HeatingError(f"Bu ay için zaten bir yakıt {state} var: {other}.")


def _check_not_recorded_twice(site, account: Account, amount: int, day: date) -> None:
    near = {"date__gte": day - timedelta(days=45), "date__lte": day + timedelta(days=45)}
    if Bill.objects.filter(site=site, category=account, amount=amount, status="valid", **near).exists():
        raise HeatingError("Aynı tutarda bir yakıt faturası zaten kayıtlı. “Kayıtlı faturayı bağla” ile onu seçin.")
    if Expense.objects.filter(site=site, category=account, amount=amount, status="valid", **near).exists():
        raise HeatingError(
            "Aynı tutarda bir yakıt gideri zaten kayıtlı. Gider ikinci kez yazılmasın diye “Fatura kaydetme”yi seçin."
        )


def save_period(period: HeatingPeriod, *, user, new_bill: Mapping | None = None) -> HeatingPeriod:
    """Taslağı oluşturur ya da günceller. `new_bill` verilirse fatura da (tek kez) gider olarak kaydedilir."""
    if not period.is_draft:
        raise HeatingError("Onaylanmış ya da iptal edilmiş dönem değiştirilemez.")
    created = period.pk is None
    with transaction.atomic():
        site = Site.objects.select_for_update().get(pk=period.site_id)
        if period.block_id and period.block.site_id != site.pk:
            raise HeatingError("Blok bu siteye ait değil.")
        _check_scope_free(period)
        if period.due_date < period.period:
            raise HeatingError("Son ödeme tarihi aydan önce olamaz.")
        if new_bill:
            account = fuel_account(site)
            _check_not_recorded_twice(site, account, period.amount, new_bill["day"])
            try:
                period.bill = expenses.create_bill(
                    site,
                    category=account,
                    amount=period.amount,
                    description=f"{period} faturası",
                    user=user,
                    **new_bill,
                )
            except expenses.ExpenseError as exc:
                raise HeatingError(str(exc)) from exc
        elif period.bill_id:
            bill = Bill.objects.select_for_update().get(pk=period.bill_id)
            if bill.site_id != site.pk or bill.status != Bill.Status.VALID:
                raise HeatingError("Seçilen fatura geçerli değil.")
            free = undistributed(bill, exclude=period if period.pk else None)
            if not period.amount:
                period.amount = free
            if period.amount > free:
                raise HeatingError(f"Bu faturanın dağıtılmamış tutarı {format_try(free)}; daha fazlası dağıtılamaz.")
        if not period.amount or period.amount <= 0:
            raise HeatingError("Fatura tutarını girin.")
        if created:
            period.created_by = user
        period.save()
        sync_rows(period)
        record(
            "heating.drafted" if created else "heating.updated",
            period,
            {"donem": str(period.period), "tutar": period.amount, "yontem": period.method},
            site_id=site.pk,
        )
    return period


def delete_draft(period: HeatingPeriod) -> None:
    if not period.is_draft:
        raise HeatingError("Yalnızca taslak silinebilir.")
    with transaction.atomic():
        record("heating.discarded", period, {"donem": str(period.period)}, site_id=period.site_id)
        period.delete()


# --- okumalar ---------------------------------------------------------------------------------


@dataclass
class Previous:
    last_value: Decimal | None = None
    consumption: Decimal | None = None  # bir önceki dönem
    history: list[Decimal] = field(default_factory=list)  # ölçülmüş son dönemler
    last_year: Decimal | None = None  # geçen yılın aynı ayı


def previous_readings(period: HeatingPeriod) -> dict[int, Previous]:
    """Daire → önceki dönemlerden gelen değerler. İptal edilmiş dönemler sayılmaz."""
    rows = (
        HeatingRow.objects.filter(
            Q(period__batch__isnull=True) | Q(period__batch__status=ChargeBatch.Status.APPROVED),
            period__site_id=period.site_id,
            period__method=Method.METER,
            period__period__lt=period.period,
        )
        .order_by("-period__period", "-period_id")
        .values_list("unit_id", "period__period", "last_value", "consumption", "is_estimated")
    )
    last_year = period.period.replace(year=period.period.year - 1)
    out: dict[int, Previous] = {}
    for unit_id, month, last_value, consumption, estimated in rows:
        item = out.get(unit_id)
        if item is None:
            item = out[unit_id] = Previous(consumption=consumption)
        if item.last_value is None:
            item.last_value = last_value
        if consumption is not None and not estimated:
            if len(item.history) < HISTORY_PERIODS:
                item.history.append(consumption)
            if month == last_year:
                item.last_year = consumption
    return out


def sync_rows(period: HeatingPeriod) -> None:
    """Kapsamdaki her daire için satır açar; pay ölçerde ilk değeri önceki dönemin son değerinden getirir."""
    units = scope_units(period)
    period.rows.exclude(unit__in=units).delete()
    existing = set(period.rows.values_list("unit_id", flat=True))
    missing = [u for u in units if u.pk not in existing]
    HeatingRow.objects.bulk_create(
        [HeatingRow(organization_id=period.organization_id, period=period, unit=u) for u in missing]
    )
    if period.method != Method.METER:
        return
    previous = previous_readings(period)
    updates = []
    for row in period.rows.filter(first_value__isnull=True):
        prev = previous.get(row.unit_id)
        if prev and prev.last_value is not None:
            row.first_value = prev.last_value
            updates.append(row)
    HeatingRow.objects.bulk_update(updates, ["first_value"])


ROW_FIELDS = ("amount", "first_value", "last_value", "resolution", "manual_consumption")


def save_rows(period: HeatingPeriod, values: Mapping[int, Mapping]) -> int:
    """Daire → alan değerleri. Yalnızca verilen alanlar değişir; güncellenen satır sayısını döndürür."""
    with transaction.atomic():
        period = HeatingPeriod.objects.select_for_update().get(pk=period.pk)
        if not period.is_draft:
            raise HeatingError("Onaylanmış ya da iptal edilmiş dönem değiştirilemez.")
        changed = []
        for row in period.rows.all():
            new = {k: v for k, v in values.get(row.unit_id, {}).items() if k in ROW_FIELDS}
            if any(getattr(row, k) != v for k, v in new.items()):
                for k, v in new.items():
                    setattr(row, k, v)
                changed.append(row)
        HeatingRow.objects.bulk_update(changed, ROW_FIELDS)
        if changed:
            record("heating.rows_saved", period, {"satir": len(changed)}, site_id=period.site_id)
    return len(changed)


# --- dağıtım ----------------------------------------------------------------------------------


@dataclass
class ShareRow:
    unit: Unit
    row: HeatingRow
    previous: Decimal | None = None
    issue: ReadingIssue | None = None
    consumption: Decimal | None = None
    basis: str = ""  # tahminin dayanağı: own | similar | manual
    fixed: int = 0
    variable: int = 0
    amount: int = 0
    responsible: list[dict] = field(default_factory=list)

    @property
    def unresolved(self) -> bool:
        return self.issue in (ReadingIssue.MISSING, ReadingIssue.BACKWARDS) and self.consumption is None

    @property
    def basis_label(self) -> str:
        return {
            "own": "Tahmini: dairenin geçmiş tüketimi",
            "similar": "Tahmini: benzer dairelerin bu ayki tüketimi",
            "manual": "Elle girilen tüketim",
        }.get(self.basis, "")


@dataclass
class Distribution:
    period: HeatingPeriod
    rows: list[ShareRow]
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(r.amount for r in self.rows)

    @property
    def difference(self) -> int:
        """Fatura − dağıtılan. Yalnızca elle girilen listede sıfırdan farklı olabilir."""
        return self.period.amount - self.total

    @property
    def charged(self) -> list[ShareRow]:
        return [r for r in self.rows if r.amount > 0]

    @property
    def total_consumption(self) -> Decimal:
        return sum((r.consumption for r in self.rows if r.consumption is not None), Decimal(0))

    @property
    def digest(self) -> str:
        """Kullanıcının gördüğü önizleme ile onaylanan dağıtımın aynı olduğunu denetlemek için."""
        text = "|".join(f"{r.unit.pk}:{r.amount}" for r in self.rows) + f"|{self.period.amount}|{self.period.due_date}"
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def _labels(rows: list[ShareRow]) -> str:
    names = [r.unit.label for r in rows]
    return ", ".join(names[:8]) + (f" ve {len(names) - 8} daire daha" if len(names) > 8 else "")


def distribute(period: HeatingPeriod, *, with_people: bool = True) -> Distribution:
    """Dönemin dağıtımını hesaplar; hiçbir şey yazmaz."""
    units = {u.pk: u for u in scope_units(period)}
    inputs = {r.unit_id: r for r in period.rows.all()}
    rows = [ShareRow(unit=u, row=inputs.get(pk) or HeatingRow(period=period, unit=u)) for pk, u in units.items()]
    result = Distribution(period, rows)
    if not rows:
        result.errors.append("Kapsamda daire yok.")
        return result
    if with_people:
        people = billing.responsible_on(list(units.values()), period.period)
        for r in rows:
            r.responsible = people.get(r.unit.pk, [])
    _check_already_charged(period, rows, result)
    if period.bill_id and period.bill.status != Bill.Status.VALID:
        result.errors.append("Bağlı fatura iptal edilmiş. Dönemi düzenleyip geçerli bir fatura seçin.")

    if period.method == Method.MANUAL:
        _manual(result)
    elif period.method == Method.METER:
        _metered(result)
    else:
        _simple(result)
    return result


def _check_already_charged(period: HeatingPeriod, rows: list[ShareRow], result: Distribution) -> None:
    if not period.is_draft:
        return
    charged = set(
        Charge.objects.filter(
            unit__in=[r.unit for r in rows],
            charge_type=fuel_charge_type(period.site),
            period=period.period,
            is_cancelled=False,
        ).values_list("unit_id", flat=True)
    )
    if charged:
        result.errors.append(
            f"Bu ay yakıtı zaten borçlandırılmış daireler: {_labels([r for r in rows if r.unit.pk in charged])}."
        )


def _manual(result: Distribution) -> None:
    for r in result.rows:
        r.amount = r.row.amount or 0
    empty = [r for r in result.rows if r.row.amount is None]
    if not result.charged:
        result.errors.append("Henüz tutar girilmedi.")
    elif empty:
        result.warnings.append(f"Tutarı boş, borç yazılmayacak daireler: {_labels(empty)}.")
    if result.charged and result.difference:
        word = "eksik" if result.difference > 0 else "fazla"
        result.warnings.append(f"Listenin toplamı faturadan {format_try(abs(result.difference))} {word}.")


def _simple(result: Distribution) -> None:
    period = result.period
    if period.method == Method.EQUAL:
        weights = {r.unit.pk: 1 for r in result.rows}
    else:
        weights = _areas(result)
        if weights is None:
            return
    shares = distribute_total(period.amount, weights)
    for r in result.rows:
        r.amount = shares[r.unit.pk].amount


def _areas(result: Distribution) -> dict[int, Fraction] | None:
    missing = [r for r in result.rows if not r.unit.gross_area]
    if missing:
        result.errors.append(f"m² bilgisi girilmemiş daireler: {_labels(missing)}.")
        return None
    return {r.unit.pk: Fraction(r.unit.gross_area) for r in result.rows}


def _metered(result: Distribution) -> None:
    period = result.period
    previous = previous_readings(period)
    readings = {}
    for r in result.rows:
        prev = previous.get(r.unit.pk) or Previous()
        r.previous = prev.consumption
        readings[r.unit.pk] = Reading(r.row.first_value, r.row.last_value, prev.consumption)
    issues = check_readings(readings)
    measured = []
    for r in result.rows:
        r.issue = issues.get(r.unit.pk)
        r.consumption = readings[r.unit.pk].consumption
        if r.consumption is not None:
            measured.append((r.unit.gross_area, r.consumption))
    for r in result.rows:
        if r.consumption is not None:
            continue
        if r.row.resolution == Resolution.MANUAL and r.row.manual_consumption is not None:
            r.consumption, r.basis = r.row.manual_consumption, "manual"
        elif r.row.resolution == Resolution.AVERAGE:
            prev = previous.get(r.unit.pk) or Previous()
            own = [prev.last_year] if prev.last_year is not None else prev.history
            estimate = estimate_consumption(own, r.unit.gross_area, measured)
            if estimate:
                r.consumption, r.basis = estimate

    waiting = [r for r in result.rows if r.unresolved and r.row.resolution == Resolution.WAIT]
    undecided = [r for r in result.rows if r.unresolved and r.row.resolution != Resolution.WAIT]
    if undecided:
        result.errors.append(f"Okuması eksik ya da hatalı, ne yapılacağı seçilmemiş daireler: {_labels(undecided)}.")
    if waiting:
        result.errors.append(f"Okuması beklenen daireler var; dönem bekletiliyor: {_labels(waiting)}.")
    unusual = [r for r in result.rows if r.issue is ReadingIssue.UNUSUAL]
    if unusual:
        result.warnings.append(f"Tüketimi geçen aya göre binadan çok farklı değişen daireler: {_labels(unusual)}.")
    estimated = [r for r in result.rows if r.basis]
    if estimated:
        result.warnings.append(
            f"Tüketimi ölçülmeyen, tahmin ya da elle girişle hesaplanan daireler: {_labels(estimated)}."
        )
    areas = _areas(result)
    if areas is None or undecided or waiting:
        return
    try:
        shares: dict[int, HeatShare] = distribute_metered(
            period.amount, areas, {r.unit.pk: Fraction(r.consumption) for r in result.rows}, period.fixed_percent
        )
    except DistributionError as exc:
        result.errors.append(str(exc))
        return
    for r in result.rows:
        share = shares[r.unit.pk]
        r.fixed, r.variable, r.amount = share.fixed, share.variable, share.amount


def waiting_count(period: HeatingPeriod) -> int:
    """Onayı engelleyen okuma sayısı (site özeti için)."""
    if period.method != Method.METER:
        return 0
    return sum(1 for r in distribute(period, with_people=False).rows if r.unresolved)


# --- onay ve iptal ----------------------------------------------------------------------------


def approve(period: HeatingPeriod, user, *, digest: str, accept_difference: bool = False) -> HeatingPeriod:
    with transaction.atomic():
        Site.objects.select_for_update().get(pk=period.site_id)
        period = HeatingPeriod.objects.select_for_update(of=("self",)).select_related("site", "bill").get(pk=period.pk)
        if not period.is_draft:
            raise HeatingError("Yalnızca taslak dönem onaylanabilir.")
        _check_scope_free(period)
        result = distribute(period, with_people=False)
        if result.errors:
            raise HeatingError(" ".join(result.errors))
        if result.digest != digest:
            raise HeatingError("Önizlemeden sonra rakamlar değişti. Yeni önizlemeyi kontrol edip tekrar onaylayın.")
        if result.difference and not accept_difference:
            raise HeatingError("Listenin toplamı faturadan farklı. Onaylamak için farkı kabul ettiğinizi işaretleyin.")
        batch = ChargeBatch.objects.create(
            site=period.site,
            charge_type=fuel_charge_type(period.site),
            period=period.period,
            due_date=period.due_date,
            method=ChargeBatch.Method.LIST,
            block=period.block,
            description=str(period),
            created_by=user,
        )
        BatchLine.objects.bulk_create(
            [
                BatchLine(organization_id=batch.organization_id, batch=batch, unit=r.unit, amount=r.amount)
                for r in result.charged
            ]
        )
        try:
            batch = billing.approve(batch, user)
        except billing.BillingError as exc:
            raise HeatingError(str(exc)) from exc
        if batch.total != result.total:  # özel aidat anlaşması yakıt türüne uygulanmışsa
            raise HeatingError(
                "Borçlandırılan toplam dağıtımdan farklı çıktı; yakıt borç türünün ayarını kontrol edin."
            )
        period.batch = batch
        period.save(update_fields=["batch", "updated_at"])
        rows = []
        for r in result.rows:
            r.row.amount, r.row.consumption = r.amount, r.consumption
            r.row.is_estimated = bool(r.basis)
            if period.method == Method.METER:
                r.row.fixed_amount, r.row.variable_amount = r.fixed, r.variable
            if r.row.pk is None:
                r.row.organization_id = period.organization_id
                r.row.save()
            else:
                rows.append(r.row)
        HeatingRow.objects.bulk_update(
            rows, ["amount", "consumption", "is_estimated", "fixed_amount", "variable_amount"]
        )
        record(
            "heating.approved",
            period,
            {"donem": str(period.period), "toplam": batch.total, "daire": batch.unit_count, "fark": result.difference},
            site_id=period.site_id,
        )
    return period


def cancel(period: HeatingPeriod, user, reason: str, day: date | None = None) -> HeatingPeriod:
    if period.is_draft:
        raise HeatingError("Taslak iptal edilmez, silinir.")
    with transaction.atomic():
        try:
            period.batch = billing.cancel(period.batch, user, reason, day)
        except billing.BillingError as exc:
            raise HeatingError(str(exc)) from exc
        record("heating.cancelled", period, {"donem": str(period.period), "neden": reason}, site_id=period.site_id)
    return period


def copy_cancelled(period: HeatingPeriod, user) -> HeatingPeriod:
    """İptal edilen dönemin girdileriyle yeni taslak açar (yanlış okumayı düzeltip yeniden onaylamak için)."""
    if period.is_draft or period.status != ChargeBatch.Status.CANCELLED:
        raise HeatingError("Yalnızca iptal edilmiş dönem yeniden açılabilir.")
    with transaction.atomic():
        draft = HeatingPeriod(
            site=period.site,
            block=period.block,
            period=period.period,
            bill=period.bill if period.bill_id and period.bill.status == Bill.Status.VALID else None,
            amount=period.amount,
            consumption_m3=period.consumption_m3,
            due_date=period.due_date,
            method=period.method,
            fixed_percent=period.fixed_percent,
            note=period.note,
        )
        draft = save_period(draft, user=user)
        fields = ROW_FIELDS if period.method == Method.MANUAL else ROW_FIELDS[1:]
        save_rows(draft, {r.unit_id: {f: getattr(r, f) for f in fields} for r in period.rows.all()})
    return draft


# --- daire geçmişi ----------------------------------------------------------------------------


def unit_history(unit: Unit, *, start: date | None = None, limit: int = 24) -> list[dict]:
    """Dairenin yakıt borçları ve (varsa) tüketimi, yeniden eskiye. Yalnızca verilen daireyi okur."""
    charges = Charge.objects.filter(unit=unit, charge_type=fuel_charge_type(unit.site), is_cancelled=False)
    if start is not None:
        charges = charges.filter(period__gte=start)
    charges = list(
        charges.annotate(paid=Sum("allocations__amount", filter=Q(allocations__is_active=True))).order_by(
            "-period", "-id"
        )[:limit]
    )
    rows = {
        r.period.batch_id: r
        for r in HeatingRow.objects.filter(unit=unit, period__batch__in=[c.batch_id for c in charges]).select_related(
            "period"
        )
    }
    return [
        {
            "charge": c,
            "paid": c.paid or 0,
            "remaining": c.amount - (c.paid or 0),
            "row": rows.get(c.batch_id),
            "consumption": rows[c.batch_id].consumption if c.batch_id in rows else None,
        }
        for c in charges
    ]
