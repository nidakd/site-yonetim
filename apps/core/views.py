import logging

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache

logger = logging.getLogger(__name__)


def _https(url: str) -> str:
    return url if url.startswith("https://") else ""


def download(request):
    """Masaüstü uygulamasını indirme sayfası; giriş gerektirmez."""
    return render(
        request,
        "core/download.html",
        {
            "mac_arm": _https(settings.DESKTOP_MAC_ARM_URL),
            "mac_intel": _https(settings.DESKTOP_MAC_INTEL_URL),
            "windows": _https(settings.DESKTOP_WINDOWS_URL),
        },
    )


def forbidden(request, exception=None):
    return render(request, "errors/403.html", status=403)


def not_found(request, exception=None):
    return render(request, "errors/404.html", status=404)


@never_cache
def health(request):
    """Sunucu izleme için: veritabanı ve önbellek çalışıyor mu? Ayrıntı yalnızca günlüğe yazılır."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        cache.set("saglik", 1, 10)
        ok = cache.get("saglik") == 1
    except Exception:  # noqa: BLE001 - hangi hata olursa olsun yanıt "çalışmıyor" olmalı
        logger.exception("Durum denetimi başarısız")
        ok = False
    return HttpResponse("tamam" if ok else "sorun var", status=200 if ok else 503, content_type="text/plain")
