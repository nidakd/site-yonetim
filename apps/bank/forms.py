from django import forms

from apps.imports.xlsx import MAX_BYTES

from .services import bank_accounts


class StatementForm(forms.Form):
    account = forms.ModelChoiceField(None, label="Banka hesabı", empty_label=None)
    file = forms.FileField(label="Bankadan indirdiğiniz Excel dosyası (.xlsx ya da .xls)")
    choose = forms.BooleanField(label="Sütunları kendim seçeceğim", required=False)

    def __init__(self, *args, site, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = bank_accounts(site)
        self.fields["file"].widget.attrs["accept"] = ".xlsx,.xls"

    def clean_file(self):
        f = self.cleaned_data["file"]
        if not f.name.lower().endswith((".xlsx", ".xls")):
            raise forms.ValidationError("Dosya Excel biçiminde olmalı (.xlsx ya da .xls).")
        if f.size > MAX_BYTES:
            raise forms.ValidationError("Dosya 5 MB'tan büyük olamaz.")
        return f
