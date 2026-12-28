from django.db import migrations

from apps.tenancy.rls import enable_rls


class Migration(migrations.Migration):
    dependencies = [("billing", "0005_alter_chargebatch_method_batchline")]
    operations = [enable_rls("billing_batchline")]
