from datetime import date

from apps.core.charts import AMBER, BLUE, TEAL, Bar, Chart, Series, bars, columns, month_categories

from .analysis import AGING, Aging, MonthFlow

TOP_EXPENSES = 7


def _categories(flow: list[MonthFlow]):
    return month_categories(f.month for f in flow)


def billed_collected(flow: list[MonthFlow]) -> Chart:
    return columns(
        "Borçlandırma ve tahsilat",
        _categories(flow),
        [
            Series("Borç", BLUE, [f.due for f in flow]),
            Series("Ödeme", TEAL, [f.received for f in flow]),
        ],
        subtitle="Borç son ödeme ayında, ödeme geldiği ayda gösterilir",
        empty_text="Bu aylarda borçlandırma ya da tahsilat yok.",
    )


def income_expense(flow: list[MonthFlow]) -> Chart:
    return columns(
        "Gelir ve gider",
        _categories(flow),
        [
            Series("Gelir", BLUE, [f.income for f in flow]),
            Series("Gider", AMBER, [f.expense for f in flow]),
        ],
        subtitle="Gelir, sakinlere yazılan borçtur; ait olduğu ayda gösterilir",
        empty_text="Bu aylarda gelir ya da gider kaydı yok.",
    )


def aging_chart(aging: Aging) -> Chart:
    items = [Bar("Vadesi gelmedi", aging.not_due)] if aging.not_due else []
    items += [
        Bar(label, amount, note=f"{count} daire")
        for (label, _, _), amount, count in zip(AGING, aging.buckets, aging.counts, strict=True)
    ]
    return bars(
        "Borç yaşlandırma",
        items if aging.total else [],
        subtitle="Açık borçlar, son ödeme tarihinden bugüne geçen güne göre",
        head="Gecikme",
        note_head="Daire",
        empty_text="Açık borç yok.",
    )


def block_chart(rows: list[dict], month_label: str) -> Chart:
    return bars(
        "Blokların tahsilat oranı",
        [Bar(r["name"], r["rate"].percent or 0) for r in rows],
        color=TEAL,
        subtitle=f"{month_label} ayında vadesi gelen borçlar",
        head="Blok",
        value_head="Oran",
        maximum=100,
        show=lambda v: f"%{v}",
        empty_text="Bu ay vadesi gelen borç yok.",
    )


def expense_chart(rows: list[dict], subtitle: str) -> Chart:
    shown = [r for r in rows if r["amount"] > 0]
    items = [Bar(r["name"], r["amount"]) for r in shown[:TOP_EXPENSES]]
    if rest := shown[TOP_EXPENSES:]:
        items.append(Bar(f"Diğer ({len(rest)} kalem)", sum(r["amount"] for r in rest)))
    return bars(
        "Gider dağılımı", items, color=AMBER, subtitle=subtitle, head="Gider kalemi", empty_text="Gider kaydı yok."
    )


def month_name(day: date) -> str:
    return month_categories([day])[0][1]
