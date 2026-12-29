"""Daire arama: "12", "A-12", "A Blok 12" ya da şu anki malik/kiracının adı, telefonu."""

from django.db.models import Q
from django.utils import timezone

from domain.paste import unit_key

from .models import Block, Unit


def matching_units(site, text: str, *, phones: bool = True) -> set[int]:
    """`phones=False`: numarayı göremeyen kullanıcı numarayla arayarak da kime ait olduğunu bulamaz."""
    from apps.people.models import Occupancy, active_on

    people = Occupancy.objects.filter(active_on(timezone.localdate()), unit__site=site)
    for word in text.split():  # "Ad Soyad" iki alana bölünür
        match = Q(person__first_name__icontains=word) | Q(person__last_name__icontains=word)
        if phones:
            match |= Q(person__phone__icontains=word)
        people = people.filter(match)
    found = set(people.values_list("unit_id", flat=True))
    key = unit_key(text)
    if key:
        for pk, block, number in Unit.objects.filter(site=site).values_list("pk", "block__name", "number"):
            if key in (unit_key(number), unit_key(f"{block or ''} {number}")):
                found.add(pk)
    return found


def block_filter(site, value: int | None) -> dict | None:
    """Blok süzgeci; tek bloklu sitede gösterilmez."""
    blocks = list(Block.objects.filter(site=site))
    if len(blocks) < 2:
        return None
    return {
        "name": "blok",
        "label": "Blok",
        "value": str(value or ""),
        "options": [("", "Tümü"), *((str(b.pk), b.name) for b in blocks)],
    }
