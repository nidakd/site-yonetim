"""Gösterim için ayrıntılı, tamamen SENTETİK veri kurar (gerçek kişi verisi yoktur).

    scripts/demo.sh python manage.py seed_showcase

- Yalnızca adı `_demo` ile biten (ya da test) veritabanında çalışır; başka veritabanını reddeder.
- Tarihler bugüne göre, rastgelelik sabit tohumla: aynı gün aynı komut aynı veriyi üretir.
- Bütün kayıtlar uygulamanın kendi servisleriyle oluşturulur; tabloya doğrudan muhasebe kaydı yazılmaz.
- Şifreler ve doğrulama anahtarları gerçekten rastgeledir ve yalnızca `--credentials` dosyasına yazılır.
"""

from __future__ import annotations

import random
import secrets
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from apps.billing import opening
from apps.billing import services as billing
from apps.billing.models import ChargeBatch, ChargeType, DuesAgreement
from apps.core.context import platform_context, reset_request_actor, set_request_actor, tenant_context
from apps.expenses import services as expenses
from apps.expenses.models import Vendor
from apps.heating import services as heating
from apps.heating.models import HeatingPeriod
from apps.ledger.models import Account
from apps.ledger.services import account_balances
from apps.payments import services as payments
from apps.people.models import Occupancy, Person
from apps.property.models import Block, Unit, UnitType
from apps.tenancy.models import Membership, Organization, Role, Site
from domain.distribution import largest_remainder

ORG_NAME = "Pusula Demo Yönetim"
OTHER_ORG_NAME = "Yelken Demo Yönetim"
MONTHS_BACK = 15
MONTH_NAMES = "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split()
# Ay → soğukluk katsayısı (100 = en soğuk ay); listede olmayan aylarda kalorifer yanmaz.
COLDNESS = {10: 35, 11: 65, 12: 90, 1: 100, 2: 92, 3: 70, 4: 40}
FIRST = (
    "Ada Bora Cem Defne Ece Fırat Gül Hakan İpek Kaan Lale Mert Nil Onur Pelin Rüzgar Selin Tuna Umut Yağmur "
    "Aslı Barış Ceren Deniz Emre Feride Gökhan Hale Işıl Koray"
).split()
LAST = (
    "Akçay Bozkır Ceviz Dağlı Ekinci Fidan Gürpınar Hisar Irmak Karaca Limon Meşeli Narin Orman Pınar "
    "Sarmaşık Toprak Uzunyol Vadi Yaprak"
).split()


@dataclass(frozen=True)
class SiteSpec:
    name: str
    city: str
    district: str
    blocks: tuple[tuple[str, int], ...]
    dues: tuple[int, int]  # 2+1 ve 3+1 aylık aidatı (kuruş)
    fuel_method: str
    debtor_every: int = 14  # her kaç dairede bir birikmiş borçlu
    months: int = MONTHS_BACK


SITES = [
    SiteSpec(
        "Mavi Çınar Evleri",
        "İstanbul",
        "Örnekköy",
        (("A Blok", 12), ("B Blok", 12)),
        (165000, 210000),
        "manual",
        debtor_every=8,
    ),
    SiteSpec(
        "Gökçe Vadi Konutları",
        "Ankara",
        "Deneme Mahallesi",
        (("A Blok", 16), ("B Blok", 16), ("C Blok", 16)),
        (145000, 185000),
        "meter",
        debtor_every=11,
    ),
    SiteSpec(
        "Lavanta Park Sitesi",
        "Eskişehir",
        "Örnek Mahallesi",
        (("1. Blok", 20), ("2. Blok", 20), ("3. Blok", 20)),
        (120000, 150000),
        "area",
        debtor_every=13,
    ),
]
OTHER_SITE = SiteSpec("Kumsal Deneme Evleri", "İzmir", "Örnekli", (("A Blok", 8),), (130000, 160000), "equal", months=4)


