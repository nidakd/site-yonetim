from django.conf import settings
from django.shortcuts import render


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
