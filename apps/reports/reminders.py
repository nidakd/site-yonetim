"""Borçlu daireye yöneticinin kendisinin göndereceği hazır metin. Platform mesaj göndermez."""

from __future__ import annotations

from domain.money import format_try

from .debts import DebtReport, UnitDebt


def reminder_text(site, report: DebtReport, row: UnitDebt) -> str:
    greeting = f"Sayın {' ve '.join(row.people)}," if row.people else "Merhaba,"
    season = report.labels["fuel_new"].removeprefix("Yakıt ")
    labels = {
        "fuel_old": "Yakıt (önceki sezonlar)",
        "fuel_new": f"Yakıt ({season} sezonu)",
        "dues_old": report.labels["dues_old"],
        "dues_new": report.labels["dues_new"],
        "other": "Devreden ve diğer borçlar",
    }
    parts = [f"{label}: {format_try(getattr(row.debt, k))}" for k, label in labels.items() if getattr(row.debt, k)]
    return "\n".join(
        [
            greeting,
            "",
            f"{row.unit.label} için {report.as_of:%d.%m.%Y} itibarıyla ödenmemiş borcunuz:",
            "",
            *parts,
            f"Toplam: {format_try(row.debt.total)}",
            "",
            "Ödemenizi bu tarihten sonra yaptıysanız bu mesajı dikkate almayınız.",
            "",
            f"{site.name} Yönetimi",
        ]
    )
