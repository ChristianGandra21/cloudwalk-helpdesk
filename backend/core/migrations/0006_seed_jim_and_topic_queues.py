from django.db import migrations


QUEUES = [
    # name, brand, team, category, min_priority, max_priority, routing_order
    ("JIM · Payments", "JIM", "US Support · Payments", "payments", 1, 5, 20),
    ("JIM · Account", "JIM", "US Support · Accounts", "account", 1, 5, 25),
    ("Dispositivos · Maquininha", "", "Suporte técnico de dispositivos", "device", 1, 5, 30),
    ("Pix e transferências", "", "Operações financeiras", "transfers", 1, 5, 35),
]


def seed(apps, schema_editor):
    Queue = apps.get_model("core", "Queue")
    for name, brand, team, category, minimum, maximum, order in QUEUES:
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


def unseed(apps, schema_editor):
    Queue = apps.get_model("core", "Queue")
    Queue.objects.filter(name__in=[item[0] for item in QUEUES], conversations__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0005_customers_webhooks_agent_actions")]

    operations = [migrations.RunPython(seed, unseed)]
