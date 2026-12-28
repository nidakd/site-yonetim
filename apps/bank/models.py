import secrets

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.ledger.models import Account, JournalEntry
from apps.property.models import Unit
from apps.tenancy.models import Site, TenantModel


def new_salt() -> str:
    return secrets.token_hex(16)


class BankProfile(TenantModel):
    """Bir banka hesabının ekstre ayarı: elle seçilmiş sütunlar ve tekrar izinin tuzu."""

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="bank_profiles")
    account = models.OneToOneField(Account, on_delete=models.PROTECT, related_name="bank_profile")
    columns = models.JSONField("sütunlar", default=dict, blank=True)
    salt = models.CharField(max_length=32, default=new_salt, editable=False)

    class Meta:
        verbose_name = "banka hesabı ayarı"
        verbose_name_plural = "banka hesabı ayarları"


class StatementUpload(TenantModel):
    """Yüklenen ekstre. Dosya saklanmaz; `grid` yalnızca sütunlar elle seçilene kadar tutulur."""

    class Status(models.TextChoices):
        COLUMNS = "columns", "Sütunlar seçilecek"
        READY = "ready", "Okundu"

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="statement_uploads")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", verbose_name="banka hesabı")
    status = models.CharField(max_length=10, choices=Status.choices)
    file_name = models.CharField("dosya", max_length=200)
    grid = models.JSONField(default=list, blank=True)
    first_day = models.DateField(null=True, blank=True)
    last_day = models.DateField(null=True, blank=True)
    line_count = models.PositiveIntegerField("satır", default=0)
    new_count = models.PositiveIntegerField("yeni satır", default=0)
    closing_balance = models.BigIntegerField("ekstre bakiyesi", null=True, blank=True)
    closing_day = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        verbose_name = "banka ekstresi"
        verbose_name_plural = "banka ekstreleri"
        ordering = ["-created_at", "-id"]


class StatementLine(TenantModel):
    """Bankadaki tek hareket. Sonuçlanınca açıklaması silinir; aynı hareketin ikinci kez yüklenmesini `fingerprint`
    engeller. Kaydedilen ya da eşleşen hareket, defter kaydına (`entry`) bağlıdır."""

    class Status(models.TextChoices):
        OPEN = "open", "Bekliyor"
        PAID = "paid", "Tahsilat yazıldı"
        RECORDED = "recorded", "Zaten girilmiş"
        SKIPPED = "skipped", "Geçildi"

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="statement_lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    upload = models.ForeignKey(StatementUpload, on_delete=models.PROTECT, related_name="lines")
    day = models.DateField("tarih")
    amount = models.BigIntegerField("tutar")  # gelen artı, giden eksi
    text = models.CharField("açıklama", max_length=500, blank=True)
    reference = models.CharField("dekont no", max_length=120, blank=True)
    fingerprint = models.CharField(max_length=64, editable=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    manual = models.BooleanField(default=False)  # kullanıcı öneriyi reddetti; otomatik gruplara girmez
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    settled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "ekstre satırı"
        verbose_name_plural = "ekstre satırları"
        ordering = ["day", "id"]
        indexes = [models.Index(fields=["account", "status", "day"])]
        constraints = [
            models.UniqueConstraint(fields=["account", "fingerprint"], name="statement_line_unique"),
            # Bir defter kaydı aynı hesapta yalnızca tek banka hareketini karşılar.
            models.UniqueConstraint(fields=["account", "entry"], name="statement_line_unique_entry"),
            models.CheckConstraint(condition=~Q(amount=0), name="statement_line_amount"),
            models.CheckConstraint(
                condition=Q(status__in=["open", "skipped"], entry__isnull=True)
                | Q(status__in=["paid", "recorded"], entry__isnull=False),
                name="statement_line_entry",
            ),
        ]


class SenderRule(TenantModel):
    """ "Bu gönderen bu daire": kullanıcının elle seçtiği eşleşmeden öğrenilir, silinebilir."""

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="sender_rules")
    words = models.CharField("gönderen", max_length=200)
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="+")

    class Meta:
        verbose_name = "bilinen gönderen"
        verbose_name_plural = "bilinen gönderenler"
        ordering = ["words"]
        constraints = [models.UniqueConstraint(fields=["site", "words", "unit"], name="sender_rule_unique")]
