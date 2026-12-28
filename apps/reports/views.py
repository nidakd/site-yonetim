from datetime import date, timedelta

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.core.listing import Listing, choice, number, search_text
from apps.ledger.models import Account, JournalEntry
from apps.ledger.services import LedgerError
from apps.property.models import Unit
from apps.property.search import block_filter, matching_units
from apps.tenancy.permissions import has_perm, site_view
from domain.calendar import add_months

from . import analysis, charts, documents, services
from .closing import ClosingError, building_for, close_month, find_close, monthly_for
from .debts import debt_report
from .models import MonthClose
from .month_end import month_gaps
from .monthly import monthly_workbook
from .reminders import reminder_text
from .yearly import YearReport, yearly_report, yearly_workbook

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LATE_OPTIONS = [("", "Tümü"), ("30", "30 günden fazla"), ("60", "60 günden fazla"), ("90", "90 günden fazla")]


@site_view("finance.view")
def index(request, site):
    return render(request, "reports/index.html", {"site": site})


@site_view("finance.view")
def debtors(request, site):
    rows = services.debtors(site)
    q, block_id = search_text(request), number(request, "blok")
    late = choice(request, "gecikme", {"30", "60", "90"})
    if q:
        found = matching_units(site, q)
        rows = [r for r in rows if r["unit"].pk in found]
    if block_id:
        rows = [r for r in rows if r["unit"].block_id == block_id]
    if late:
        rows = [r for r in rows if r["days_late"] > int(late)]
    listing = Listing(
        request,
        rows,
        sorts={
            "daire": _unit_order,
            "gecikme": lambda r: (r["days_late"], r["balance"]),
            "bakiye": lambda r: r["balance"],
        },
        default="-gecikme",
    )
    filters = [
        block_filter(site, block_id),
        {"name": "gecikme", "label": "Gecikme", "value": late, "options": LATE_OPTIONS},
    ]
    return render(
        request,
        "reports/debtors.html",
        {
            "site": site,
            "listing": listing,
            "total": sum(r["balance"] for r in rows),
            "q": q,
            "filters": [f for f in filters if f],
            "filtered": bool(q or block_id or late),
        },
    )


def _unit_order(row):
    unit = row["unit"] if isinstance(row, dict) else row.unit
    return (unit.block.order if unit.block else 0, unit.block.name if unit.block else "", unit.sort_key)


@site_view("finance.view")
def aging(request, site):
    result = analysis.aging(site, today=timezone.localdate())
    listing = Listing(
        request,
        result.rows,
        sorts={"daire": _unit_order, "gecikme": lambda r: (r.oldest_days, r.total), "toplam": lambda r: r.total},
        default="-gecikme",
    )
    return render(
        request,
        "reports/aging.html",
        {
            "site": site,
            "aging": result,
            "listing": listing,
            "labels": [label for label, _, _ in analysis.AGING],
            "chart": charts.aging_chart(result),
        },
    )


def _month(request, default: date) -> date:
    """`?ay=2026-11` (ya da formdan `ay`); bozuk ya da akla yatmayan değerde varsayılan."""
    raw = request.POST.get("ay") or request.GET.get("ay", "")
    try:
        month = date.fromisoformat(f"{raw}-01")
    except ValueError:
        return default
    return month if 2000 <= month.year <= 2100 else default


def _year_context(request, site) -> dict:
    last = _month(request, timezone.localdate().replace(day=1))
    return {
        "site": site,
        "last": last,
        "first": add_months(last, -11),
        "flow": analysis.monthly_flow(site, last=last),
    }


@site_view("finance.view")
def collection(request, site):
    context = _year_context(request, site)
    flow = context["flow"]
    due, paid = sum(f.due for f in flow), sum(f.due_paid for f in flow)
    context |= {
        "chart": charts.billed_collected(flow),
        "totals": {
            "due": due,
            "paid": paid,
            "received": sum(f.received for f in flow),
            "rate": 100 * paid // due if due else None,
        },
    }
    return render(request, "reports/collection.html", context)


@site_view("finance.view")
def income(request, site):
    context = _year_context(request, site)
    start, end = context["first"], add_months(context["last"], 1)
    earned = analysis.account_totals(site, Account.Kind.INCOME, start, end)
    spent = analysis.account_totals(site, Account.Kind.EXPENSE, start, end)
    context |= {
        "chart": charts.income_expense(context["flow"]),
        "income": earned,
        "expense": spent,
        "income_total": sum(r["amount"] for r in earned),
        "expense_total": sum(r["amount"] for r in spent),
    }
    context["net"] = context["income_total"] - context["expense_total"]
    return render(request, "reports/income.html", context)


@site_view("finance.view")
def month_end(request, site):
    return render(request, "reports/month_end.html", _month_end_context(request, site))


def _month_end_context(request, site) -> dict:
    month = _month(request, _last_month())
    last_day = add_months(month, 1) - timedelta(days=1)
    close = find_close(site, month)
    return {
        "site": site,
        "month": month,
        "name": charts.month_name(month),
        "last_day": last_day,
        "unfinished": last_day >= timezone.localdate(),
        "close": close,
        "gaps": [] if close else month_gaps(site, month, can_bill=has_perm(request, "billing.manage", site.pk)),
        "can_close": has_perm(request, "ledger.lock", site.pk),
        "closed_months": MonthClose.objects.filter(site=site).values_list("month", flat=True),
    }


@site_view("ledger.lock")
def month_close(request, site):
    """Onay ekranı; kapatma yalnızca POST ile yapılır."""
    context = _month_end_context(request, site)
    month = context["month"]
    back = f"{reverse('reports:month_end', args=[site.pk])}?ay={month:%Y-%m}"
    if request.method == "POST":
        try:
            close_month(site, month, request.user)
        except (ClosingError, LedgerError) as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"{context['name']} kapatıldı, raporları saklandı.")
        return redirect(back)
    if context["close"] or context["unfinished"]:
        return redirect(back)
    return render(request, "reports/month_close.html", context)


