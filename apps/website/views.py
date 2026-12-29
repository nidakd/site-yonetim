"""Herkese açık tanıtım sayfaları. Metinler `content.py`, fiyatlar `pricing.py` içinde."""

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.views.decorators.cache import never_cache

from apps.residents.services import SESSION_KEY as RESIDENT_SESSION

from . import pricing
from .content import FAQ, FEATURES, TOUR, visible
from .pricing import lira

PAGES = ("home", "website:features", "website:packages", "website:faq", "website:contact")


DUES = 2_100_00
# Ana sayfadaki örnek apartman: her dairenin aidatı ayın kaçında ödendi (0: ödenmedi). Uydurma veridir.
PAID_ON = [3, 9, 0, 1, 5, 12, 2, 8, 10, 0, 4, 15, 6, 1, 11, 7, 18, 3, 22, 9, 2, 0, 13, 5]


def _building() -> dict:
    flats = [{"no": no, "day": day} for no, day in enumerate(PAID_ON, 1)]
    paid = sum(1 for f in flats if f["day"])
    return {
        "floors": [flats[i : i + 4] for i in range(20, -1, -4)],  # en üst kat önce
        "count": len(flats),
        "paid": paid,
        "percent": round(100 * paid / len(flats)),
        "dues": DUES // 100,
        "total": lira(paid * DUES),
    }


def _page(request, name: str, **ctx):
    # Sakin girişi telefon koduyla olur; canlıda SMS bağlı değilse sayfalar sakin ekranını anlatmaz.
    resident_login = not settings.SMS_BACKEND.endswith("DisabledBackend")
    ctx |= {
        "signup_open": settings.SIGNUP_OPEN,
        "resident_login": resident_login,
        "features": visible(FEATURES, resident_login=resident_login),
        "faq": visible(FAQ, resident_login=resident_login),
        "home_faq": [f for f in FAQ if f.get("home")],
        "price_faq": [f for f in FAQ if f.get("price")],
        "trial_days": pricing.TRIAL_DAYS,
        "canonical": request.build_absolute_uri(request.path),
        "share_image": request.build_absolute_uri(f"{settings.STATIC_URL}img/site/paylasim.png"),
    }
    return render(request, f"website/{name}.html", ctx)


@never_cache
def home(request):
    """Ziyaretçi tanıtımı, giriş yapmış kişi kendi ekranını görür.

    Masaüstü uygulaması yalnızca kök adresi açar; orada tanıtım değil giriş ekranı gelmelidir.
    """
    if request.user.is_authenticated or "Electron/" in request.headers.get("User-Agent", ""):
        response = redirect("tenancy:dashboard")
    elif request.session.get(RESIDENT_SESSION):
        response = redirect("residents:home")
    else:
        response = _page(request, "home", building=_building(), plans=_plans(), tour=TOUR)
    patch_vary_headers(response, ["Cookie", "User-Agent"])
    return response


def _plans() -> list[dict]:
    """Fiyat kartları: tutar, birim ve örnek hesap."""
    apartment, site, company = pricing.PLANS
    return [
        {
            "plan": apartment,
            "price": lira(apartment.minimum),
            "unit": "ayda",
            "note": f"{pricing.APARTMENT_MAX} daireye kadar tek fiyat",
            "points": ["Tek bina, en çok 30 daire", "Bütün özellikler açık", "Excel'den kurulum"],
        },
        {
            "plan": site,
            "price": lira(site.per_unit),
            "unit": "daire başına, ayda",
            "note": f"60 daire: ayda {lira(site.monthly(60))}",
            "points": ["Blok sayısı sınırsız", "Bütün özellikler açık", "Muhasebeci, denetçi ve görevli hesapları"],
            "featured": True,
        },
        {
            "plan": company,
            "price": lira(company.per_unit),
            "unit": "daire başına, ayda",
            "note": f"Bütün siteler toplanır, en az {lira(company.minimum)}",
            "points": ["Bütün siteler tek hesapta", "Bütün özellikler açık", "Çalışana yalnızca kendi sitesi"],
        },
    ]


def features(request):
    return _page(request, "features")


def packages(request):
    units = 48
    plan, monthly = pricing.quote(units)
    return _page(
        request,
        "packages",
        plans=_plans(),
        calculator=pricing.calculator(),
        example={
            "units": units,
            "plan": plan.name,
            "monthly": lira(monthly),
            "yearly": lira(monthly * pricing.YEARLY_MONTHS),
        },
    )


def faq(request):
    return _page(request, "faq")


def contact(request):
    return _page(request, "contact", email=settings.CONTACT_EMAIL, phone=settings.CONTACT_PHONE)


def robots(request):
    lines = [
        "User-agent: *",
        *(f"Disallow: /{path}/" for path in ("panel", "sakin", "davet", "sifre", "hesap")),
        f"Sitemap: {request.build_absolute_uri(reverse('website:sitemap'))}",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


def sitemap(request):
    urls = "".join(f"<url><loc>{request.build_absolute_uri(reverse(name))}</loc></url>" for name in PAGES)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    )
    return HttpResponse(xml, content_type="application/xml")
