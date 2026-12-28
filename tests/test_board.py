"""Zil panosu: renkler raporlardaki borç bilgisiyle aynı şeyi söyler ve yalnızca yetkiliye görünür."""

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.core.context import tenant_context
from apps.property.board import door_board
from apps.property.models import Block, Unit
from apps.tenancy.models import Role

from .conftest import add_member, make_user, panel_client
from .test_overview import DEC, OCT, TODAY, build, dues, figures, pay


@pytest.fixture
def world(org_a, site_a):
    with tenant_context(org_a.pk):
        yield site_a, build(site_a)


def statuses(board):
    return {b.unit.number: b.status for block in board.blocks for b in block.bells}


@pytest.mark.django_db
def test_status_matches_the_figures(world):
    site, units = world
    dues(site, OCT)
    dues(site, DEC)
    pay(site, units[0], 200000, date(2026, 12, 5))  # borcu yok
    pay(site, units[1], 100000, date(2026, 12, 5))  # yalnızca aralık borcu kaldı
    pay(site, units[2], 300000, date(2026, 12, 5))  # avanslı
    board = door_board(site, today=TODAY)
    assert statuses(board) == {"1": "", "2": "debt", "3": "", "4": "late"}
    f = figures(site)
    assert (board.units, board.debtors, board.late) == (4, f.debtors, f.old_debt_units) == (4, 2, 1)


@pytest.mark.django_db
def test_high_numbers_are_on_top_and_blocks_are_separate(world):
    site, units = world
    block = Block.objects.create(site=site, name="B Blok", order=5)
    for n in ("2", "10"):
        Unit.objects.create(site=site, block=block, number=n)
    Unit.objects.create(site=site, block=block, number="11", is_archived=True)
    board = door_board(site, today=TODAY)
    assert [(b.name, [x.unit.number for x in b.bells]) for b in board.blocks] == [
        ("A Blok", ["4", "3", "2", "1"]),
        ("B Blok", ["10", "2"]),
    ]


@pytest.mark.django_db
def test_query_count_does_not_grow_with_units(world):
    site, units = world
    dues(site, DEC)

    def count():
        with CaptureQueriesContext(connection) as ctx:
            door_board(site, today=TODAY)
        return len(ctx)

    before = count()
    for n in range(20, 40):
        Unit.objects.create(site=site, block=units[0].block, number=str(n))
    assert count() == before


@pytest.mark.django_db
def test_board_is_hidden_without_finance_permission(client, org_a, site_a):
    with tenant_context(org_a.pk):
        build(site_a)
    url = reverse("tenancy:site_detail", args=[site_a.pk])
    pages = {}
    for role in (Role.ORG_ADMIN, Role.FIELD_STAFF):
        user = make_user(f"{role}@example.test")
        add_member(user, org_a, role)
        pages[role] = panel_client(client, user, org_a).get(url).content.decode()
    assert "zil-panosu" in pages[Role.ORG_ADMIN]
    assert "zil-panosu" not in pages[Role.FIELD_STAFF]


@pytest.mark.django_db
def test_unit_pages_show_the_same_status_and_hide_it_without_permission(client, org_a, site_a):
    with tenant_context(org_a.pk):
        units = build(site_a)
        dues(site_a, OCT)
        empty = Block.objects.create(site=site_a, name="Boş Blok", order=9)
    blocks = reverse("property:block_list", args=[site_a.pk])
    listing = reverse("property:unit_list", args=[site_a.pk])
    detail = reverse("property:unit_detail", args=[site_a.pk, units[0].pk])
    admin, staff = make_user("yonetici@example.test"), make_user("saha@example.test")
    add_member(admin, org_a, Role.ORG_ADMIN)
    add_member(staff, org_a, Role.FIELD_STAFF)

    c = panel_client(client, admin, org_a)
    for url, bells in ((blocks, 4), (listing, 4), (detail, 1)):
        html = c.get(url).content.decode()
        assert html.count("bell-late") + html.count("bell-debt") == bells, url
    html = c.get(blocks).content.decode()
    assert empty.name in html and "Bu blokta henüz daire yok" in html

    c = panel_client(client, staff, org_a)
    for url in (blocks, listing, detail):
        html = c.get(url).content.decode()
        assert "bell-late" not in html and "bell-debt" not in html, url
        assert "borçlu" not in html.lower() and "borcu yok" not in html, url
