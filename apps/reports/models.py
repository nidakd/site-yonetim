from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.tenancy.models import Site, TenantModel


class MonthClose(TenantModel):
    """Kapatılan ayın raporları, kapatıldığı günkü haliyle. Kişi adı ve daire numarası içermez.

    Kayıt veritabanında değiştirilemez ve silinemez (bkz. migration 0002)."""

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="month_closes")
    month = models.DateField("ay")  # ayın ilk günü
    data = models.JSONField("raporlar")
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        verbose_name = "kapatılan ay"
        verbose_name_plural = "kapatılan aylar"
        ordering = ["-month"]
        constraints = [
            models.UniqueConstraint(fields=["site", "month"], name="month_close_unique"),
            models.CheckConstraint(condition=Q(month__day=1), name="month_close_first_day"),
        ]
