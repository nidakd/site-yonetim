from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Sunucu işlerinden sorumlu kişiye uyarı e-postası gönderir (ör. gece yedeği alınamadı)."

    def add_arguments(self, parser):
        parser.add_argument("message")

    def handle(self, *args, message, **options):
        if not settings.OPS_ALERT_EMAIL:
            raise CommandError("OPS_ALERT_EMAIL ayarlı değil; uyarı gönderilemedi.")
        send_mail(f"Site Yönetim uyarısı: {message}", message, None, settings.OPS_ALERT_EMAIL)
