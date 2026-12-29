"""Tanıtım sitesi: herkese açık sayfalar, kök adresin yönlendirmesi, vaat edilmeyenler."""

import re

import pytest
from django.contrib.staticfiles import finders
from django.urls import reverse

from apps.website import pricing

from .conftest import panel_client

PAGES = ["home", "website:features", "website:packages", "website:faq", "website:contact"]
DASHBOARD = reverse("tenancy:dashboard")


@pytest.mark.django_db
@pytest.mark.parametrize("name", PAGES)
def test_public_page_has_title_description_and_share_image(client, name):
    response = client.get(reverse(name))
    page = response.content.decode()
    assert response.status_code == 200
    assert page.count("<h1") == 1 and "noindex" not in page
    assert re.search(r'<meta name="description" content="[^"]{50,}">', page)
    assert f'<link rel="canonical" href="http://testserver{reverse(name)}">' in page
    assert 'property="og:image" content="http://testserver/static/img/site/paylasim.png"' in page
    # Dış kütüphane ve CDN yok: betik, biçem ve görseller kendi sunucumuzdan gelir.
    sources = re.findall(
        r'(?:<script|<link rel="(?:stylesheet|preload)"|<img|<source)[^>]*?(?:src|href|srcset)="([^"]+)"', page
    )
    assert sources and all(url.startswith("/static/") for url in sources)
    for url in sources:
        assert finders.find(url.removeprefix("/static/").split("?")[0]), url
    assert not re.search(r'\s(?:width|height)="\d+[.,]', page)  # 1.400 gibi biçimlenmiş sayı görseli bozar


@pytest.mark.django_db
def test_root_sends_signed_in_people_to_their_own_screen(client, admin_a, org_a):
    assert client.get("/").status_code == 200
    assert panel_client(client, admin_a, org_a).get("/").url == DASHBOARD


@pytest.mark.django_db
def test_root_sends_resident_to_resident_screen(client):
    session = client.session
    session["resident"] = {"account": 1, "phone": "05550000000", "org": None}
    session.save()
    assert client.get("/").url == reverse("residents:home")


@pytest.mark.django_db
def test_desktop_app_never_sees_the_website(client):
    """Masaüstü uygulaması kök adresi açar; tanıtım yerine giriş ekranına gitmeli."""
    agent = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Zilhane/1.0 Chrome/140.0 Electron/38.0 Safari/537.36"
    response = client.get("/", headers={"user-agent": agent})
    assert response.status_code == 302 and response.url == DASHBOARD
    assert "User-Agent" in response.headers["Vary"]


@pytest.mark.django_db
def test_resident_screen_is_not_promised_without_sms(client, settings):
    """SMS bağlı değilse sakin giremez; sayfalar sakin ekranını anlatmamalı."""
    pages = [reverse(name) for name in PAGES]
    assert "Sakin ekranı" in client.get(reverse("website:features")).content.decode()
    settings.SMS_BACKEND = "apps.comms.sms.DisabledBackend"
    for url in pages:
        text = client.get(url).content.decode()
        assert "Sakin ekranı" not in text and "Sakin girişi" not in text and "Sakinler ne görür" not in text


@pytest.mark.django_db
def test_closed_signup_offers_contact_instead(client, settings):
    settings.SIGNUP_OPEN = False
    page = client.get("/").content.decode()
    assert reverse("signup") not in page and "İletişime geç" in page


@pytest.mark.django_db
def test_nothing_is_promised_for_later(client):
    for name in PAGES:
        assert "akında" not in client.get(reverse(name)).content.decode()


@pytest.mark.parametrize(
    ("units", "company", "plan", "monthly"),
    [
        (1, False, "Apartman", 299_00),
        (30, False, "Apartman", 299_00),
        (31, False, "Site", 372_00),
        (100, False, "Site", 1_200_00),
        (100, True, "Yönetim firması", 1_490_00),  # en az tutar
        (300, True, "Yönetim firması", 2_700_00),
    ],
)
def test_price_depends_only_on_unit_count(units, company, plan, monthly):
    found, amount = pricing.quote(units, company=company)
    assert (found.name, amount) == (plan, monthly)


def test_growing_never_makes_the_bill_smaller():
    amounts = [pricing.quote(n)[1] for n in range(1, 500)]
    assert amounts == sorted(amounts)
    assert pricing.lira(1_490_00) == "1.490 ₺" and pricing.lira(12_50) == "12,50 ₺"


@pytest.mark.django_db
def test_prices_on_pages_come_from_one_place(client):
    for name in ("home", "website:packages"):
        page = client.get(reverse(name)).content.decode()
        for text in ("299 ₺", "12 ₺", "9 ₺", "1.490 ₺", "KDV dahil"):
            assert text in page, (name, text)
    response = client.get(reverse("website:packages"))
    assert response.context["example"]["monthly"] == "576 ₺" and response.context["example"]["yearly"] == "5.760 ₺"


@pytest.mark.django_db
def test_example_building_matches_its_total(client):
    page = client.get("/").content.decode()
    assert 'data-dues="2100"' in page  # 2.100 yazılırsa tarayıcı 2,1 okur
    lit = page.count('class="win on"')
    assert lit == 21 and pricing.lira(lit * 2_100_00) in page


@pytest.mark.django_db
def test_contact_details_come_from_settings(client, settings):
    url = reverse("website:contact")
    assert "[E-posta adresi eklenecek]" in client.get(url).content.decode()
    settings.CONTACT_EMAIL = "merhaba@example.test"
    assert 'href="mailto:merhaba@example.test"' in client.get(url).content.decode()


@pytest.mark.django_db
def test_robots_and_sitemap(client):
    robots = client.get("/robots.txt").content.decode()
    assert "Disallow: /panel/" in robots and "Sitemap: http://testserver/sitemap.xml" in robots
    sitemap = client.get("/sitemap.xml").content.decode()
    assert sitemap.count("<loc>") == len(PAGES) and "/panel/" not in sitemap
