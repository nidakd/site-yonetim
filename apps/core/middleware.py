import ipaddress

from django.conf import settings

from .context import reset_request_actor, set_request_actor


def _parse(value: str):
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def _trusted(ip) -> bool:
    return any(ip in ipaddress.ip_network(net) for net in settings.TRUSTED_PROXIES)


def client_ip(request) -> str | None:
    """İsteği yapanın adresi; giriş ve kayıt sınırları ile denetim izi bunu kullanır.

    X-Forwarded-For başlığını herkes uydurabilir. Bu yüzden yalnızca bağlantı güvenilen vekilden
    geliyorsa okunur ve sağdan sola gidilir: vekillerin eklemediği ilk adres gerçek adrestir.
    """
    remote = request.META.get("REMOTE_ADDR")
    ip = _parse(remote or "")
    if ip is None or not _trusted(ip):
        return remote
    for value in reversed(request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")):
        forwarded = _parse(value)
        if forwarded is None:  # boş ya da bozuk başlık: ötesine güvenilmez
            break
        ip = forwarded
        if not _trusted(ip):
            break
    return str(ip)


class RequestContextMiddleware:
    """İşlemi yapan kullanıcı ve IP'yi denetim izi için bağlama koyar."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        tokens = set_request_actor(user.pk if user and user.is_authenticated else None, client_ip(request))
        try:
            return self.get_response(request)
        finally:
            reset_request_actor(tokens)
