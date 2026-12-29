from datetime import date

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.audit.services import record
from apps.billing.services import setup_site
from apps.core.forms import CancelForm
from apps.core.utils import changes, snapshot
from apps.tenancy.permissions import has_perm, site_view
from domain.heating import season_start
from domain.money import InvalidAmount
from domain.paste import parse_unit_table

from . import charts, services
from . import season as seasons
from .forms import (
    AMOUNT_COLUMNS,
    READING_COLUMNS,
    InvalidQuantity,
    PeriodForm,
    SettingsForm,
    parse_cell,
    read_table,
)
from .models import HeatingPeriod, HeatingSettings

PASTE_LIMIT = 200_000


def _period(site, period_id: int) -> HeatingPeriod:
    return get_object_or_404(
        HeatingPeriod.objects.select_related("site", "block", "bill", "batch__approved_by", "batch__cancelled_by"),
        pk=period_id,
        site=site,
    )


@site_view("finance.view")
def season(request, site):
    setup_site(site)
    today = timezone.localdate()
    conf = services.settings_for(site)
    starts = seasons.seasons_with_data(site, today=today)
    start = season_start(today, conf.season_month)
    raw = request.GET.get("sezon", "")
    if raw.isdigit():
        start = next((s for s in starts if s.year == int(raw)), start)
    current = seasons.season_summary(site, start)
    previous = seasons.season_summary(site, seasons.add_months(start, -12), details=False)
    periods = list(
        HeatingPeriod.objects.filter(site=site, period__gte=start, period__lt=current.end)
        .select_related("block", "batch", "bill")
        .order_by("-period", "-id")
    )
    return render(
        request,
        "heating/season.html",
        {
            "site": site,
            "season": current,
            "seasons": [seasons.Season(s, []) for s in starts],
            "comparison": seasons.compare(current, previous, until=today.replace(day=1)),
            "monthly_chart": charts.monthly(current),
            "comparison_chart": charts.comparison(current, previous),
            "periods": periods,
            "drafts": sum(p.is_draft for p in periods),
            "can_manage": has_perm(request, "billing.manage", site.pk),
        },
    )


def _bound_period(request, site, instance=None, initial=None) -> PeriodForm:
    return PeriodForm(
        request.POST or None,
        site=site,
        instance=instance,
        initial=initial,
        can_expense=has_perm(request, "expenses.manage", site.pk),
    )


def _save_form(request, form) -> HeatingPeriod | None:
    if request.method != "POST" or not form.is_valid():
        return None
    try:
        return services.save_period(form.save(commit=False), user=request.user, new_bill=form.new_bill)
    except services.HeatingError as exc:
        form.add_error(None, str(exc))
        return None


@site_view("billing.manage")
def period_create(request, site):
    setup_site(site)
    conf = services.settings_for(site)
    today = timezone.localdate()
    last = HeatingPeriod.objects.filter(site=site).first()
    initial = {
        "period": seasons.add_months(today, -1),
        "due_date": today + timezone.timedelta(days=15),
        "bill_date": today,
        "fixed_percent": conf.fixed_percent,
        "method": last.method if last else HeatingPeriod.Method.MANUAL,
    }
    try:
        initial["period"] = date.fromisoformat(f"{request.GET.get('ay', '')}-01")
    except ValueError:
        pass
    if request.GET.get("fatura", "").isdigit():
        initial.update(bill=int(request.GET["fatura"]), bill_mode="existing")
    form = _bound_period(request, site, initial=initial)
    if period := _save_form(request, form):
        messages.success(request, "Yakıt taslağı açıldı. Şimdi daireleri doldurup önizleyin.")
        return redirect("heating:period_detail", site_id=site.pk, period_id=period.pk)
    return render(
        request, "heating/period_form.html", {"site": site, "form": form, "title": "Yakıt faturasını paylaştır"}
    )


