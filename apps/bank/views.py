from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.services import record
from apps.billing.services import setup_site
from apps.imports.xlsx import SheetError
from apps.property.models import Unit
from apps.tenancy.permissions import site_view
from domain.money import format_try
from domain.statement import LABELS

from . import services
from .forms import StatementForm
from .models import SenderRule, StatementLine, StatementUpload
from .review import balance_check, build_review, recent_lines

READY_LIMIT, CHOOSE_LIMIT, OTHER_LIMIT = 100, 25, 100
SAMPLE_ROWS = 25


def _uploaded(request, item: StatementUpload):
    """Yükleme sonucunu söyler ve sıradaki ekrana gönderir."""
    if item.status == StatementUpload.Status.COLUMNS:
        return redirect("bank:columns", site_id=item.site_id, upload_id=item.pk)
    old = item.line_count - item.new_count
    text = f"{item.new_count} yeni satır okundu."
    if old:
        text += f" {old} satır daha önce yüklenmişti, yeniden eklenmedi."
    messages.success(request, text)
    if item.skipped_rows:
        numbers = ", ".join(map(str, item.skipped_rows[:10]))
        messages.warning(request, f"{len(item.skipped_rows)} satır okunamadı (dosyadaki satır: {numbers}).")
    if item.broken_balance:
        messages.warning(
            request, "Dosyadaki bakiyeler tutarlarla uyuşmuyor; dosyada eksik satır olabilir. Kaydetmeden kontrol edin."
        )
    return redirect("bank:review", site_id=item.site_id, account_id=item.account_id)


@site_view("payments.manage")
def home(request, site):
    setup_site(site)
    form = StatementForm(request.POST or None, request.FILES or None, site=site)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            item = services.upload(
                site,
                d["account"],
                name=d["file"].name,
                data=d["file"].read(),
                user=request.user,
                choose=d["choose"],
            )
        except (SheetError, services.BankError) as exc:
            form.add_error("file", str(exc))
        else:
            return _uploaded(request, item)
    waiting = StatementLine.objects.filter(site=site, status="open")
    accounts = [(a, waiting.filter(account=a).count()) for a in services.bank_accounts(site)]
    return render(
        request,
        "bank/home.html",
        {
            "site": site,
            "form": form,
            "accounts": accounts,
            "uploads": StatementUpload.objects.filter(site=site)
            .select_related("account", "created_by")
            .annotate(waiting=Count("lines", filter=Q(lines__status="open")))[:10],
            "rules": SenderRule.objects.filter(site=site).select_related("unit__block"),
        },
    )


@site_view("payments.manage")
def columns(request, site, upload_id: int):
    item = get_object_or_404(StatementUpload, pk=upload_id, site=site, status=StatementUpload.Status.COLUMNS)
    width = max(len(row) for row in item.grid)
    chosen = [request.POST.get(f"sutun_{i}", "") for i in range(width)]
    if request.method == "POST":
        picked = {key: i for i, key in enumerate(chosen) if key in LABELS}
        try:
            if len(picked) != sum(key in LABELS for key in chosen):
                raise services.BankError("Aynı başlığı iki sütuna veremezsiniz.")
            item = services.choose_columns(item, picked, request.user)
        except (SheetError, services.BankError) as exc:
            messages.error(request, str(exc))
        else:
            return _uploaded(request, item)
    rows = [row + [None] * (width - len(row)) for row in item.grid[:SAMPLE_ROWS]]
    return render(
        request,
        "bank/columns.html",
        {"site": site, "item": item, "chosen": list(enumerate(chosen)), "rows": rows, "labels": LABELS.items()},
    )


@site_view("payments.manage")
@require_POST
def discard(request, site, upload_id: int):
    count = services.discard(get_object_or_404(StatementUpload, pk=upload_id, site=site))
    text = f"Bekleyen {count} satır silindi. Yazılmış kayıtlar değişmedi." if count else "Yükleme silindi."
    messages.info(request, text)
    return redirect("bank:home", site_id=site.pk)


@site_view("payments.manage")
def review(request, site, account_id: int):
    account = get_object_or_404(services.bank_accounts(site), pk=account_id)
    result = build_review(site, account)
    if request.method == "POST":
        handler = {"hazir": _save_ready, "secim": _save_choices, "kayitli": _save_recorded}.get(
            request.POST.get("grup")
        )
        if handler is None:
            raise Http404
        handler(request, site, result)
        return redirect("bank:review", site_id=site.pk, account_id=account.pk)
    recent = recent_lines(site, account)
    return render(
        request,
        "bank/review.html",
        {
            "site": site,
            "account": account,
            "review": result,
            "ready": result.ready[:READY_LIMIT],
            "choose": result.choose[:CHOOSE_LIMIT],
            "recorded": result.recorded[:OTHER_LIMIT],
            "outgoing": result.outgoing[:OTHER_LIMIT],
            "balance": balance_check(site, account, result),
            "units": Unit.objects.filter(site=site, is_archived=False).select_related("block"),
            "recent": recent,
            "undone": any(line.undone for line in recent),
        },
    )


