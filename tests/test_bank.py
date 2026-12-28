"""Banka ekstresi: onaysız kayıt yok, aynı hareket iki kez yazılmaz, işlenen satırın açıklaması kalmaz."""

import base64
import zlib
from datetime import date
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook

from apps.bank import services
from apps.bank.files import read_grids
from apps.bank.models import SenderRule, StatementLine, StatementUpload
from apps.bank.review import balance_check, build_review
from apps.core.context import tenant_context
from apps.expenses import services as expenses
from apps.imports.xlsx import SheetError
from apps.ledger import services as ledger
from apps.ledger.models import Account, JournalEntry
from apps.payments import services as payments
from apps.payments.models import Payment
from apps.people import services as people
from apps.people.models import Occupancy, Person
from apps.tenancy.models import Role

from .conftest import add_member, make_user, panel_client
from .test_overview import build, dues, pay

NOV = date(2026, 11, 1)
HEAD = ["Tarih", "Açıklama", "Tutar", "Bakiye"]
# Eski .xls örneği (sentetik; b85 + zlib): başlık, A-1 aidat 1.000,00 ve Elektrik -250,50
XLS = (
    "c-rk)O=uHA6#izjNz>5$nhI^9go0ITEtFoov};Ri1xcwQ_=BKZvtUSU%NoIY&}!{b5PI_GQmF?oRWJUag5Ep`6?+f_A=QHiK~NMt"
    "v{~Q0-DnyW8qh*zzh&Ocyf^R7+kG={cK5|xG(UZ(egS3Zf(Hew8om;qpi*7zL_l)OlFef6r((HSQ>gY+Abnmu3_h=tF_iIMfP&lV"
    "Q=-6IDu*zNfstV&v5M$nA9Nvo=p-s|jW{9Hu~#vsN13i;dW%OsV!E9<7nyd_*t|H1Ic=b2o3o1dD@`m5LE62?I<J}2j#@mEtN83C"
    "VUP8q+f3`(H700OYcK-}XumORn6e+n4FrJR-nL}2?EoQ<I0btKU#$f2rMRn~BwYUL@&$<hZ8^W{4}3obv7A4psK7X^BfLo_5k!Y7"
    "C0^__PUxeH*u{I=$1LpC&Ga!pL^s}}U1X4jj^k9M=wwbeX;_b*Nsk$n=exJIC-ihm&rx3Q%Nm)Sna%{{5x^-UvMgl;c`MZrO(D$f"
    "C~v3;`Mh}Z)63-0pmvx!<9tlmhsg%%J1m@&8l)UziHE6_w6Mk&rsvse1Gnp$#>s1{n+I#1#*PUdbAhGJG*1U(UfWpG-bC%m54-O-"
    "PQKGNQ+u|5;dFfVl{SqgI^0sEFRux-idJ#uvcv<eSPLidykT1ROA_)c5yyASIWfanlG~0DWoq~2(-A*<iu0`Oo`-rK$CfCwbw&v="
    "FNTlv3Xd0TOFpZ|#1(AodKeD%uodMuR_rAD*|B2B%j;NC*vi#Y1uKe%DV3~rDKXrYDwJA(A^;aIT)1%I!i5VLYYu{6K<$@q)&54{"
    "7y2sazs?esg8Q4~zr`Mm(3PW)%03KJZDOpV^|KycQM4sis8jr3D6x-bH<7^*`;n=5{nF=(D7~K*D@Oj_7OHgqLM49w<N3b>I`QWW"
)


def book(*rows, head=HEAD):
    wb = Workbook()
    wb.active.append(["Örnek Bank"])
    for row in (head, *rows):
        wb.active.append(row)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def person(unit, first, last, start=date(2020, 1, 1), end=None):
    p = Person.objects.create(first_name=first, last_name=last)
    Occupancy.objects.create(unit=unit, person=p, relation="owner", start_date=start, end_date=end)
    return p


@pytest.fixture
def world(org_a, site_a):
    with tenant_context(org_a.pk):
        units = build(site_a)
        dues(site_a, NOV)
        yield site_a, units, Account.objects.get(site=site_a, code="102.01")


def load(site, bank, *rows, **kwargs):
    return services.upload(site, bank, name="ekstre.xlsx", data=book(*rows, **kwargs), user=None)


