from django.db import migrations

from apps.tenancy.rls import enable_rls


class Migration(migrations.Migration):
    dependencies = [("heating", "0001_initial")]
    operations = [
        enable_rls("heating_heatingsettings"),
        enable_rls("heating_heatingperiod"),
        enable_rls("heating_heatingrow"),
    ]
