from django.db import migrations


def backfill_employee_status(apps, schema_editor):
    Employee = apps.get_model("operations", "Employee")
    Employee.objects.filter(active=False, employment_status="ACTIVE").update(
        employment_status="RESIGNED"
    )


class Migration(migrations.Migration):
    dependencies = [
        ("operations", "0011_employee_status_and_article_files"),
    ]

    operations = [
        migrations.RunPython(backfill_employee_status, migrations.RunPython.noop),
    ]
