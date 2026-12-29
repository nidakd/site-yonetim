import json
from datetime import timedelta

from django import forms
from django.utils import timezone

from apps.core.forms import MoneyField, PastDateField
from apps.ledger.services import cash_accounts
from apps.people.models import Person, active_on
from apps.property.models import Unit

from .models import Payment
from .services import similar_payments

OLD_DAYS = 366


class PaymentForm(forms.Form):
    unit = forms.ModelChoiceField(Unit.unscoped.none(), label="Daire")
    date = PastDateField(label="Tarih")
    amount = MoneyField(label="Tutar")
    channel = forms.ChoiceField(label="Ödeme şekli", choices=[c for c in Payment.Channel.choices if c[0] != "opening"])
    account = forms.ModelChoiceField(None, label="Girdiği hesap", empty_label=None)
    payer = forms.ModelChoiceField(Person.unscoped.none(), label="Ödeyen", required=False, empty_label="—")
    reference = forms.CharField(label="Dekont no", max_length=120, required=False)
    note = forms.CharField(label="Not", max_length=255, required=False)
    confirm = forms.BooleanField(label="Kontrol ettim, yine de kaydet", required=False)
    preferred = forms.MultipleChoiceField(
        label="Önce kapatılacak borçlar", required=False, widget=forms.CheckboxSelectMultiple
    )

    warnings: list[str] = []

    def __init__(self, *args, site, unit=None, open_charges=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.site = site
        self.fields["unit"].queryset = Unit.objects.filter(site=site, is_archived=False).select_related("block")
        accounts = list(cash_accounts(site))
        self.fields["account"].queryset = cash_accounts(site)
        # Ödeme şekli seçilince para doğru hesaba kendiliğinden yazılır: nakit kasaya, diğerleri bankaya.
        by_kind = {kind: [a.pk for a in accounts if a.cash_kind == kind] for kind in ("cash", "bank")}
        self.many_accounts = any(len(pks) > 1 for pks in by_kind.values())
        targets = {
            value: by_kind["cash" if value == Payment.Channel.CASH else "bank"]
            for value, _ in self.fields["channel"].choices
        }
        self.fields["channel"].widget.attrs["data-accounts"] = json.dumps(targets)
        first = targets[self.fields["channel"].choices[0][0]]
        if first:
            self.fields["account"].initial = first[0]
        self.fields["date"].initial = timezone.localdate()
        if unit is not None:
            linked = unit.occupancies.filter(active_on(timezone.localdate())).values("person_id")
            self.fields["payer"].queryset = Person.objects.filter(pk__in=linked)
        self.fields["preferred"].choices = [(str(c.pk), str(c.pk)) for c in open_charges]

    def clean(self):
        data = super().clean()
        if data.get("channel") == Payment.Channel.CASH and data.get("account") and data["account"].cash_kind != "cash":
            self.add_error("account", "Nakit tahsilat kasaya alınır.")
        if not self.errors and not data["confirm"]:
            self.warnings = self._warnings(data)
            if self.warnings:
                raise forms.ValidationError(self.warnings)
        return data

    def _warnings(self, data) -> list[str]:
        """Yasak olmayan ama çoğunlukla yazım hatası olan girişler; kullanıcı onaylarsa kaydedilir."""
        out = []
        if data["date"] < timezone.localdate() - timedelta(days=OLD_DAYS):
            out.append(f"Tarih bir yıldan eski ({data['date']:%d.%m.%Y}). Yılı kontrol edin.")
        same = similar_payments(data["unit"], amount=data["amount"], day=data["date"]).first()
        if same:
            out.append(f"Bu daireye aynı gün aynı tutarda bir tahsilat zaten girilmiş (makbuz {same.receipt_no}).")
        return out