def add_months(day: date, n: int) -> date:
    index = day.year * 12 + day.month - 1 + n
    return date(index // 12, index % 12 + 1, 1)


def month_label(day: date) -> str:
    return f"{MONTH_NAMES[day.month - 1]} {day.year}"


@dataclass
class World:
    """Bir sitenin kurulumu boyunca taşınan durum."""

    site: Site
    spec: SiteSpec
    user: object
    rng: random.Random
    today: date
    units: list = field(default_factory=list)
    habits: dict = field(default_factory=dict)
    payers: dict = field(default_factory=dict)
    exempt: set = field(default_factory=set)
    accounts: dict = field(default_factory=dict)
    vendors: dict = field(default_factory=dict)
    meters: dict = field(default_factory=dict)
    events: list = field(default_factory=list)

    @property
    def bank(self):
        return self.accounts["102.01"]

    @property
    def cash(self):
        return self.accounts["100"]

    def at(self, day: date, action, *args) -> None:
        """Olayı sıraya koyar; gelecekteki olaylar hiç gerçekleşmez."""
        if day <= self.today:
            self.events.append((day, len(self.events), action, args))

    def run(self) -> None:
        # Olaylar yeni olay ekleyebilir (borçlandırma → ödeme); hep en eskisi önce işlenir.
        while self.events:
            self.events.sort(key=lambda e: (e[0], e[1]))
            day, _, action, args = self.events.pop(0)
            action(self, day, *args)


# --- yapı ve kişiler ---------------------------------------------------------------------------


def build_structure(w: World, phone_base: int) -> None:
    small = UnitType.objects.create(site=w.site, name="2+1", default_amount=w.spec.dues[0])
    big = UnitType.objects.create(site=w.site, name="3+1", default_amount=w.spec.dues[1])
    total = sum(n for _, n in w.spec.blocks)
    start = w.today - timedelta(days=365 * 4)
    for order, (name, count) in enumerate(w.spec.blocks):
        block = Block.objects.create(site=w.site, name=name, order=order)
        for no in range(1, count + 1):
            is_big = no % 4 in (0, 3)
            w.units.append(
                Unit.objects.create(
                    site=w.site,
                    block=block,
                    number=str(no),
                    floor=(no - 1) // 4,
                    unit_type=big if is_big else small,
                    gross_area=Decimal("128.00") if is_big else Decimal("94.00"),
                    share_numerator=(60 if is_big else 40),
                    share_denominator=total * 50,
                )
            )
    for i, unit in enumerate(w.units):
        rented = i % 5 == 2
        owner = _person(w, phone_base + i)
        Occupancy.objects.create(unit=unit, person=owner, relation="owner", start_date=start, is_liable=not rented)
        payer = owner
        if rented:
            payer = _person(w, phone_base + 500 + i)
            Occupancy.objects.create(
                unit=unit, person=payer, relation="tenant", start_date=add_months(w.today, -w.spec.months - 2)
            )
        w.payers[unit.pk] = payer
        w.habits[unit.pk] = _habit(i, w.spec.debtor_every)
        w.meters[unit.pk] = Decimal(w.rng.randint(1200, 9800))


def _person(w: World, number: int) -> Person:
    first, last = w.rng.choice(FIRST), w.rng.choice(LAST)
    return Person.objects.create(
        first_name=first, last_name=last, phone=f"0555{number:07d}", email=f"sakin{number}@example.test"
    )


def _habit(i: int, debtor_every: int) -> str:
    if i % debtor_every == debtor_every - 1:
        return "debtor"
    return {4: "late", 9: "partial", 13: "late", 16: "advance"}.get(i % 18, "regular")


def add_agreements(w: World) -> None:
    first = add_months(w.today, -w.spec.months)
    units = w.units
    DuesAgreement.objects.create(
        unit=units[0], kind="exempt", valid_from=first, decision_ref="Örnek genel kurul kararı, md. 5 (yönetici)"
    )
    w.exempt.add(units[0].pk)
    if len(units) > 10:
        DuesAgreement.objects.create(
            unit=units[7],
            kind="fixed",
            amount=w.spec.dues[0] // 2,
            valid_from=first,
            decision_ref="Örnek yönetim kararı 2",
        )
        DuesAgreement.objects.create(
            unit=units[10],
            kind="discount",
            discount_percent=Decimal("20"),
            valid_from=first,
            decision_ref="Örnek yönetim kararı 3",
        )


# --- aylık olaylar -----------------------------------------------------------------------------


def charge_dues(w: World, day: date, month: date) -> None:
    batch = ChargeBatch.objects.create(
        site=w.site,
        charge_type=ChargeType.objects.get(site=w.site, name="Aidat"),
        period=month,
        due_date=month.replace(day=10),
        method=ChargeBatch.Method.UNIT_TYPE,
        description=f"{month_label(month)} aidatı",
        created_by=w.user,
    )
    billing.approve(batch, w.user)
    age = _months_between(month, w.today)
    for i, unit in enumerate(w.units):
        habit = w.habits[unit.pk]
        if habit == "regular":
            w.at(month + timedelta(days=w.rng.randint(1, 11)), pay_open, unit, 100)
        elif habit == "late":
            w.at(month + timedelta(days=w.rng.randint(17, 38)), pay_open, unit, 100)
        elif habit == "partial":
            w.at(month + timedelta(days=w.rng.randint(5, 20)), pay_open, unit, 100 if month.month % 6 == 0 else 60)
        elif habit == "advance" and month.month % 3 == 1:
            w.at(month + timedelta(days=w.rng.randint(1, 8)), pay_ahead, unit, 3)
        elif habit == "debtor" and age > 1 + i % 5:  # son birkaç aydır hiç ödemiyor
            w.at(month + timedelta(days=w.rng.randint(12, 30)), pay_open, unit, 100)


def _months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + b.month - a.month


def _pay(w: World, unit, amount: int, day: date) -> None:
    amount = amount // 100 * 100  # tam lira
    if amount <= 0:
        return
    by_cash = w.rng.random() < 0.18
    payments.create_payment(
        w.site,
        unit,
        amount=amount,
        day=day,
        channel="cash" if by_cash else "transfer",
        account=w.cash if by_cash else w.bank,
        payer=w.payers[unit.pk],
        user=w.user,
    )


def pay_open(w: World, day: date, unit, percent: int) -> None:
    debt = sum(c.remaining for c in billing.open_charges(unit))
    _pay(w, unit, -(-debt // 100) * 100 if percent == 100 else debt * percent // 100, day)


def pay_ahead(w: World, day: date, unit, months: int) -> None:
    debt = sum(c.remaining for c in billing.open_charges(unit))
    _pay(w, unit, debt + unit.unit_type.default_amount * (months - 1), day)


def fuel_total(w: World, month: date) -> tuple[Decimal, int]:
    """Ayın toplam tüketimi (m³) ve fatura tutarı (kuruş)."""
    area = sum(u.gross_area for u in w.units)
    m3 = (area * COLDNESS[month.month] * w.rng.randint(94, 106) / Decimal(9000)).quantize(Decimal("0.001"))
    unit_price = 1180 + 45 * _months_between(date(2025, 10, 1), month)  # kuruş/m³
    return m3, int(m3 * max(unit_price, 900))


def charge_fuel(w: World, day: date, month: date) -> None:
    """Yakıt dönemi uygulamanın yakıt servisleriyle açılır, doldurulur ve onaylanır."""
    m3, amount = fuel_total(w, month)
    due = day.replace(day=22)
    period = heating.save_period(
        HeatingPeriod(
            site=w.site,
            period=month,
            due_date=due,
            method=w.spec.fuel_method,
            amount=amount,
            consumption_m3=m3,
            created_by=w.user,
        ),
        user=w.user,
        new_bill={
            "day": day,
            "due_date": due,
            "vendor": w.vendors["gaz"],
            "document_number": f"DG-{month:%Y%m}",
        },
    )
    w.at(due - timedelta(days=1), pay_bills, "gaz")
    is_latest = add_months(month, 1) == w.today.replace(day=1)
    if w.spec.fuel_method == "meter":
        missing = _read_meters(w, period, leave_open=is_latest)
        if missing:  # son dönem taslak kalır: iki dairenin okuması bekleniyor
            return
    elif w.spec.fuel_method == "manual":
        weights = {u.pk: int(u.gross_area * 100) * w.rng.randint(80, 120) for u in w.units}
        amounts = largest_remainder(amount, weights)
        heating.save_rows(period, {pk: {"amount": value} for pk, value in amounts.items()})
    result = heating.distribute(period, with_people=False)
    heating.approve(period, w.user, digest=result.digest)
    after_fuel(w, day)


def _read_meters(w: World, period: HeatingPeriod, *, leave_open: bool) -> bool:
    """Dairelerin sayaç okumaları. Son dönemde iki okuma eksik bırakılır; Ocak'ta biri ortalamayla tamamlanır."""
    cold = COLDNESS[period.period.month]
    values = {}
    for i, unit in enumerate(w.units):
        first = w.meters[unit.pk]
        habit = 75 + (i * 37) % 55  # dairenin alışkanlığı: %75–%129
        used = (unit.gross_area * cold * habit * w.rng.randint(92, 108) / Decimal(9_000_000)).quantize(Decimal("0.1"))
        w.meters[unit.pk] = first + used
        values[unit.pk] = {"first_value": first, "last_value": first + used}
    skipped = [w.units[10], w.units[29 % len(w.units)]] if leave_open else []
    for unit in skipped:
        values[unit.pk]["last_value"] = None
    if period.period.month == 1:
        values[w.units[6].pk] |= {"last_value": None, "resolution": "average"}
    heating.save_rows(period, values)
    return bool(skipped)


def after_fuel(w: World, day: date) -> None:
    for unit in w.units:
        if w.habits[unit.pk] in ("regular", "advance"):
            w.at(day + timedelta(days=w.rng.randint(2, 15)), pay_open, unit, 100)


def bill(w: World, day: date, code: str, vendor: str, text: str, amount: int, days: int) -> None:
    expenses.create_bill(
        w.site,
        day=day,
        category=w.accounts[code],
        amount=amount,
        description=text,
        due_date=day + timedelta(days=days),
        vendor=w.vendors[vendor],
        document_number=f"{vendor[:2].upper()}-{day:%Y%m%d}",
        user=w.user,
    )


def pay_bills(w: World, day: date, vendor: str) -> None:
    for b in expenses.open_bills(w.site).filter(vendor=w.vendors[vendor], date__lte=day):
        expenses.pay_bill(b, day=day, paid_from=w.bank, amount=b.remaining, user=w.user)


def spend(w: World, day: date, code: str, text: str, amount: int, vendor: str | None = None):
    return expenses.create_expense(
        w.site,
        day=day,
        category=w.accounts[code],
        paid_from=w.bank,
        amount=amount,
        description=text,
        vendor=w.vendors[vendor] if vendor else None,
        user=w.user,
    )


def refresh_statistics(w: World, day: date) -> None:
    """Tek işlemde büyüyen tablolarda sorgu planı eskimesin; kurulum belirgin biçimde hızlanır."""
    with connection.cursor() as cur:
        cur.execute(
            "ANALYZE billing_charge, billing_chargebatch, payments_payment, payments_allocation, "
            "ledger_journalentry, ledger_journalline"
        )


def plan_month(w: World, month: date, monthly_income: int) -> None:
    """Ayın gider planı: tutarlar aylık aidat toplamının payı olarak belirlenir, bütçe açık vermez."""

    def part(per_mille: int) -> int:
        return monthly_income * per_mille * w.rng.randint(93, 107) // 100000 // 100 * 100

    name = month_label(month)
    w.at(month, charge_dues, month)
    if month.month in COLDNESS:
        w.at(add_months(month, 1) + timedelta(days=w.rng.randint(4, 6)), charge_fuel, month)
    w.at(month + timedelta(days=7), bill, "770.01", "elektrik", f"{name} ortak alan elektriği", part(110), 12)
    w.at(month + timedelta(days=9), bill, "770.02", "su", f"{name} ortak alan suyu", part(45), 14)
    w.at(month + timedelta(days=17), pay_bills, "elektrik")
    if _months_between(month, w.today) != 0:  # içinde bulunulan ayın su faturası bekliyor
        w.at(month + timedelta(days=21), pay_bills, "su")
    w.at(month + timedelta(days=14), spend, "770.04", f"{name} temizlik hizmeti", part(210), "temizlik")
    w.at(month + timedelta(days=15), spend, "770.07", f"{name} görevli ücreti", part(270))
    w.at(month + timedelta(days=16), spend, "770.12", f"{name} yönetim ücreti", part(90))
    w.at(month + timedelta(days=19), spend, "770.06", f"{name} asansör bakımı", part(60), "asansor")
    if month.month % 4 == 1:
        w.at(month + timedelta(days=20), spend, "770.05", "Hidrofor ve tesisat onarımı", part(85))
    if month.month % 5 == 0:
        w.at(month + timedelta(days=22), spend, "770.11", "Bahçe bakımı", part(50))
    w.at(month + timedelta(days=24), deposit_cash)
    w.at(month + timedelta(days=25), refresh_statistics)


def deposit_cash(w: World, day: date) -> None:
    amount = account_balances(w.site, until=day).get(w.cash.pk, 0) * 8 // 10 // 10000 * 10000
    if amount > 0:
        expenses.create_transfer(
            w.site,
            day=day,
            from_account=w.cash,
            to_account=w.bank,
            amount=amount,
            user=w.user,
            description="Kasadaki nakit bankaya yatırıldı",
        )


def mistakes(w: World, day: date) -> None:
    """Gerçek hayattaki gibi birkaç yanlış kayıt ve ters kaydı."""
    unit = w.units[3]
    wrong = payments.create_payment(
        w.site,
        unit,
        amount=100000,
        day=day,
        channel="transfer",
        account=w.bank,
        payer=w.payers[unit.pk],
        user=w.user,
    )
    payments.cancel_payment(wrong, w.user, "Yanlış daireye girildi", day=day + timedelta(days=1))
    expense = spend(w, day, "770.10", "Temizlik malzemesi (mükerrer)", 185000)
    expenses.cancel_expense(expense, w.user, "Aynı fiş iki kez girildi", day=day + timedelta(days=1))
    batch = ChargeBatch.objects.create(
        site=w.site,
        charge_type=ChargeType.objects.get(site=w.site, name="Özel toplama"),
        period=day.replace(day=1),
        due_date=day + timedelta(days=30),
        method=ChargeBatch.Method.EQUAL,
        amount=1200000,
        description="Kamera sistemi katkı payı",
        created_by=w.user,
    )
    batch = billing.approve(batch, w.user)
    billing.cancel(batch, w.user, "Karar ertelendi", day=day + timedelta(days=2))


def build_site(spec: SiteSpec, user, *, today: date, seed: int, phone_base: int) -> Site:
    site = Site.objects.create(name=spec.name, city=spec.city, district=spec.district, address="Örnek Cad. No 1")
    billing.setup_site(site)
    w = World(site=site, spec=spec, user=user, rng=random.Random(seed), today=today)  # noqa: S311
    w.accounts = {a.code: a for a in Account.objects.filter(site=site)}
    for key, name in (
        ("gaz", "Örnek Doğalgaz Dağıtım"),
        ("elektrik", "Örnek Elektrik Perakende"),
        ("su", "Örnek Su İdaresi"),
        ("temizlik", "Pırıl Örnek Temizlik"),
        ("asansor", "Örnek Asansör Bakım"),
        ("sigorta", "Örnek Sigorta"),
    ):
        w.vendors[key] = Vendor.objects.create(site=site, name=name)
    build_structure(w, phone_base)
    add_agreements(w)
    first = add_months(today, -spec.months)
    opening.post_opening(
        site,
        day=first,
        debts=[opening.OpeningDebt(u, add_months(first, -1), spec.dues[0]) for u in w.units[5:8]],
        advances=[opening.OpeningAdvance(w.units[2], 40000)],
        user=user,
    )
    income = sum(u.unit_type.default_amount for u in w.units)
    for n in range(spec.months + 1):
        plan_month(w, add_months(first, n), income)
    if spec.months > 5:
        w.at(add_months(today, -4) + timedelta(days=11), mistakes)
        w.at(today - timedelta(days=3), bill, "770.08", "sigorta", "Bina sigortası yenileme", income // 12, 8)
    w.run()
    if sum(account_balances(site).values()) != 0:
        raise CommandError(f"{site.name}: mizan dengede değil")
    return site


# --- kullanıcılar ------------------------------------------------------------------------------


def make_login(email: str, name: str, org: Organization, role: str, site: Site | None = None) -> dict:
    from django_otp.plugins.otp_totp.models import TOTPDevice
    from django_otp.util import random_hex

    password = secrets.token_urlsafe(12)
    user = get_user_model().objects.create_user(email, password, full_name=name)
    device = TOTPDevice.objects.create(user=user, name="Demo", key=random_hex(), confirmed=True)
    Membership.objects.create(user=user, organization=org, role=role, site=site)
    return {"user": user, "password": password, "device": device, "role": Role(role).label, "org": org.name}


def credentials_text(logins: list[dict], resident_phone: str) -> str:
    import base64

    lines = [
        "# Demo girişleri",
        "",
        "Yalnızca `site_yonetim_demo` veritabanı içindir; her kurulumda yeniden üretilir. Depoya girmez.",
        "",
        "Giriş: http://127.0.0.1:8002/giris/ · Kod anahtarını doğrulama uygulamasına elle ekleyin (zamana dayalı).",
        "",
    ]
    for item in logins:
        secret = base64.b32encode(item["device"].bin_key).decode()
        lines += [
            f"## {item['role']} · {item['org']}",
            f"- E-posta: `{item['user'].email}`",
            f"- Şifre: `{item['password']}`",
            f"- Doğrulama kodu anahtarı: `{secret}`",
            "",
        ]
    lines += [
        "## Sakin portalı",
        "- http://127.0.0.1:8002/sakin/giris/",
        f"- Telefon: `{resident_phone}` (SMS kodu demo sunucusunun çıktısına yazılır)",
        "",
    ]
    return "\n".join(lines)


class Command(BaseCommand):
    help = "Gösterim için üç siteli, 15 aylık sentetik veri kurar (yalnızca demo veritabanında)."

    def add_arguments(self, parser):
        parser.add_argument("--credentials", default="docs/DEMO-GIRIS.md", help="Yalnızca docs/ altında olabilir")
        parser.add_argument("--seed", type=int, default=2026)

    def handle(self, *args, **opts):
        name = connection.settings_dict["NAME"]
        extra = {"site_yonetim_demo_masaustu", "site_yonetim_demo_gece"}  # scripts/demo.sh ile aynı liste
        if not (name.endswith("_demo") or name in extra or name.startswith("test_")):
            raise CommandError(f"'{name}' demo veritabanı değil. Komutu scripts/demo.sh ile çalıştırın.")
        target = (Path(settings.BASE_DIR) / opts["credentials"]).resolve()
        if not target.is_relative_to(Path(settings.BASE_DIR) / "docs"):
            raise CommandError("Giriş bilgileri yalnızca docs/ klasörüne yazılabilir (depoya girmez).")
        today = timezone.localdate()
        with platform_context(), transaction.atomic():
            if Organization.objects.filter(name__in=[ORG_NAME, OTHER_ORG_NAME]).exists():
                raise CommandError("Demo zaten kurulu. Baştan kurmak için scripts/demo-reset.sh çalıştırın.")
            org = Organization.objects.create(name=ORG_NAME, kind=Organization.Kind.MANAGEMENT_COMPANY)
            other = Organization.objects.create(name=OTHER_ORG_NAME)
            logins = [
                make_login("yonetici@example.test", "Demo Yönetici", org, Role.ORG_ADMIN),
                make_login("muhasebe@example.test", "Demo Muhasebe", org, Role.ACCOUNTANT),
                make_login("denetci@example.test", "Demo Denetçi", org, Role.AUDITOR),
                make_login("diger@example.test", "Diğer Yönetici", other, Role.ORG_ADMIN),
            ]
        sites = []
        for o, specs, login in ((org, SITES, logins[0]), (other, [OTHER_SITE], logins[3])):
            tokens = set_request_actor(login["user"].pk, None)
            try:
                with tenant_context(o.pk), transaction.atomic():
                    for spec in specs:
                        n = len(sites)
                        sites.append(
                            build_site(
                                spec, login["user"], today=today, seed=opts["seed"] + n, phone_base=1000 * (n + 1)
                            )
                        )
                        self.stdout.write(f"{spec.name}: hazır, mizan dengede")
            finally:
                reset_request_actor(tokens)
        with tenant_context(org.pk):
            logins.append(make_login("site@example.test", "Demo Site Yöneticisi", org, Role.SITE_ADMIN, sites[0]))
            logins.append(make_login("saha@example.test", "Demo Saha Görevlisi", org, Role.FIELD_STAFF, sites[0]))
            phone = Occupancy.objects.filter(unit__site=sites[1], relation="tenant").order_by("pk")[0].person.phone
        target.parent.mkdir(exist_ok=True)
        target.write_text(credentials_text(logins, phone), encoding="utf-8")
        target.chmod(0o600)
        self.stdout.write(self.style.SUCCESS(f"Demo kuruldu. Giriş bilgileri: {opts['credentials']}"))
