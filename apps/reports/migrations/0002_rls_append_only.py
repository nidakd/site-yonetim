from django.db import migrations

from apps.tenancy.rls import enable_rls

GUARD = """
CREATE FUNCTION month_close_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Kapatılan ayın raporu değiştirilemez ve silinemez';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER month_close_no_update_delete BEFORE UPDATE OR DELETE ON reports_monthclose
    FOR EACH ROW EXECUTE FUNCTION month_close_immutable();
CREATE TRIGGER month_close_no_truncate BEFORE TRUNCATE ON reports_monthclose
    FOR EACH STATEMENT EXECUTE FUNCTION month_close_immutable();
"""

DROP = """
DROP TRIGGER IF EXISTS month_close_no_truncate ON reports_monthclose;
DROP TRIGGER IF EXISTS month_close_no_update_delete ON reports_monthclose;
DROP FUNCTION IF EXISTS month_close_immutable();
"""


class Migration(migrations.Migration):
    dependencies = [("reports", "0001_initial")]
    operations = [enable_rls("reports_monthclose"), migrations.RunSQL(GUARD, DROP)]