@site_view("billing.manage")
def period_update(request, site, period_id: int):
    period = _period(site, period_id)
    if not period.is_draft:
        messages.error(request, "Onaylanmış ya da iptal edilmiş dönem değiştirilemez.")
        return redirect("heating:period_detail", site_id=site.pk, period_id=period.pk)
    form = _bound_period(request, site, instance=period)
    if saved := _save_form(request, form):
        messages.success(request, "Fatura bilgisi güncellendi.")
        return redirect("heating:period_detail", site_id=site.pk, period_id=saved.pk)
    return render(
        request,
        "heating/period_form.html",
        {"site": site, "form": form, "period": period, "title": f"{period} · düzenle"},
    )


def _is_metered(period) -> bool:
    return period.method == HeatingPeriod.Method.METER


def _has_table(period) -> bool:
    return period.method in (HeatingPeriod.Method.MANUAL, HeatingPeriod.Method.METER)


@site_view("finance.view")
def period_detail(request, site, period_id: int):
    """Taslakta daire tablosu (girdi); onaylı ya da iptal dönemde sonuç."""
    period = _period(site, period_id)
    can_manage = has_perm(request, "billing.manage", site.pk)
    if period.is_draft and not _has_table(period):
        return redirect("heating:period_preview", site_id=site.pk, period_id=period.pk)
    if not period.is_draft:
        rows = period.rows.select_related("unit__block").order_by(
            "unit__block__order", "unit__block__name", "unit__sort_key"
        )
        return render(
            request,
            "heating/period_result.html",
            {
                "site": site,
                "period": period,
                "rows": rows,
                "metered": _is_metered(period),
                "difference": period.amount - period.batch.total,
                "can_manage": can_manage,
                "cancel_form": CancelForm(),
            },
        )
    errors, raw = {}, {}
    if request.method == "POST":
        if not can_manage:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        unit_ids = [u.pk for u in services.scope_units(period)]
        values, errors, raw = read_table(request.POST, unit_ids, metered=_is_metered(period))
        if not errors:
            try:
                services.save_rows(period, values)
            except services.HeatingError as exc:
                messages.error(request, str(exc))
                return redirect("heating:period_detail", site_id=site.pk, period_id=period.pk)
            if "onizle" in request.POST:
                return redirect("heating:period_preview", site_id=site.pk, period_id=period.pk)
            messages.success(request, "Kaydedildi.")
            return redirect("heating:period_detail", site_id=site.pk, period_id=period.pk)
        messages.error(request, f"{len(errors)} satırda hata var; hiçbir satır kaydedilmedi.")
    result = services.distribute(period, with_people=False)
    for r in result.rows:
        r.error, r.raw = errors.get(r.unit.pk), raw.get(r.unit.pk)
    return render(
        request,
        "heating/period_draft.html",
        {
            "site": site,
            "period": period,
            "result": result,
            "metered": _is_metered(period),
            "missing": sum(1 for r in result.rows if r.unresolved),
            "can_manage": can_manage,
            "resolutions": [c for c in period.rows.model.Resolution.choices if c[0]],
        },
    )


@require_POST
@site_view("billing.manage")
def period_paste(request, site, period_id: int):
    period = _period(site, period_id)
    columns = READING_COLUMNS if _is_metered(period) else AMOUNT_COLUMNS
    units = services.scope_units(period)
    parsed = parse_unit_table(
        request.POST.get("liste", "")[:PASTE_LIMIT],
        [(u.pk, u.block.name if u.block_id else None, u.number) for u in units],
        len(columns),
    )
    values, errors = {}, list(parsed.errors)
    labels = {u.pk: u.label for u in units}
    for unit_id, cells in parsed.values.items():
        try:
            values[unit_id] = {c: parse_cell(c, text) for c, text in zip(columns, cells, strict=True)}
        except (InvalidAmount, InvalidQuantity):
            errors.append(f"{labels[unit_id]}: “{' '.join(cells)[:40]}” okunamadı.")
    if errors:
        shown = " ".join(errors[:5]) + (f" (+{len(errors) - 5} hata)" if len(errors) > 5 else "")
        messages.error(request, f"Liste aktarılmadı. {shown}")
    else:
        try:
            services.save_rows(period, values)
        except services.HeatingError as exc:
            messages.error(request, str(exc))
        else:
            how = " Daire adı olmadığı için satırlar sırayla eşleşti; tabloyu kontrol edin." if parsed.by_order else ""
            messages.success(request, f"{len(values)} daire dolduruldu.{how}")
    return redirect("heating:period_detail", site_id=site.pk, period_id=period.pk)


