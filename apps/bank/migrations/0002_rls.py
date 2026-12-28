from django.db import migrations

from apps.tenancy.rls import enable_rls


class Migration(migrations.Migration):
    dependencies = [("bank", "0001_initial")]
    operations = [
        enable_rls("bank_bankprofile"),
        enable_rls("bank_statementupload"),
        enable_rls("bank_statementline"),
        enable_rls("bank_senderrule"),
    ]
