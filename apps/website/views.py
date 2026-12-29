"""Herkese açık tanıtım sayfaları. Buradaki her cümle uygulamada bugün çalışan bir şeyi anlatır."""

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.views.decorators.cache import never_cache

from apps.residents.services import SESSION_KEY as RESIDENT_SESSION

PAGES = ("home", "website:features", "website:packages", "website:faq", "website:contact")


def _bells() -> list[dict]:
    """Ana sayfadaki örnek zil panosu: 24 daire, uydurma tutarlar."""
    debts = {
        22: ("debt", "2.100,00 ₺", "Kasım aidatı. Son ödeme günü 12 gün önceydi."),
        17: ("debt", "3.577,40 ₺", "Kasım aidatı ve yakıt. Son ödeme günü 7 gün önceydi."),
        11: ("late", "8.400,00 ₺", "Ağustostan beri dört aidat. En eskisi 110 gün gecikti."),
        6: ("debt", "1.477,30 ₺", "Kasım yakıtı. Son ödeme günü 7 gün önceydi."),
    }
    paid = ("", "Borcu yok", "Kasım aidatı ödendi, makbuzu kesildi.")
    keys = ("no", "status", "amount", "note")
    return [dict(zip(keys, (no, *debts.get(no, paid)), strict=True)) for no in range(24, 0, -1)]


def _page(request, name: str, **ctx):
    ctx |= {
        "signup_open": settings.SIGNUP_OPEN,
        # Sakin girişi telefon koduyla olur; canlıda SMS bağlı değilse sayfalar sakin ekranını anlatmaz.
        "resident_login": not settings.SMS_BACKEND.endswith("DisabledBackend"),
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
        response = _page(request, "home", bells=_bells(), first=11)
    patch_vary_headers(response, ["Cookie", "User-Agent"])
    return response


def features(request):
    return _page(request, "features")


def packages(request):
    return _page(request, "packages")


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
