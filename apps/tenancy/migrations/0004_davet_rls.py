from django.db import migrations

from apps.tenancy.rls import enable_rls


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0003_davet")]
    operations = [enable_rls("tenancy_invitation")]
