import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("operations", "0008_portal_articles"),
    ]

    operations = [
        migrations.AddField(
            model_name="ticket",
            name="ticket_number",
            field=models.CharField(blank=True, db_index=True, default="", max_length=40),
        ),
        migrations.AlterField(
            model_name="ticket",
            name="category",
            field=models.CharField(default="SW", max_length=40),
        ),
        migrations.AlterField(
            model_name="uploaddraft",
            name="ticket",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="upload_drafts",
                to="operations.ticket",
            ),
        ),
        migrations.AddField(
            model_name="attachment",
            name="message",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="attachments",
                to="operations.ticketmessage",
            ),
        ),
    ]
