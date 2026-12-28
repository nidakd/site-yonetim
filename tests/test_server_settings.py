"""Canlı sunucu hazırlığı: gerçek istemci adresi, durum denetimi, zorunlu ayarlar, uyarı e-postası."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.urls import reverse

from apps.core.middleware import client_ip

ROOT = Path(__file__).resolve().parent.parent
PROD_ENV = {
    "DJANGO_SETTINGS_MODULE": "config.settings.prod",
    "SECRET_KEY": "test-icin-uzun-ve-rastgele-gorunen-bir-anahtar-0123456789-abcdefghij",
    "ALLOWED_HOSTS": "panel.example.com",
    "DATABASE_URL": "postgres://yok@localhost/yok",
    "REDIS_URL": "redis://localhost:6379/0",
}


def ip(rf, remote, forwarded=None):
    headers = {} if forwarded is None else {"HTTP_X_FORWARDED_FOR": forwarded}
    return client_ip(rf.get("/", REMOTE_ADDR=remote, **headers))


def test_forwarded_header_is_ignored_without_trusted_proxy(rf, settings):
    settings.TRUSTED_PROXIES = []
    assert ip(rf, "127.0.0.1", "203.0.113.9") == "127.0.0.1"


@pytest.mark.parametrize(
    ("remote", "forwarded", "expected"),
    [
        ("127.0.0.1", "203.0.113.9", "203.0.113.9"),
        ("::ffff:127.0.0.1", "203.0.113.9", "203.0.113.9"),
        ("127.0.0.1", "1.2.3.4, 203.0.113.9", "203.0.113.9"),  # soldaki uydurma adres sayılmaz
        ("127.0.0.1", "203.0.113.9, 10.0.0.5", "203.0.113.9"),  # iki vekil
        ("127.0.0.1", "1.2.3.4, bozuk", "127.0.0.1"),
        ("127.0.0.1", None, "127.0.0.1"),
        ("127.0.0.1", "2001:db8::1", "2001:db8::1"),
        ("198.51.100.7", "1.2.3.4", "198.51.100.7"),  # vekilden gelmeyen istek başlıkla kandıramaz
    ],
)
def test_client_ip_behind_trusted_proxy(rf, settings, remote, forwarded, expected):
    settings.TRUSTED_PROXIES = ["127.0.0.1", "10.0.0.0/8"]
    assert ip(rf, remote, forwarded) == expected


@pytest.mark.django_db
def test_health_ok(client):
    response = client.get(reverse("health"))
    assert (response.status_code, response.content) == (200, b"tamam")


@pytest.mark.django_db
def test_health_reports_failure_without_details(client, monkeypatch):
    def broken(*args, **kwargs):
        raise ConnectionError("gizli-sunucu-adresi")

    monkeypatch.setattr(cache, "set", broken)
    response = client.get(reverse("health"))
    assert response.status_code == 503
    assert b"gizli" not in response.content


def check_prod(**changes):
    env = {**os.environ, **PROD_ENV, **changes}
    return subprocess.run([sys.executable, "manage.py", "check"], cwd=ROOT, env=env, capture_output=True, text=True)


def test_production_settings_load():
    result = check_prod()
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", ["SECRET_KEY", "ALLOWED_HOSTS", "DATABASE_URL", "REDIS_URL"])
def test_production_refuses_missing_setting(name):
    result = check_prod(**{name: ""})
    assert result.returncode != 0
    assert name in result.stderr


def test_ops_alert(settings):
    settings.OPS_ALERT_EMAIL = ["sorumlu@example.test"]
    call_command("ops_alert", "Gece yedeği alınamadı")
    assert mail.outbox[0].to == ["sorumlu@example.test"]
    settings.OPS_ALERT_EMAIL = []
    with pytest.raises(CommandError):
        call_command("ops_alert", "x")