def _run(request, jobs) -> int:
    """İşleri tek tek uygular; biri olmazsa diğerleri yine kaydedilir."""
    done, errors = 0, []
    for job in jobs:
        try:
            job()
        except services.BankError as exc:
            errors.append(str(exc))
        else:
            done += 1
    for text in dict.fromkeys(errors):
        messages.error(request, f"{errors.count(text)} satır işlenmedi: {text}")
    return done


def _save_ready(request, site, result) -> None:
    """Yalnızca ekranda görülen öneri hâlâ geçerliyse yazar."""
    ticked = set(request.POST.getlist("satir"))
    chosen = [r for r in result.ready if str(r.line.pk) in ticked]
    same = [r for r in chosen if request.POST.get(f"daire_{r.line.pk}") == str(r.unit.pk)]
    if not ticked:
        messages.warning(request, "Önce en az bir satır işaretleyin.")
        return
    if len(same) < len(ticked):
        messages.warning(
            request,
            f"{len(ticked) - len(same)} satırın durumu siz bakarken değişti; kaydedilmedi, yeniden kontrol edin.",
        )
    paid = []

    def job(row):
        paid.append(services.pay_line(site, row.line.pk, row.unit, request.user, payer=row.payer).amount)

    if done := _run(request, [lambda r=r: job(r) for r in same]):
        messages.success(request, f"{done} tahsilat kaydedildi, toplam {format_try(sum(paid))}.")


def _save_choices(request, site, result) -> None:
    units = Unit.objects.filter(site=site, is_archived=False).in_bulk()
    pay, link, skip = [], [], []
    for row in result.choose:
        value, pk = request.POST.get(f"secim_{row.line.pk}", ""), row.line.pk
        kind, number = value[:1], value[1:]
        if value == "atla":
            skip.append(lambda pk=pk: services.skip_line(site, pk, request.user))
        elif kind == "d" and number.isdecimal() and int(number) in units:
            unit = units[int(number)]
            payer = row.payer if row.unit and row.unit.pk == unit.pk else None
            pay.append(
                lambda pk=pk, unit=unit, payer=payer, learn=not row.known: services.pay_line(
                    site, pk, unit, request.user, payer=payer, learn=learn
                )
            )
        elif kind == "k" and row.entry and number == str(row.entry.pk):
            link.append(lambda pk=pk, entry=row.entry: services.link_line(site, pk, entry, request.user))
    if not (pay or link or skip):
        messages.warning(request, "Önce en az bir satırda seçim yapın.")
        return
    parts = [
        f"{n} {text}"
        for jobs, text in (
            (pay, "tahsilat kaydedildi"),
            (link, "satır girilmiş kayda bağlandı"),
            (skip, "satır geçildi"),
        )
        if (n := _run(request, jobs))
    ]
    if parts:
        messages.success(request, ", ".join(parts) + ".")


def _save_recorded(request, site, result) -> None:
    ticked = {tuple(v.split(":", 1)) for v in request.POST.getlist("satir")}
    rows = [r for r in result.recorded if (str(r.line.pk), str(r.entry.pk)) in ticked]
    done = _run(request, [lambda r=r: services.link_line(site, r.line.pk, r.entry, request.user) for r in rows])
    if done:
        messages.success(request, f"{done} satır kapatıldı; yeni kayıt yazılmadı.")


@site_view("payments.manage")
@require_POST
def line_action(request, site, line_id: int, action: str):
    line = get_object_or_404(StatementLine, pk=line_id, site=site)
    jobs = {
        "degistir": lambda: services.set_manual(site, line.pk),
        "gec": lambda: services.skip_line(site, line.pk, request.user),
        "yeniden": lambda: services.reopen(site, line.pk),
    }
    if action not in jobs:
        raise Http404
    _run(request, [jobs[action]])
    return redirect("bank:review", site_id=site.pk, account_id=line.account_id)


@site_view("payments.manage")
@require_POST
def rule_delete(request, site, rule_id: int):
    rule = get_object_or_404(SenderRule, pk=rule_id, site=site)
    with transaction.atomic():
        record("sender_rule.deleted", rule, {"daire": rule.unit_id}, site_id=site.pk)
        rule.delete()
    messages.success(request, "Gönderen silindi.")
    return redirect("bank:home", site_id=site.pk)
