import unicodedata

from django.db.models import Q

from core.models import Queue

TRIAGE_RULE_VERSION = "keyword_triage_v2"


def _normalize(text):
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def classify_message(content):
    """Triagem determinística por palavras-chave: devolve (categoria, prioridade 1..5)."""
    text = _normalize(content)
    if any(term in text for term in ("fraude", "golpe", "roubaram", "roubo", "nao reconheco", "clonad", "maquininha parada", "nao consigo vender")):
        priority = 5
    elif any(term in text for term in ("urgente", "bloqueado", "bloqueada", "parado", "parada", "procon", "advogado")):
        priority = 4
    else:
        priority = 3

    if any(term in text for term in ("pagamento", "cartao", "compra", "taxa", "tarifa", "repasse", "venda", "estorno", "chargeback", "payment")):
        category = "payments"
    elif any(term in text for term in ("senha", "login", "acesso", "saldo", "limite", "extrato", "account")):
        category = "account"
    elif any(term in text for term in ("pix", "transferencia", "ted")):
        category = "transfers"
    elif any(term in text for term in ("maquininha", "dispositivo", "leitor", "terminal")):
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