@site_view("finance.view")
def monthly(request, site):
    today = timezone.localdate()
    month = _month(request, add_months(today, -1))
    report, close = monthly_for(site, month)
    return render(
        request,
        "reports/monthly.html",
        {
            "site": site,
            "r": report,
            "close": close,
            "prepared": timezone.localdate(close.created_at) if close else today,
            "unfinished": report["last_day"] >= today,
        },
    )


@site_view("finance.view")
def monthly_excel(request, site):
    month = _month(request, add_months(timezone.localdate(), -1))
    return _download(monthly_workbook(site, monthly_for(site, month)[0]), XLSX, f"yonetim-raporu-{month:%Y-%m}.xlsx")


def _year_report(request, site) -> YearReport:
    """`?yil=2026`; bozuk ya da gelecek yılda geçen ayın yılı."""
    raw = request.GET.get("yil", "")
    year = int(raw) if raw.isascii() and raw.isdigit() and len(raw) == 4 else 0
    if not 2000 <= year <= timezone.localdate().year:
        year = _last_month().year
    return yearly_report(site, year)


@site_view("finance.view")
def yearly(request, site):
    report, today = _year_report(request, site), timezone.localdate()
    first = JournalEntry.objects.filter(site=site).order_by("date").values_list("date", flat=True).first()
    oldest = min(first.year if first else today.year, report.year)
    return render(
        request,
        "reports/yearly.html",
        {
            "site": site,
            "r": report,
            "years": range(today.year, max(oldest, 2000) - 1, -1),
            "chart": charts.income_expense(report.flow),
        },
    )


@site_view("finance.view")
def yearly_pdf(request, site):
    report = _year_report(request, site)
    return _download(documents.yearly_pdf(site, report), "application/pdf", f"yil-sonu-raporu-{report.year}.pdf")


@site_view("finance.view")
def yearly_excel(request, site):
    report = _year_report(request, site)
    return _download(yearly_workbook(site, report), XLSX, f"yil-sonu-raporu-{report.year}.xlsx")


def _download(content: bytes, content_type: str, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _last_month() -> date:
    return add_months(timezone.localdate(), -1)


@site_view("finance.view")
def building(request, site):
    report, close = building_for(site, _month(request, _last_month()))
    return render(request, "reports/building.html", {"site": site, "r": report, "close": close})


@site_view("finance.view")
def building_pdf(request, site):
    report, _ = building_for(site, _month(request, _last_month()))
    return _download(documents.building_pdf(site, report), "application/pdf", f"bina-raporu-{report.month:%Y-%m}.pdf")


@site_view("finance.view")
def building_png(request, site):
    report, _ = building_for(site, _month(request, _last_month()))
    return _download(documents.building_png(site, report), "image/png", f"bina-raporu-{report.month:%Y-%m}.png")


@site_view("finance.view")
def debts(request, site):
    report = debt_report(site, _month(request, _last_month()))
    columns = documents.debt_columns(report)
    rows = [
        {"unit": r.unit, "names": r.names, "amounts": [getattr(r.debt, k) for k, _ in columns], "total": r.debt.total}
        for r in report.rows
    ]
    return render(
        request,
        "reports/debts.html",
        {
            "site": site,
            "r": report,
            "labels": [label for _, label in columns],
            "rows": rows,
            "totals": [getattr(report.total, k) for k, _ in columns],
        },
    )


@site_view("finance.view")
def debts_pdf(request, site):
    report = debt_report(site, _month(request, _last_month()))
    return _download(documents.debt_pdf(site, report), "application/pdf", f"kisi-bazli-borc-{report.month:%Y-%m}.pdf")


@site_view("finance.view")
def debts_excel(request, site):
    report = debt_report(site, _month(request, _last_month()))
    return _download(documents.debt_workbook(site, report), XLSX, f"kisi-bazli-borc-{report.month:%Y-%m}.xlsx")


@site_view("finance.view")
def reminders(request, site):
    """Seçilen dairelerin hazır metinleri. Seçim formla gelir; adres elle açılırsa listeye döner."""
    month = _month(request, _last_month())
    chosen = set(request.POST.getlist("daire"))
    report = debt_report(site, month)
    texts = [(row, reminder_text(site, report, row)) for row in report.rows if str(row.unit.pk) in chosen]
    if not texts:
        if request.method == "POST":
            messages.warning(request, "Önce listeden en az bir daire işaretleyin.")
        return redirect(f"{reverse('reports:debts', args=[site.pk])}?ay={month:%Y-%m}")
    items = [{"row": row, "text": text, "lines": text.count("\n") + 2} for row, text in texts]
    return render(request, "reports/reminders.html", {"site": site, "r": report, "reminders": items})


@site_view("finance.view")
def unit_statement(request, site, unit_id: int):
    unit = get_object_or_404(Unit.objects.select_related("block"), pk=unit_id, site=site)
    start = None
    raw = request.GET.get("baslangic")
    if raw:
        try:
            start = date.fromisoformat(raw)
        except ValueError:
            start = None
    rows = services.unit_statement(unit, start=start)
    from apps.people.views import current_people

    return render(
        request,
        "reports/statement.html",
        {
            "site": site,
            "unit": unit,
            "rows": rows,
            "balance": rows[-1].balance if rows else 0,
            "start": start,
            "people": current_people(unit),
            "today": timezone.localdate(),
            "open_charges": services.unit_open_charges(unit),
        },
    )
