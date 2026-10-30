import uuid

from django.db import migrations, models
from django.db.models import F, Q
import django.core.validators
import django.db.models.deletion


def seed_queues(apps, schema_editor):
    Queue = apps.get_model("core", "Queue")
    Conversation = apps.get_model("core", "Conversation")
    defaults = [
        ("Urgências · Prioridade alta", "", "Resposta a incidentes", "", 4, 5, 10),
        ("CloudWalk · Pagamentos", "CloudWalk", "Operações financeiras", "payments", 1, 5, 20),
        ("InfinitePay · Pagamentos", "InfinitePay", "Operações financeiras", "payments", 1, 5, 20),
        ("CloudWalk · Conta", "CloudWalk", "Suporte de contas", "account", 1, 5, 25),
        ("InfinitePay · Conta", "InfinitePay", "Suporte de contas", "account", 1, 5, 25),
        ("Triagem geral", "", "Operações de atendimento", "", 1, 5, 999),
    ]
    for name, brand, team, category, minimum, maximum, order in defaults:
        Queue.objects.get_or_create(
            name=name,
            defaults={
                "brand": brand,
                "team": team,
                "category": category,
                "min_priority": minimum,
                "max_priority": maximum,
                "routing_order": order,
                "active": True,
            },
        )
    fallback = Queue.objects.get(name="Triagem geral")
    Conversation.objects.filter(assigned_queue__isnull=True).update(assigned_queue=fallback)


def backfill_message_authors(apps, schema_editor):
    Message = apps.get_model("core", "Message")
    Message.objects.filter(direction="outgoing").update(author="assistant")


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="Queue",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=120, unique=True)),
                ("brand", models.CharField(blank=True, help_text="Em branco corresponde a qualquer marca.", max_length=100)),
                ("team", models.CharField(max_length=120)),
                ("category", models.CharField(blank=True, help_text="Em branco corresponde a qualquer categoria.", max_length=40)),
                ("min_priority", models.PositiveSmallIntegerField(default=1, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(5)])),
                ("max_priority", models.PositiveSmallIntegerField(default=5, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(5)])),
                ("routing_order", models.PositiveIntegerField(default=100)),
                ("active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["routing_order", "name"]},
        ),
        migrations.AddConstraint(
            model_name="queue",
            constraint=models.CheckConstraint(condition=Q(min_priority__lte=F("max_priority")), name="queue_priority_range_valid"),
        ),
        migrations.AddField(
            model_name="conversation",
            name="brand",
            field=models.CharField(default="CloudWalk", max_length=100),
        ),
        migrations.AddField(
            model_name="conversation",
            name="category",
            field=models.CharField(default="other", max_length=40),
        ),
        migrations.AddField(
            model_name="conversation",
            name="priority",
            field=models.PositiveSmallIntegerField(default=3, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(5)]),
        ),
        migrations.AddField(
            model_name="conversation",
            name="assigned_to",
            field=models.CharField(choices=[("assistant", "Agente simulado"), ("human", "Analista humano")], default="assistant", max_length=12),
        ),
        migrations.AddField(
            model_name="conversation",
            name="assigned_queue",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="conversations", to="core.queue"),
        ),
        migrations.AlterField(
            model_name="conversation",
            name="status",
            field=models.CharField(choices=[("open", "Aberta"), ("waiting", "Aguardando cliente"), ("escalated", "Aguardando analista"), ("human_active", "Em atendimento humano"), ("resolved", "Resolvida")], default="open", max_length=20),
        ),
        migrations.AddField(
            model_name="message",
            name="author",
            field=models.CharField(choices=[("customer", "Cliente"), ("assistant", "Agente simulado"), ("analyst", "Analista"), ("system", "Sistema")], default="customer", max_length=12),
        ),
        migrations.RunPython(backfill_message_authors, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="message",
            name="direction",
            field=models.CharField(choices=[("incoming", "Recebida"), ("outgoing", "Enviada"), ("system", "Sistema")], max_length=12),
        ),
        migrations.CreateModel(
            name="Handoff",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("summary", models.TextField()),
                ("context", models.JSONField(default=dict)),
                ("status", models.CharField(choices=[("pending", "Pendente"), ("accepted", "Assumido"), ("completed", "Concluído")], default="pending", max_length=12)),
                ("claimed_by", models.CharField(blank=True, max_length=120)),
                ("requested_at", models.DateTimeField(auto_now_add=True)),
                ("claimed_at", models.DateTimeField(blank=True, null=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("conversation", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="handoffs", to="core.conversation")),
            ],
            options={"ordering": ["-requested_at"]},
        ),
        migrations.AddConstraint(
            model_name="handoff",
            constraint=models.UniqueConstraint(condition=Q(status__in=["pending", "accepted"]), fields=("conversation",), name="one_active_handoff_per_conversation"),
        ),
        migrations.RunPython(seed_queues, migrations.RunPython.noop),
    ]
