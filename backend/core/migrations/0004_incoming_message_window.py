from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0003_user_profiles"),
    ]

    operations = [
        migrations.CreateModel(
            name="IncomingMessageWindow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("actor_hash", models.CharField(max_length=64)),
                ("window_start", models.DateTimeField()),
                ("request_count", models.PositiveIntegerField(default=0)),
            ],
            options={
                "indexes": [models.Index(fields=["window_start"], name="incoming_msg_window_start_idx")],
                "constraints": [models.UniqueConstraint(fields=("actor_hash", "window_start"), name="incoming_msg_window_unique")],
            },
        ),
    ]
