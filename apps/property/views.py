from django.contrib import messages
from django.db import transaction
from django.db.models import Prefetch
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.audit.services import record
from apps.core.listing import Listing, choice, number, search_text
from apps.core.utils import changes, snapshot
from apps.people.models import Occupancy, active_on
from apps.tenancy.permissions import site_view

from .board import BoardBlock, bell_status, door_board, is_late, late_unit_ids
from .forms import BlockCreateForm, BlockForm, BulkUnitForm, UnitForm, UnitTypeForm, UnitWithPeopleForm
from .models import Block, Unit, UnitType
from .search import block_filter, matching_units


def units_with_people(site, *, archived=False):
    today = timezone.localdate()
    current = Occupancy.objects.filter(active_on(today)).select_related("person").order_by("relation", "start_date")
    return (
        Unit.objects.filter(site=site, is_archived=archived)
        .select_related("block", "unit_type")
        .prefetch_related(Prefetch("occupancies", queryset=current, to_attr="current_occupancies"))
    )


@site_view()
def unit_list(request, site):
    archived = request.GET.get("arsiv") == "1"
    units = units_with_people(site, archived=archived)
    block_id = number(request, "blok")
    if block_id:
        units = units.filter(block_id=block_id)
    from apps.reports.services import unit_balances
    from apps.tenancy.permissions import has_perm

    phones = has_perm(request, "people.contact", site.pk)
    q = search_text(request)
    if q:
        units = units.filter(pk__in=matching_units(site, q, phones=phones))
    finance = has_perm(request, "finance.view", site.pk)
    status = choice(request, "bakiye", {"borclu", "avansli"}) if finance else ""
    units = list(units)
    balances = unit_balances(site) if finance else {}
    late = late_unit_ids(site, timezone.localdate()) if finance else set()
    for u in units:
        u.balance = balances.get(u.pk, 0)
        u.bell = bell_status(u.balance, u.pk in late)
    if status:
        units = [u for u in units if (u.balance > 0 if status == "borclu" else u.balance < 0)]
    listing = Listing(request, units, sorts={"bakiye": lambda u: u.balance} if finance else {}, size=100)
    filters = [
        block_filter(site, block_id),
        {
            "name": "bakiye",
            "label": "Bakiye",
            "value": status,
            "options": [("", "Tümü"), ("borclu", "Borçlu"), ("avansli", "Fazla ödemesi olan")],
        }
        if finance
        else None,
        {
            "name": "arsiv",
            "label": "Durum",
            "value": "1" if archived else "",
            "options": [("", "Aktif"), ("1", "Arşiv")],
        },
    ]
    return render(
        request,
        "property/unit_list.html",
        {
            "site": site,
            "listing": listing,
            "finance": finance,
            "search_hint": "Daire, ad ya da telefon" if phones else "Daire ya da ad",
            "filters": [f for f in filters if f],
            "filtered": bool(q or block_id or status or archived),
            "q": q,
            "block_id": block_id,
            "archived": archived,
        },
    )


