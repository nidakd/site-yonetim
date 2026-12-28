from django import forms
from django.utils import timezone

from domain.money import InvalidAmount, format_try, parse_try


class MoneyInput(forms.TextInput):
    input_type = "text"

    def __init__(self, attrs=None):
        super().__init__({"inputmode": "decimal", "autocomplete": "off", "placeholder": "0,00", **(attrs or {})})

    def format_value(self, value):
        if isinstance(value, int):
            return format_try(value, symbol=False)
        return super().format_value(value)


class MoneyField(forms.Field):
    """Türkçe yazılmış tutarı ('1.234,56') kuruşa (int) çevirir."""

    widget = MoneyInput
    default_error_messages = {"invalid": "Geçerli bir tutar girin (ör. 1.250,00)."}

    def __init__(self, *, min_value: int | None = 0, allow_zero: bool = False, **kwargs):
        self.min_value, self.allow_zero = min_value, allow_zero
        super().__init__(**kwargs)

    def to_python(self, value):
        if value in self.empty_values:
            return None
        if isinstance(value, int):
            return value
        try:
            return parse_try(str(value))
        except InvalidAmount as exc:
            raise forms.ValidationError(self.error_messages["invalid"], code="invalid") from exc

    def validate(self, value):
        super().validate(value)
        if value is not None and value == 0 and not self.allow_zero:
            raise forms.ValidationError("Tutar sıfırdan büyük olmalı.", code="zero")


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%d")


class PastDateField(forms.DateField):
    """Olmuş bir işlemin tarihi: gelecek olamaz (yanlış yazılmış yılı da yakalar)."""

    widget = DateInput

    def validate(self, value):
        super().validate(value)
        if value and value > timezone.localdate():
            raise forms.ValidationError("Tarih bugünden sonra olamaz.", code="future")


class MonthInput(forms.DateInput):
    input_type = "month"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m")


class MonthField(forms.DateField):
    """'2026-11' → date(2026, 11, 1)."""

    widget = MonthInput
    input_formats = ["%Y-%m", "%Y-%m-%d"]

    def to_python(self, value):
        day = super().to_python(value)
        return day.replace(day=1) if day else day


class CancelForm(forms.Form):
    reason = forms.CharField(label="İptal nedeni", max_length=255)


class EndDateForm(forms.Form):
    end_date = forms.DateField(label="Bitiş tarihi", widget=DateInput())

    def __init__(self, *args, start, **kwargs):
        super().__init__(*args, **kwargs)
        self.start = start

    def clean_end_date(self):
        end = self.cleaned_data["end_date"]
        if end < self.start:
            raise forms.ValidationError("Bitiş, başlangıçtan önce olamaz.")
        return end