@site_view("finance.view")
def period_preview(request, site, period_id: int):
    period = _period(site, period_id)
    if not period.is_draft:
        return redirect("heating:period_detail", site_id=site.pk, period_id=period.pk)
    result = services.distribute(period)
    return render(
        request,
        "heating/period_preview.html",
        {
            "site": site,
            "period": period,
            "result": result,
            "metered": _is_metered(period),
            "has_table": _has_table(period),
            "can_manage": has_perm(request, "billing.manage", site.pk),
        },
    )


@require_POST
@site_view("billing.manage")
def period_approve(request, site, period_id: int):
    period = _period(site, period_id)
    try:
        period = services.approve(
            period,
            request.user,
            digest=request.POST.get("ozet", ""),
            accept_difference=request.POST.get("fark_kabul") == "1",
        )
    except services.HeatingError as exc:
        messages.error(request, str(exc))
        return redirect("heating:period_preview", site_id=site.pk, period_id=period_id)
    messages.success(request, f"{period} onaylandı: {period.batch.unit_count} daire borçlandırıldı.")
    return redirect("heating:period_detail", site_id=site.pk, period_id=period.pk)


@require_POST
@site_view("billing.manage")
def period_cancel(request, site, period_id: int):
    period = _period(site, period_id)
    form = CancelForm(request.POST)
    if not form.is_valid():
        messages.error(request, "İptal nedeni yazın.")
    else:
        try:
            services.cancel(period, request.user, form.cleaned_data["reason"])
        except services.HeatingError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Yakıt borçlandırması iptal edildi. Ödemeler diğer borçlara sayıldı.")
    return redirect("heating:period_detail", site_id=site.pk, period_id=period.pk)


@require_POST
@site_view("billing.manage")
def period_delete(request, site, period_id: int):
    period = _period(site, period_id)
    try:
        services.delete_draft(period)
    except services.HeatingError as exc:
        messages.error(request, str(exc))
        return redirect("heating:period_detail", site_id=site.pk, period_id=period_id)
    messages.success(request, "Taslak silindi. Kaydedilmiş fatura varsa Ödenecek faturalar sayfasında durur.")
    return redirect("heating:season", site_id=site.pk)


@require_POST
@site_view("billing.manage")
def period_copy(request, site, period_id: int):
    try:
        draft = services.copy_cancelled(_period(site, period_id), request.user)
    except services.HeatingError as exc:
        messages.error(request, str(exc))
        return redirect("heating:period_detail", site_id=site.pk, period_id=period_id)
    messages.success(request, "Girdiler yeni taslağa kopyalandı. Düzeltip yeniden önizleyin.")
    return redirect("heating:period_detail", site_id=site.pk, period_id=draft.pk)


@site_view("billing.manage")
def settings_view(request, site):
    setup_site(site)
    conf = services.settings_for(site)
    fields = SettingsForm.Meta.fields
    before = snapshot(conf, fields)
    form = SettingsForm(request.POST or None, instance=conf, site=site)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            conf: HeatingSettings = form.save()
            record("heating.settings", conf, changes(before, snapshot(conf, fields)), site_id=site.pk)
        messages.success(request, "Yakıt ayarları kaydedildi. Açılmış taslakların oranı değişmez.")
        return redirect("heating:season", site_id=site.pk)
    return render(request, "heating/settings.html", {"site": site, "form": form})