ONE = ["05.11.2026", "A-1 aidat", 1000, 1000]
TWO = ["06.11.2026", "A-2 aidat", 1000, 2000]
THREE = ["07.11.2026", "A-3 aidat", 1000, 3000]


@pytest.mark.django_db
def test_upload_writes_nothing_until_approved(world):
    site, units, bank = world
    before = JournalEntry.objects.count()
    load(site, bank, ONE, TWO)
    review = build_review(site, bank)
    assert [r.unit for r in review.ready] == units[:2]
    assert JournalEntry.objects.count() == before and not Payment.objects.exists()


@pytest.mark.django_db
def test_same_and_overlapping_files_never_pay_twice(world):
    site, units, bank = world
    assert load(site, bank, ONE, TWO).new_count == 2
    for row in build_review(site, bank).ready:
        services.pay_line(site, row.line.pk, row.unit, None)
    assert load(site, bank, ONE, TWO).new_count == 0
    assert build_review(site, bank).empty
    assert load(site, bank, TWO, THREE).new_count == 1
    review = build_review(site, bank)
    assert [r.unit for r in review.ready] == [units[2]] and not review.choose and not review.recorded
    services.pay_line(site, review.ready[0].line.pk, units[2], None)
    assert Payment.objects.count() == 3 and ledger.balance(bank) == 300000
    with pytest.raises(services.BankError):
        services.pay_line(site, review.ready[0].line.pk, units[2], None)


@pytest.mark.django_db
def test_twin_transfers_are_two_lines_but_reload_adds_none(world):
    site, _, bank = world
    twin = ["05.11.2026", "A-1 aidat", 500, None]
    assert load(site, bank, twin, twin).new_count == 2
    assert load(site, bank, twin, twin).new_count == 0
    assert load(site, bank, twin, twin, twin).new_count == 1


@pytest.mark.django_db
def test_approved_line_is_a_normal_payment_and_its_text_is_erased(world, admin_a, mailoutbox):
    site, units, bank = world
    owner = person(units[0], "Ayşe", "Örnek")
    load(site, bank, ["05.11.2026", "GELEN FAST AYŞE ÖRNEK A-1", 600, 600])
    row = build_review(site, bank).ready[0]
    payment = services.pay_line(site, row.line.pk, row.unit, admin_a, payer=row.payer)
    assert (payment.amount, payment.date, payment.channel, payment.account) == (
        60000,
        date(2026, 11, 5),
        "transfer",
        bank,
    )
    assert payment.payer == owner and payments.unallocated(payment) == 0 and mailoutbox == []
    line = StatementLine.objects.get()
    assert (line.status, line.text, line.reference, line.entry) == ("paid", "", "", payment.entry)


@pytest.mark.django_db
def test_already_entered_payment_is_recognised_once(world):
    site, units, bank = world
    pay(site, units[0], 100000, date(2026, 11, 4))  # bankadan bir gün önce girilmiş
    load(site, bank, ONE, ["05.11.2026", "a blok 1 ikinci", 1000, 2000])
    review = build_review(site, bank)
    assert len(review.recorded) == 1 and not review.ready  # tek kayıt iki satırı karşılamaz
    assert len(review.choose) == 1
    row = review.recorded[0]
    services.link_line(site, row.line.pk, row.entry, None)
    assert Payment.objects.count() == 1
    other = StatementLine.objects.get(status="open")
    with pytest.raises(services.BankError):
        services.link_line(site, other.pk, row.entry, None)


@pytest.mark.django_db
def test_cancelled_payment_does_not_hide_the_line(world):
    site, units, bank = world
    wrong = pay(site, units[0], 100000, date(2026, 11, 5))
    payments.cancel_payment(wrong, None, "yanlış", day=date(2026, 11, 5))
    load(site, bank, ONE)
    review = build_review(site, bank)
    assert len(review.ready) == 1 and not review.recorded


@pytest.mark.django_db
def test_reopen_only_after_payment_is_cancelled_and_text_returns(world):
    site, units, bank = world
    load(site, bank, ONE)
    line = StatementLine.objects.get()
    payment = services.pay_line(site, line.pk, units[1], None)
    with pytest.raises(services.BankError):
        services.reopen(site, line.pk)
    payments.cancel_payment(payment, None, "yanlış daire", day=date(2026, 11, 5))
    services.reopen(site, line.pk)
    assert load(site, bank, ONE).new_count == 0
    line.refresh_from_db()
    assert (line.status, line.text) == ("open", "A-1 aidat")
    assert [r.line for r in build_review(site, bank).choose] == [line]


