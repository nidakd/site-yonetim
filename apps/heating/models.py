from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from apps.billing.models import ChargeBatch, ChargeType
from apps.expenses.models import Bill
from apps.ledger.models import Account
from apps.property.models import Block, Unit
from apps.tenancy.models import Site, TenantModel
from domain.heating import DEFAULT_FIXED_PERCENT


class HeatingSettings(TenantModel):
    """Sitenin yakıt ayarları. Hesap ve borç türü boşsa hazır plandaki karşılıkları kullanılır."""

    MONTHS = [
        (i + 1, name)
        for i, name in enumerate("Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split())
    ]

    site = models.OneToOneField(Site, on_delete=models.CASCADE, related_name="heating_settings")
    fixed_percent = models.PositiveSmallIntegerField(
        "alana göre paylaşılan oran (%)",
        default=DEFAULT_FIXED_PERCENT,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Kalanı tüketime göre paylaşılır. Merkezi ısıtmada yönetmelik oranı %30'dur.",
    )
    season_month = models.PositiveSmallIntegerField("sezonun ilk ayı", choices=MONTHS, default=10)
    charge_type = models.ForeignKey(
        ChargeType, on_delete=models.PROTECT, null=True, blank=True, related_name="+", verbose_name="borç türü"
    )
    expense_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, null=True, blank=True, related_name="+", verbose_name="gider kalemi"
    )

    class Meta:
        verbose_name = "yakıt ayarı"
        verbose_name_plural = "yakıt ayarları"
        constraints = [models.CheckConstraint(condition=Q(fixed_percent__lte=100), name="heating_fixed_percent")]


class HeatingPeriod(TenantModel):
    """Bir ayın (isteğe bağlı olarak bir bloğun) yakıt dağıtımı.

    Durum tek yerden okunur: `batch` boşsa taslak, doluysa tahakkukun durumu. Böylece tahakkuk
    Borçlandırma sayfasından iptal edilse de yakıt sayfası doğru görünür."""

    class Method(models.TextChoices):
        MANUAL = "manual", "Daire daire tutar listesi"
        METER = "meter", "Pay ölçer (m² + tüketim)"
        EQUAL = "equal", "Eşit"
        AREA = "area", "m²'ye göre"

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="heating_periods")
    block = models.ForeignKey(
        Block, on_delete=models.PROTECT, null=True, blank=True, related_name="+", verbose_name="blok"
    )
    period = models.DateField("ay")  # ayın ilk günü
    bill = models.ForeignKey(
        Bill, on_delete=models.PROTECT, null=True, blank=True, related_name="heating_periods", verbose_name="fatura"
    )
    amount = models.BigIntegerField("fatura tutarı")
    consumption_m3 = models.DecimalField("tüketim (m³)", max_digits=12, decimal_places=3, null=True, blank=True)
    due_date = models.DateField("son ödeme tarihi")
    method = models.CharField("dağıtım yöntemi", max_length=20, choices=Method.choices)
    fixed_percent = models.PositiveSmallIntegerField(default=DEFAULT_FIXED_PERCENT)
    note = models.CharField("not", max_length=200, blank=True)
    batch = models.OneToOneField(
        ChargeBatch, on_delete=models.PROTECT, null=True, blank=True, related_name="heating_period"
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")

    class Meta:
        verbose_name = "yakıt dönemi"
        verbose_name_plural = "yakıt dönemleri"
        ordering = ["-period", "-id"]
        indexes = [models.Index(fields=["site", "period"])]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="heating_amount_positive"),
            models.CheckConstraint(condition=Q(fixed_percent__lte=100), name="heating_period_fixed_percent"),
        ]

    @property
    def status(self) -> str:
        return self.batch.status if self.batch_id else ChargeBatch.Status.DRAFT

    @property
    def is_draft(self) -> bool:
        return self.batch_id is None

    @property
    def unit_price(self) -> int | None:
        """m³ başına kuruş (gösterim için yuvarlanır)."""
        if not self.consumption_m3:
            return None
        from fractions import Fraction

        from domain.money import round_half_up

        return round_half_up(Fraction(self.amount) / Fraction(self.consumption_m3))

    def __str__(self) -> str:
        from apps.core.templatetags.ui import period

        return f"{period(self.period)} yakıt" + (f" · {self.block.name}" if self.block_id else "")


class HeatingRow(TenantModel):
    """Dönemde bir dairenin girdisi (tutar ya da okuma) ve onaydan sonra kesinleşen payı."""

    class Resolution(models.TextChoices):
        NONE = "", "Seçilmedi"
        AVERAGE = "average", "Ortalama kullan"
        MANUAL = "manual", "Tüketimi elle gir"
        WAIT = "wait", "Okumayı bekle"

    period = models.ForeignKey(HeatingPeriod, on_delete=models.CASCADE, related_name="rows")
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="heating_rows")
    amount = models.BigIntegerField("tutar", null=True, blank=True)
    first_value = models.DecimalField("ilk değer", max_digits=12, decimal_places=3, null=True, blank=True)
    last_value = models.DecimalField("son değer", max_digits=12, decimal_places=3, null=True, blank=True)
    resolution = models.CharField(max_length=10, choices=Resolution.choices, blank=True, default="")
    manual_consumption = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    # Onayda yazılır; dairenin yakıt geçmişi buradan okunur.
    consumption = models.DecimalField("tüketim", max_digits=12, decimal_places=3, null=True, blank=True)
    is_estimated = models.BooleanField("tahmini", default=False)
    fixed_amount = models.BigIntegerField("m² payı", null=True, blank=True)
    variable_amount = models.BigIntegerField("tüketim payı", null=True, blank=True)

    class Meta:
        verbose_name = "yakıt satırı"
        verbose_name_plural = "yakıt satırları"
        constraints = [
            models.UniqueConstraint(fields=["period", "unit"], name="heating_row_unique"),
            models.CheckConstraint(
                condition=(Q(amount__isnull=True) | Q(amount__gte=0))
                & (Q(first_value__isnull=True) | Q(first_value__gte=0))
                & (Q(last_value__isnull=True) | Q(last_value__gte=0))
                & (Q(manual_consumption__isnull=True) | Q(manual_consumption__gte=0)),
                name="heating_row_non_negative",
            ),
        ]
