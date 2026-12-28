from apps.core.charts import AMBER, BLUE, GRAY, TEAL, Chart, Series, columns, month_categories

from .season import Season


def monthly(season: Season) -> Chart:
    months = _active(season)
    return columns(
        "Ay ay yakıt",
        month_categories(m.month for m in months),
        [
            Series("Gider", AMBER, [m.cost for m in months]),
            Series("Borçlandırılan", BLUE, [m.charged for m in months]),
            Series("Toplanan", TEAL, [m.collected for m in months]),
        ],
        subtitle="Fatura, ait olduğu ayda gösterilir",
        empty_text="Bu sezonda yakıt kaydı yok.",
    )


def _active(season: Season, *others: Season) -> list:
    """Baştaki ve sondaki boş ayları atar; kalorifer yanmayan yaz ayları eksende yer tutmaz."""
    used = [i for s in (season, *others) for i, m in enumerate(s.months) if m.cost or m.charged]
    return season.months[min(used) : max(used) + 1] if used else season.months[:7]


def comparison(season: Season, previous: Season) -> Chart | None:
    if not any(m.cost for m in previous.months):
        return None
    months, before = _active(season, previous), _active(previous, season)
    return columns(
        "Yakıt gideri, önceki sezonla",
        [(short, full.rsplit(" ", 1)[0]) for short, full in month_categories(m.month for m in months)],
        [
            Series(previous.label, GRAY, [m.cost for m in before]),
            Series(season.label, AMBER, [m.cost or None for m in months]),
        ],
        subtitle="Aynı ayın gideri yan yana",
    )