@pytest.mark.django_db
def test_locked_date_is_flagged_and_not_written(world):
    site, units, bank = world
    load(site, bank, ONE)
    ledger.lock_period(site, date(2026, 11, 30), None)
    review = build_review(site, bank)
    assert not review.ready and review.choose[0].locked
    with pytest.raises(services.BankError):
        services.pay_line(site, review.choose[0].line.pk, units[0], None)
    assert not Payment.objects.exists() and StatementLine.objects.get().status == "open"


@pytest.mark.django_db
def test_outgoing_money_is_compared_with_expenses(world):
    site, _, bank = world
    category = Account.objects.get(site=site, code="770.01")
    expenses.create_expense(
        site,
        day=date(2026, 11, 9),
        category=category,
        paid_from=bank,
        amount=25000,
        description="Asansör bakımı",
        user=None,
    )
    load(site, bank, ["10.11.2026", "Asansör firması", -250, 750], ["11.11.2026", "Masraf", -5, 745])
    review = build_review(site, bank)
    assert [r.line.amount for r in review.recorded] == [-25000]
    assert [r.line.amount for r in review.outgoing] == [-500]
    with pytest.raises(services.BankError):
        services.pay_line(site, review.outgoing[0].line.pk, build_review(site, bank), None)


@pytest.mark.django_db
def test_balance_check_explains_the_difference(world):
    site, units, bank = world
    load(site, bank, ONE, TWO, ["08.11.2026", "Masraf", -5, 1995])
    review = build_review(site, bank)
    check = balance_check(site, bank, review)
    assert (check.bank, check.platform, check.waiting, check.unexplained) == (199500, 0, 199500, 0)
    services.pay_line(site, review.ready[0].line.pk, units[0], None)
    check = balance_check(site, bank, build_review(site, bank))
    assert (check.platform, check.waiting, check.unexplained) == (100000, 99500, 0)


@pytest.mark.django_db
def test_sender_is_learned_from_a_manual_choice_only(world):
    site, units, bank = world
    first = ["05.11.2026", "GELEN EFT MEHMET BABA", 400, None]
    load(site, bank, first)
    row = build_review(site, bank).choose[0]
    services.pay_line(site, row.line.pk, units[2], None, learn=not row.known)
    assert SenderRule.objects.get().words == "baba mehmet"
    load(site, bank, first, ["01.12.2026", "GELEN EFT MEHMET BABA", 300, None])
    ready = build_review(site, bank).ready
    assert [(r.unit, r.reason) for r in ready] == [(units[2], "bilinen gönderen uyuyor")]


@pytest.mark.django_db
def test_moved_out_resident_ends_the_rule_and_anonymising_deletes_it(world):
    site, units, bank = world
    old = person(units[2], "Can", "Eski", end=date(2020, 5, 1))
    SenderRule.objects.create(site=site, words="baba mehmet", unit=units[2])
    row = ["05.11.2026", "MEHMET BABA", 400, None]
    load(site, bank, row)
    assert len(build_review(site, bank).ready) == 1  # taşınma kuraldan önce: kural geçerli
    stay = Occupancy.objects.get(person=old)
    stay.end_date = date(2099, 1, 1)
    stay.save()
    assert not build_review(site, bank).ready
    stay.end_date = date(2020, 5, 1)
    stay.save()
    people.anonymize(old)
    assert not SenderRule.objects.exists()


@pytest.mark.django_db
def test_unknown_layout_asks_for_columns_once(world):
    site, units, bank = world
    head = ["Gün", "Ne", "Kaç"]
    item = load(site, bank, ["05.11.2026", "A-1", 1000], head=head)
    assert item.status == "columns" and item.grid and not StatementLine.objects.exists()
    with pytest.raises(services.BankError):
        services.choose_columns(item, {"day": 1, "text": 0, "amount": 2}, None)
    item = services.choose_columns(item, {"day": 0, "text": 1, "amount": 2}, None)
    assert (item.status, item.grid, item.new_count) == ("ready", [], 1)
    assert load(site, bank, ["06.11.2026", "A-2", 1000], head=head).status == "ready"


