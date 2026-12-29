from django import forms

from apps.billing.models import ChargeType
from apps.core.forms import DateInput, MoneyField, MonthField
from apps.expenses.models import Bill, Vendor
from apps.ledger.models import Account
from apps.property.models import Block
from domain.heating import InvalidQuantity, format_quantity, parse_quantity
from domain.money import InvalidAmount, format_try, parse_try

from .models import HeatingPeriod, HeatingRow, HeatingSettings
from .services import linkable_bills

MAX_QUANTITY = 10**9
MAX_AMOUNT = 10**13


class QuantityField(forms.Field):
    """'1.234,5' → Decimal. Ondalık virgülle yazılır."""

    widget = forms.TextInput

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.widget.attrs.update(inputmode="decimal", autocomplete="off")

    def prepare_value(self, value):
        return format_quantity(value) if value is not None and not isinstance(value, str) else value

    def to_python(self, value):
        if value in self.empty_values:
            return None
        try:
            number = parse_quantity(str(value))
        except InvalidQuantity as exc:
            raise forms.ValidationError("Geçerli bir sayı girin (ör. 1.250,5).") from exc
        if number >= MAX_QUANTITY:
            raise forms.ValidationError("Sayı çok büyük.")
        return number


class PeriodForm(forms.ModelForm):
    BILL_CHOICES = [
        ("existing", "Kayıtlı faturayı bağla"),
        ("new", "Yeni fatura kaydet (gider yazılır)"),
        ("none", "Fatura kaydetme (gider yazılmaz)"),
    ]

    period = MonthField(label="Ay")
    amount = MoneyField(label="Dağıtılacak tutar", required=False)
    consumption_m3 = QuantityField(label="Toplam tüketim (m³)", required=False)
    block = forms.ModelChoiceField(Block.unscoped.none(), label="Kime", required=False, empty_label="Bütün daireler")
    bill_mode = forms.ChoiceField(label="Fatura", choices=BILL_CHOICES)
    bill = forms.ModelChoiceField(Bill.unscoped.none(), label="Kayıtlı fatura", required=False, empty_label="Seçin")
    bill_date = forms.DateField(label="Fatura tarihi", widget=DateInput(), required=False)
    bill_due = forms.DateField(label="Faturanın son ödemesi", widget=DateInput(), required=False)
    vendor = forms.ModelChoiceField(Vendor.unscoped.none(), label="Tedarikçi", required=False, empty_label="—")
    document_number = forms.CharField(label="Fatura no", max_length=60, required=False)

    class Meta:
        model = HeatingPeriod
        fields = ["period", "block", "method", "fixed_percent", "amount", "consumption_m3", "due_date", "bill", "note"]
        labels = {"due_date": "Sakinler için son ödeme", "fixed_percent": "Alana göre paylaşılan oran (%)"}
        widgets = {"due_date": DateInput()}

    def __init__(self, *args, site, can_expense=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.site = site
        bills = linkable_bills(site, current=self.instance if self.instance.pk else None)
        self.fields["bill"].queryset = type(self).bill_queryset(bills)
        available = {b.pk: b.available for b in bills}
        self.fields["bill"].label_from_instance = lambda b: (
            f"{b.date:%d.%m.%Y} · {b.description} · {format_try(available.get(b.pk, b.amount))}"
        )
        self.fields["block"].queryset = Block.objects.filter(site=site)
        self.fields["vendor"].queryset = Vendor.objects.filter(site=site)
        self.fields["method"].widget.attrs["x-model"] = "method"
        self.fields["bill_mode"].widget.attrs["x-model"] = "bill"
        self.fields["amount"].hide_optional = True
        self.fields["bill"].hide_optional = True
        self.fields["bill_date"].hide_optional = True
        choices = self.BILL_CHOICES
        if not can_expense:
            choices = [c for c in choices if c[0] != "new"]
        self.fields["bill_mode"].choices = choices
        if "bill_mode" not in self.initial:
            if self.instance.pk:
                self.initial["bill_mode"] = "existing" if self.instance.bill_id else "none"
            else:
                self.initial["bill_mode"] = "existing" if bills else choices[0 if not can_expense else 1][0]

    @staticmethod
    def bill_queryset(bills):
        return Bill.objects.filter(pk__in=[b.pk for b in bills]).order_by("-date", "-id")

    def clean_fixed_percent(self):
        value = self.cleaned_data.get("fixed_percent")
        if value is not None and not 0 <= value <= 100:
            raise forms.ValidationError("0 ile 100 arasında olmalı.")
        return value

    def clean(self):
        data = super().clean()
        mode = data.get("bill_mode")
        if mode == "existing":
            if not data.get("bill") and "bill" not in self.errors:
                self.add_error("bill", "Bağlanacak faturayı seçin.")
        else:
            data["bill"] = None
            if not data.get("amount") and "amount" not in self.errors:
                self.add_error("amount", "Fatura tutarını girin.")
            if mode == "new" and not data.get("bill_date") and "bill_date" not in self.errors:
                self.add_error("bill_date", "Fatura tarihini girin.")
            if data.get("bill_date") and data.get("bill_due") and data["bill_due"] < data["bill_date"]:
                self.add_error("bill_due", "Fatura tarihinden önce olamaz.")
        if data.get("period") and data.get("due_date") and data["due_date"] < data["period"]:
            self.add_error("due_date", "Son ödeme tarihi aydan önce olamaz.")
        data["amount"] = data.get("amount") or 0  # bağlı faturada boşsa dağıtılmamış tutarın tamamı
        return data

    def _get_validation_exclusions(self):
        # Boş tutar servis tarafında faturadan doldurulur; model kısıtı o aşamada denetlenir.
        return super()._get_validation_exclusions() | {"amount"}

    @property
    def new_bill(self) -> dict | None:
        d = self.cleaned_data
        if d.get("bill_mode") != "new":
            return None
        return {
            "day": d["bill_date"],
            "due_date": d.get("bill_due"),
            "vendor": d.get("vendor"),
            "document_number": d.get("document_number", ""),
        }


class SettingsForm(forms.ModelForm):
    charge_type = forms.ModelChoiceField(
        ChargeType.unscoped.none(), label="Borç türü", required=False, help_text="Boşsa “Yakıt” türü kullanılır."
    )
    expense_account = forms.ModelChoiceField(
        Account.unscoped.none(),
        label="Gider kalemi",
        required=False,
        help_text="Boşsa “Doğalgaz ve yakıt” kalemi kullanılır.",
    )

    class Meta:
        model = HeatingSettings
        fields = ["fixed_percent", "season_month", "charge_type", "expense_account"]

    def __init__(self, *args, site, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.site = site
        self.fields["charge_type"].queryset = ChargeType.objects.filter(site=site, is_active=True)
        self.fields["expense_account"].queryset = Account.objects.filter(site=site, kind=Account.Kind.EXPENSE)


# --- daire tablosu ----------------------------------------------------------------------------

AMOUNT_COLUMNS = ("amount",)
READING_COLUMNS = ("first_value", "last_value")


def parse_cell(column: str, text: str):
    text = text.strip()
    if not text:
        return None
    if column == "amount":
        value = parse_try(text)
        if value > MAX_AMOUNT:
            raise InvalidAmount("Tutar çok büyük")
        return value
    value = parse_quantity(text)
    if value >= MAX_QUANTITY:
        raise InvalidQuantity("Sayı çok büyük")
    return value


def read_table(post, unit_ids, *, metered: bool) -> tuple[dict[int, dict], dict[int, str], dict[int, dict]]:
    """Daire tablosunu okur → (değerler, hatalar, yazılan ham metinler). Hata varsa hiçbir şey kaydedilmemeli."""
    columns = (*READING_COLUMNS, "manual_consumption") if metered else AMOUNT_COLUMNS
    values, errors, raw = {}, {}, {}
    for unit_id in unit_ids:
        row, texts = {}, {}
        for column in columns:
            name = f"{column}_{unit_id}"
            if name not in post:
                continue
            texts[column] = post[name]
            try:
                row[column] = parse_cell(column, post[name])
            except (InvalidAmount, InvalidQuantity):
                errors[unit_id] = f"“{post[name][:30]}” okunamadı. Örnek yazım: 1.250,50"
        choice = post.get(f"resolution_{unit_id}")
        if metered and choice is not None:
            texts["resolution"] = choice
            if choice in HeatingRow.Resolution.values:
                row["resolution"] = choice
            if choice == HeatingRow.Resolution.MANUAL and row.get("manual_consumption") is None:
                errors.setdefault(unit_id, "Elle giriş seçildi ama tüketim yazılmadı.")
        values[unit_id], raw[unit_id] = row, texts
    return values, errors, raw
