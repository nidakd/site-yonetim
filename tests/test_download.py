"""Masaüstü uygulamasını indirme sayfası."""

from django.urls import reverse

URL = reverse("download")


def test_without_addresses_page_says_soon(client):
    page = client.get(URL).content.decode()
    assert page.count("Yakında") == 2
    assert "için indir" not in page


def test_buttons_use_configured_https_addresses(client, settings):
    settings.DESKTOP_MAC_ARM_URL = "https://example.com/mac.dmg"
    settings.DESKTOP_WINDOWS_URL = "http://example.com/windows.exe"  # güvensiz adres düğme olmaz
    page = client.get(URL).content.decode()
    assert 'href="https://example.com/mac.dmg"' in page
    assert "windows.exe" not in page and page.count("Yakında") == 1
