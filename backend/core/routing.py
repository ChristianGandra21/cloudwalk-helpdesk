from django.db.models import Q

from core.models import Queue


def classify_message(content):
    text = content.casefold()
    if any(term in text for term in ("fraude", "roubaram", "roubo", "maquininha parada", "não consigo vender", "nao consigo vender")):
        priority = 5
    elif any(term in text for term in ("urgente", "bloqueado", "bloqueada", "parado", "parada")):
        priority = 4
    else:
        priority = 3

    if any(term in text for term in ("pagamento", "cartão", "cartao", "compra", "taxa", "repasse")):
        category = "payments"
    elif any(term in text for term in ("senha", "login", "acesso", "saldo", "limite", "extrato")):
        category = "account"
    elif any(term in text for term in ("pix", "transferência", "transferencia", "ted")):
        category = "transfers"
    elif any(term in text for term in ("maquininha", "dispositivo", "leitor")):
        category = "device"
    else:
        category = "other"
    return category, priority


def choose_queue(*, brand, category, priority):
    return (
        Queue.objects.filter(
            active=True,
            min_priority__lte=priority,
            max_priority__gte=priority,
        )
        .filter(Q(brand="") | Q(brand=brand))
        .filter(Q(category="") | Q(category=category))
        .order_by("routing_order", "name")
        .first()
    )
