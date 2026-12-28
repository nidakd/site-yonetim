"""Ayı kapatma: ayın raporlarını o günkü haliyle saklar, dönemi ay sonuna kadar kilitler. Geri alınamaz."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.ledger import services as ledger
from domain.calendar import add_months

from .analysis import MonthFlow
from .debts import BlockDebt, BuildingReport, Debt, building_report
from .figures import Rate
from .models import MonthClose
from .monthly import monthly_report


class ClosingError(ValueError):
    pass


def find_close(site, month: date) -> MonthClose | None:
    return MonthClose.objects.filter(site=site, month=month).select_related("closed_by").first()


def close_month(site, month: date, user) -> MonthClose:
    last_day = add_months(month, 1) - timedelta(days=1)
    if last_day >= timezone.localdate():
        raise ClosingError("Ay daha bitmedi; ancak bittikten sonra kapatılabilir.")
    with transaction.atomic():
        ledger.lock_site(site)
        if find_close(site, month):
            raise ClosingError("Bu ay zaten kapatılmış.")
        until = ledger.locked_until(site)
        if until is None or until < last_day:
            ledger.lock_period(site, last_day, user)
        data = {
            "monthly": _pack_monthly(monthly_report(site, month)),
            "building": _pack_building(building_report(site, month)),
        }
        close = MonthClose.objects.create(site=site, month=month, data=data, closed_by=user)
        record("month.closed", close, {"ay": f"{month:%Y-%m}"}, site_id=site.pk)
    return close


def monthly_for(site, month: date) -> tuple[dict, MonthClose | None]:
    """Ay kapatıldıysa saklanan rapor, değilse güncel hesap."""
    close = find_close(site, month)
    return (_unpack_monthly(close.data["monthly"]) if close else monthly_report(site, month)), close


def building_for(site, month: date) -> tuple[BuildingReport, MonthClose | None]:
    close = find_close(site, month)
    return (_unpack_building(close.data["building"]) if close else building_report(site, month)), close


def _pack_monthly(report: dict) -> dict:
    flow = report["flow"]
    return report | {
        "month": report["month"].isoformat(),
        "last_day": report["last_day"].isoformat(),
        "flow": asdict(flow) | {"month": flow.month.isoformat()},
        "blocks": [b | {"rate": asdict(b["rate"])} for b in report["blocks"]],
    }


def _unpack_monthly(data: dict) -> dict:
    return data | {
        "month": date.fromisoformat(data["month"]),
        "last_day": date.fromisoformat(data["last_day"]),
        "flow": MonthFlow(**data["flow"] | {"month": date.fromisoformat(data["flow"]["month"])}),
        "blocks": [b | {"rate": Rate(**b["rate"])} for b in data["blocks"]],
    }


def _pack_building(report: BuildingReport) -> dict:
    return asdict(report) | {"month": report.month.isoformat(), "as_of": report.as_of.isoformat()}


def _unpack_building(data: dict) -> BuildingReport:
    return BuildingReport(
        month=date.fromisoformat(data["month"]),
        as_of=date.fromisoformat(data["as_of"]),
        blocks=[BlockDebt(b["name"], Debt(**b["debt"])) for b in data["blocks"]],
        total=Debt(**data["total"]),
        rate=Rate(**data["rate"]),
    )
