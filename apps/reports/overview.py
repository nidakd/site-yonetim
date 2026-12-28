"""Site özeti: bugün yapılacaklar, rakamlar ve grafikler."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.urls import reverse

from apps.core.charts import sparkline
from apps.heating.models import HeatingPeriod
from apps.heating.services import waiting_count
from apps.ledger.models import Account, JournalEntry
from domain.calendar import add_months
from domain.money import format_try

from . import analysis, charts
from .figures import BILL_SOON_DAYS, OLD_DEBT_DAYS, Rate, SiteFigures, site_figures
from .models import MonthClose
from .month_end import month_gaps

MONTH_END_DAYS = 15  # geçen ayın raporu bu güne kadar hatırlatılır


@dataclass(frozen=True)
class Todo:
    urgent: bool
    title: str
    detail: str
    url: str
    action: str


def _names(bills) -> str:
    text = ", ".join(b.description for b in bills[:2])
    return f"{text} ve {len(bills) - 2} fatura daha" if len(bills) > 2 else text


def month_end_todo(site, *, today: date, can_bill: bool) -> Todo | None:
    """Geçen ayın raporu: ayın ilk günlerinde, ay kapatılana kadar görünür. O aya dek kaydı olmayan sitede çıkmaz."""
    this_month = today.replace(day=1)
    month = add_months(this_month, -1)
    if (
        today.day > MONTH_END_DAYS
        or MonthClose.objects.filter(site=site, month=month).exists()
        or not JournalEntry.objects.filter(site=site, date__lt=this_month).exists()
    ):
        return None
    name, gaps = charts.month_name(month), month_gaps(site, month, can_bill=can_bill)
    return Todo(
        False,
        f"{name} için {len(gaps)} eksik iş var" if gaps else f"{name} raporu hazır",
        "Tamamlayınca ayın raporlarını açın." if gaps else "Raporları açın, isterseniz ayı kapatın.",
        f"{reverse('reports:month_end', args=[site.pk])}?ay={month:%Y-%m}",
        "Ay sonunu aç",
    )


def todos(site, f: SiteFigures, *, today: date, can_bill: bool) -> list[Todo]:
    """Önem sırasıyla: gecikmiş fatura, kesilmemiş aidat, eksik yakıt okuması, ay sonu, yaklaşan fatura, eski borç."""
    out = []
    month = charts.month_name(today)
    bills_url = reverse("expenses:bill_list", args=[site.pk])
    if f.overdue_bills:
        out.append(
            Todo(
                True,
                f"{len(f.overdue_bills)} faturanın son ödeme günü geçti",
                f"{_names(f.overdue_bills)} · {format_try(f.overdue_bill_total)}",
                bills_url,
                "Faturaları aç",
            )
        )
    if f.uncharged:
        out.append(
            Todo(
                True,
                f"{month} aidatı daha borçlandırılmadı",
                "Tutarları önizleyip onaylayın.",
                reverse("billing:batch_create" if can_bill else "billing:batch_list", args=[site.pk]),
                "Borçlandır" if can_bill else "Borçlandırmaları aç",
            )
        )
    for period in HeatingPeriod.objects.filter(site=site, batch__isnull=True).select_related("bill", "block", "site"):
        missing = waiting_count(period)
        out.append(
            Todo(
                bool(missing),
                f"{period}: {missing} dairenin okuması eksik" if missing else f"{period} taslağı onay bekliyor",
                "Okumayı girin ya da ne yapılacağını seçin." if missing else "Onaylanana kadar kimse borçlandırılmaz.",
                reverse("heating:period_detail", args=[site.pk, period.pk]),
                "Yakıtı aç",
            )
        )
    if month_end := month_end_todo(site, today=today, can_bill=can_bill):
        out.append(month_end)
    if f.soon_bills:
        out.append(
            Todo(
                False,
                f"{len(f.soon_bills)} faturanın son ödemesi {BILL_SOON_DAYS} gün içinde",
                f"{_names(f.soon_bills)} · {format_try(f.soon_bill_total)}",
                bills_url,
                "Faturaları aç",
            )
        )
    if f.old_debt_units:
        out.append(
            Todo(
                False,
                f"{f.old_debt_units} dairenin borcu {OLD_DEBT_DAYS} günü geçti",
                f"Toplam {format_try(f.old_debt)}",
                reverse("reports:debtors", args=[site.pk]) + "?gecikme=60",
                "Borçluları aç",
            )
        )
    return out


def site_overview(site, *, today: date, can_bill: bool) -> dict:
    month = today.replace(day=1)
    figures = site_figures([site], today=today)[site.pk]
    context = {
        "f": figures,
        "month_name": charts.month_name(month),
        "todos": todos(site, figures, today=today, can_bill=can_bill),
        "recent": analysis.recent_entries(site),
    }
    if not context["recent"]:  # yeni site: boş grafik yerine kurulum adımları görünür
        return context
    flow = analysis.monthly_flow(site, last=month)
    blocks = analysis.block_rates(site, month)
    context["flow_chart"] = charts.billed_collected(flow)
    context["result_chart"] = charts.income_expense(flow)
    context["aging_chart"] = charts.aging_chart(analysis.aging(site, today=today))
    context["block_chart"] = charts.block_chart(blocks, charts.month_name(month)) if len(blocks) > 1 else None
    context["expense_chart"] = charts.expense_chart(
        analysis.account_totals(site, Account.Kind.EXPENSE, add_months(month, -11), add_months(month, 1)),
        "Son 12 ay",
    )
    return context


def organization_overview(sites: list, visible: set[int], *, today: date) -> dict:
    """Kuruluş ana sayfası. `visible`: kullanıcının mali bilgisini görebildiği siteler; diğerlerinin rakamı
    hesaplanmaz, toplama girmez."""
    allowed = [s for s in sites if s.pk in visible]
    figures = site_figures(allowed, today=today)
    cards = []
    for site in sites:
        f = figures.get(site.pk)
        cards.append(
            {
                "site": site,
                "f": f,
                "notes": attention(f) if f else [],
                "trend": sparkline(f.trend, f"{site.name}: son altı ayın tahsilat oranı") if f else "",
            }
        )
    values = figures.values()
    return {
        "cards": cards,
        "month_name": charts.month_name(today),
        "partial": len(allowed) < len(sites),
        "totals": {
            "count": len(allowed),
            "rate": sum((f.rate for f in values), Rate()),
            "receivable": sum(f.receivable for f in values),
            "debtors": sum(f.debtors for f in values),
            "cash": sum(f.cash for f in values),
            "attention": sum(bool(c["notes"]) for c in cards),
        }
        if allowed
        else None,
    }


def attention(f: SiteFigures) -> list[str]:
    """Sitenin dikkat isteyen işleri; kısa ve önem sırasıyla."""
    notes = []
    if f.overdue_bills:
        notes.append(f"{len(f.overdue_bills)} gecikmiş fatura")
    if f.uncharged:
        notes.append("Bu ay aidat kesilmedi")
    if f.fuel_drafts:
        notes.append("Yakıt taslağı bekliyor")
    if f.old_debt_units:
        notes.append(f"{f.old_debt_units} dairenin borcu {OLD_DEBT_DAYS} günü geçti")
    return notes