@pytest.mark.django_db
def test_old_xls_and_bad_files(world):
    site, _, bank = world
    data = zlib.decompress(base64.b85decode(XLS))
    services.upload(site, bank, name="e.xls", data=data, user=None)
    assert sorted(StatementLine.objects.values_list("day", "amount")) == [
        (date(2026, 11, 5), 100000),
        (date(2026, 11, 6), -25050),
    ]
    for bad in (b"", b"<html>", b"PK\x03\x04bozuk", data[:3000]):
        with pytest.raises(SheetError):
            read_grids(bad)
    with pytest.raises(SheetError):
        load(site, bank, ["05.11.2099", "x", 5, None])


@pytest.mark.django_db
def test_discard_keeps_what_was_written(world):
    site, units, bank = world
    item = load(site, bank, ONE, TWO)
    services.pay_line(site, item.lines.first().pk, units[0], None)
    assert services.discard(item) == 1
    assert StatementLine.objects.get().status == "paid" and Payment.objects.count() == 1
    assert load(site, bank, ONE, TWO).new_count == 1


@pytest.mark.django_db
def test_screens_from_upload_to_payment(client, org_a, admin_a, world):
    site, units, bank = world
    c = panel_client(client, admin_a, org_a)
    assert reverse("bank:home", args=[site.pk]) in c.get(reverse("payments:payment_list", args=[site.pk])).text
    rows = [ONE, ["06.11.2026", "bilinmeyen kişi", 700, 1700], ["07.11.2026", "Masraf", -5, 1695]]
    upload = SimpleUploadedFile("e.xlsx", book(*rows))
    url = reverse("bank:review", args=[site.pk, bank.pk])
    r = c.post(reverse("bank:home", args=[site.pk]), {"account": bank.pk, "file": upload})
    assert r.url == url
    page = c.get(url).text
    assert "Hazır: 1 ödeme" in page and "Siz seçin: 1 ödeme" in page and "Girilmemiş giden para: 1 satır" in page
    a, b, out = StatementLine.objects.order_by("day")
    # Öneri değiştiyse (başka daire gönderildiyse) yazılmaz.
    c.post(url, {"grup": "hazir", "satir": a.pk, f"daire_{a.pk}": units[3].pk})
    assert not Payment.objects.exists()
    c.post(url, {"grup": "hazir", "satir": a.pk, f"daire_{a.pk}": units[0].pk})
    assert Payment.objects.get().unit == units[0]
    c.post(url, {"grup": "secim", f"secim_{b.pk}": f"d{units[1].pk}"})
    c.post(reverse("bank:line_action", args=[site.pk, out.pk, "gec"]))
    assert Payment.objects.count() == 2 and not StatementLine.objects.filter(status="open").exists()
    assert "Bekleyen satır yok" in c.get(url).text
    home = c.get(reverse("bank:home", args=[site.pk])).text
    assert "bilinmeyen kisi" in home and "e.xlsx" in home


@pytest.mark.django_db
def test_column_screen(client, org_a, admin_a, world):
    site, _, bank = world
    c = panel_client(client, admin_a, org_a)
    upload = SimpleUploadedFile("e.xlsx", book(["05.11.2026", "A-1", 1000], head=["Gün", "Ne", "Kaç"]))
    r = c.post(reverse("bank:home", args=[site.pk]), {"account": bank.pk, "file": upload})
    assert "05.11.2026" in c.get(r.url).text
    assert c.post(r.url, {"sutun_0": "day", "sutun_1": "day"}).status_code == 200
    c.post(r.url, {"sutun_0": "day", "sutun_1": "text", "sutun_2": "amount"})
    assert StatementUpload.objects.get().status == "ready"


@pytest.mark.django_db
def test_only_people_who_take_payments_may_open(client, org_a, admin_b, world):
    site, _, bank = world
    load(site, bank, ONE)
    line = StatementLine.objects.get()
    gets = [reverse("bank:home", args=[site.pk]), reverse("bank:review", args=[site.pk, bank.pk])]
    action = reverse("bank:line_action", args=[site.pk, line.pk, "gec"])
    field = make_user("saha@example.test")
    add_member(field, org_a, role=Role.FIELD_STAFF, site=site)
    c = panel_client(client, field, org_a)
    assert {c.get(u).status_code for u in gets} | {c.post(action).status_code} == {403}
    c = panel_client(client, admin_b)
    assert {c.get(u).status_code for u in gets} | {c.post(action).status_code} == {404}
    line.refresh_from_db()
    assert line.status == "open"