@site_view("property.manage")
def unit_create(request, site):
    from apps.people.services import find_or_create_person

    initial = {}
    raw_block = request.GET.get("blok")
    if raw_block and raw_block.isdigit():
        initial["block"] = Block.objects.filter(site=site, pk=int(raw_block)).first()
    form = UnitWithPeopleForm(request.POST or None, site=site, initial=initial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            unit = form.save()
            record("unit.created", unit, {"no": unit.label}, site_id=site.pk)
            start = form.cleaned_data.get("start_date") or timezone.localdate()
            people = {key: form.person(key) for key, _ in form.PEOPLE}
            liable = form.cleaned_data.get("liable") or ("tenant" if people["tenant"] else "owner")
            added = []
            for key, relation in (("owner", Occupancy.Relation.OWNER), ("tenant", Occupancy.Relation.TENANT)):
                data = people[key]
                if not data:
                    continue
                person, created = find_or_create_person(data["first"], data["last"], data["phone"], data["email"])
                if created:
                    record("person.created", person, site_id=site.pk)
                occ = Occupancy.objects.create(
                    unit=unit, person=person, relation=relation, start_date=start, is_liable=liable == key
                )
                record(
                    "occupancy.created",
                    occ,
                    {"bolum": unit.pk, "kisi": person.pk, "iliski": relation, "baslangic": str(start)},
                    site_id=site.pk,
                )
                added.append(person.full_name)
        extra = f" ({', '.join(added)})" if added else ""
        messages.success(request, f"{unit.label} eklendi{extra}.")
        if "add_another" in request.POST:
            url = reverse("property:unit_create", args=[site.pk])
            return redirect(f"{url}?blok={unit.block_id}" if unit.block_id else url)
        return redirect("property:unit_detail", site_id=site.pk, unit_id=unit.pk)
    return render(request, "property/unit_form.html", {"site": site, "form": form, "title": "Yeni daire"})


@site_view("property.manage")
def unit_bulk_create(request, site):
    form = BulkUnitForm(request.POST or None, site=site)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            for n in range(d["first"], d["last"] + 1):
                Unit.objects.create(
                    site=site, block=d["block"], number=str(n), kind=d["kind"], unit_type=d["unit_type"]
                )
            count = d["last"] - d["first"] + 1
            record(
                "unit.bulk_created",
                site,
                {"blok": d["block"].name if d["block"] else None, "ilk": d["first"], "son": d["last"]},
                site_id=site.pk,
            )
        messages.success(
            request, f"{count} daire eklendi. Arsa payı ve m² bilgilerini daire sayfasından girebilirsiniz."
        )
        return redirect("property:unit_list", site_id=site.pk)
    return render(request, "property/unit_bulk_form.html", {"site": site, "form": form})


@site_view()
def unit_detail(request, site, unit_id: int):
    unit = get_object_or_404(Unit.objects.select_related("block", "unit_type"), pk=unit_id, site=site)
    occupancies = unit.occupancies.select_related("person").order_by("end_date", "-start_date")
    today = timezone.localdate()
    from apps.billing.models import DuesAgreement
    from apps.heating.services import unit_history
    from apps.reports.services import unit_balances, unit_open_charges, unit_statement
    from apps.tenancy.permissions import has_perm

    open_charges = unit_open_charges(unit)
    balance = unit_balances(site, [unit.pk]).get(unit.pk, 0)

    return render(
        request,
        "property/unit_detail.html",
        {
            "site": site,
            "unit": unit,
            "current": [o for o in occupancies if o.is_active_on(today)],
            "past": [o for o in occupancies if not o.is_active_on(today)],
            "agreements": DuesAgreement.objects.filter(unit=unit).order_by("-valid_from"),
            "open_charges": open_charges,
            "balance": balance,
            "bell": bell_status(balance, any(is_late(c.due_date, today) for c in open_charges)),
            "statement": unit_statement(unit, limit=12)[::-1],
            "today": today,
            "fuel": unit_history(unit, limit=14) if has_perm(request, "finance.view", site.pk) else [],
            "notifications": unit.notifications.select_related("created_by")[:5],
        },
    )


@site_view("property.manage")
def unit_update(request, site, unit_id: int):
    unit = get_object_or_404(Unit, pk=unit_id, site=site)
    fields = UnitForm.Meta.fields
    before = snapshot(unit, fields)
    form = UnitForm(request.POST or None, instance=unit, site=site)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            unit = form.save()
            record("unit.updated", unit, changes(before, snapshot(unit, fields)), site_id=site.pk)
        messages.success(request, "Daire güncellendi.")
        return redirect("property:unit_detail", site_id=site.pk, unit_id=unit.pk)
    return render(request, "property/unit_form.html", {"site": site, "form": form, "title": f"{unit.label} · düzenle"})


@site_view("property.manage")
def unit_archive(request, site, unit_id: int):
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    unit = get_object_or_404(Unit, pk=unit_id, site=site)
    from apps.reports.services import unit_balances

    if not unit.is_archived and unit_balances(site, [unit.pk]).get(unit.pk):
        # Arşivli daireye tahsilat girilemez; borcu ya da avansı arşivde sıkışıp kalırdı.
        messages.error(request, "Dairenin borcu ya da fazla ödemesi var. Önce hesabı kapatın, sonra arşivleyin.")
        return redirect("property:unit_detail", site_id=site.pk, unit_id=unit.pk)
    with transaction.atomic():
        unit.is_archived = not unit.is_archived
        unit.save(update_fields=["is_archived", "updated_at"])
        record("unit.archived" if unit.is_archived else "unit.restored", unit, site_id=site.pk)
    messages.success(request, "Daire arşivlendi." if unit.is_archived else "Daire arşivden çıkarıldı.")
    return redirect("property:unit_detail", site_id=site.pk, unit_id=unit.pk)


@site_view()
def block_list(request, site):
    """Bloklar: her blok bir kart (daire sayısı, borçlu daire, toplam borç). Blokla birlikte daireler açılabilir."""
    from apps.tenancy.permissions import has_perm

    can_manage = has_perm(request, "property.manage", site.pk)
    form = BlockCreateForm(request.POST or None, site=site, prefix="blok")
    if request.method == "POST":
        if not can_manage:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        if form.is_valid():
            with transaction.atomic():
                order = (
                    Block.objects.filter(site=site).order_by("-order").values_list("order", flat=True).first() or 0
                ) + 1
                block = Block.objects.create(site=site, name=form.cleaned_data["name"], order=order)
                numbers = form.unit_numbers()
                for no, floor in numbers:
                    Unit.objects.create(
                        site=site, block=block, number=str(no), floor=floor, unit_type=form.cleaned_data["unit_type"]
                    )
                record("block.created", block, {"name": block.name, "daire": len(numbers)}, site_id=site.pk)
            note = f" ve {len(numbers)} daire" if numbers else ""
            messages.success(request, f"{block.name}{note} eklendi.")
            return redirect("property:block_list", site_id=site.pk)
    show_money = has_perm(request, "finance.view", site.pk)
    board = door_board(site, today=timezone.localdate(), money=show_money)
    filled = {b.block.pk: b for b in board.blocks if b.block}
    blocks = [filled.get(b.pk) or BoardBlock(b.name, b) for b in Block.objects.filter(site=site)]
    open_form = request.method == "POST" or not blocks
    blocks += [b for b in board.blocks if b.block is None]
    return render(
        request,
        "property/block_list.html",
        {
            "site": site,
            "blocks": blocks,
            "form": form,
            "can_manage": can_manage,
            "show_money": show_money,
            "late": board.late,
            "open_form": open_form,
        },
    )


@site_view()
def structure(request, site):
    """Daire tipleri ve tipe göre aylık aidat."""
    from apps.tenancy.permissions import has_perm

    can_manage = has_perm(request, "property.manage", site.pk)
    type_form = UnitTypeForm(request.POST or None, prefix="tip", site=site)
    if request.method == "POST":
        if not can_manage:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        if type_form.is_valid():
            with transaction.atomic():
                ut = type_form.save()
                record("unit_type.created", ut, {"name": ut.name, "aidat": ut.default_amount}, site_id=site.pk)
            messages.success(request, f"{ut.name} eklendi.")
            return redirect("property:structure", site_id=site.pk)
    return render(
        request,
        "property/structure.html",
        {
            "site": site,
            "unit_types": UnitType.objects.filter(site=site),
            "type_form": type_form,
            "can_manage": can_manage,
        },
    )


@site_view("property.manage")
def block_update(request, site, block_id: int):
    block = get_object_or_404(Block, pk=block_id, site=site)
    return _simple_edit(request, site, block, BlockForm, "block.updated", back="property:block_list")


@site_view("property.manage")
def unit_type_update(request, site, type_id: int):
    obj = get_object_or_404(UnitType, pk=type_id, site=site)
    return _simple_edit(request, site, obj, UnitTypeForm, "unit_type.updated")


def _simple_edit(request, site, obj, form_class, action, back="property:structure"):
    fields = form_class.Meta.fields
    before = snapshot(obj, fields)
    form = form_class(request.POST or None, instance=obj, site=site)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            obj = form.save()
            record(action, obj, changes(before, snapshot(obj, fields)), site_id=site.pk)
        messages.success(request, "Kaydedildi.")
        return redirect(back, site_id=site.pk)
    ctx = {"site": site, "form": form, "title": f"{obj} · düzenle", "back": back}
    return render(request, "property/simple_form.html", ctx)
