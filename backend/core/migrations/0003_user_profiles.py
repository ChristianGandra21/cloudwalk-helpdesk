from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0002_queues_and_handoffs"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="UserProfile",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("display_name", models.CharField(blank=True, max_length=120)),
                ("role", models.CharField(choices=[("admin", "Administrador"), ("analyst", "Analista"), ("agent", "Agente de serviço")], default="analyst", max_length=16)),
                ("brands", models.JSONField(blank=True, default=list)),
                ("queues", models.ManyToManyField(blank=True, related_name="profiles", to="core.queue")),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="profile", to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
