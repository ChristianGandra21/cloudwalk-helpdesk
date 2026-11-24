"""Ferramentas (tools) simuladas do atendente de IA.

Substituem os sistemas internos da CloudWalk, que não são acessíveis no projeto. Os retornos são
sintéticos e determinísticos (derivados do id pseudonimizado do cliente), para que o mesmo cliente
receba respostas coerentes entre interações e os testes sejam reprodutíveis. Nenhum dado real.
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta


def _seed(customer_id: str | None, salt: str) -> int:
    return int(hashlib.sha256(f"{customer_id or 'anon'}:{salt}".encode()).hexdigest()[:8], 16)


def consultar_transacao(customer_id: str | None, brand: str) -> dict:
    seed = _seed(customer_id, "tx")
    status = ["aprovada", "aprovada", "aprovada", "pendente", "recusada"][seed % 5]
    reason = {"recusada": "saldo insuficiente no cartão do comprador", "pendente": "aguardando confirmação da bandeira"}.get(status)
    return {
        "tool": "consultar_transacao",
        "ultima_transacao": {
            "valor": round(10 + (seed % 9000) / 10, 2),
            "moeda": "USD" if brand == "JIM" else "BRL",
            "status": status,
            "motivo": reason,
        },
    }


def consultar_repasse(customer_id: str | None, brand: str, today: date | None = None) -> dict:
    seed = _seed(customer_id, "payout")
    today = today or date.today()
    status = ["agendado", "agendado", "pago", "em_processamento"][seed % 4]
    return {
        "tool": "consultar_repasse",
        "proximo_repasse": {
            "data": (today + timedelta(days=1 + seed % 2)).isoformat(),
            "status": status,
            "valor": round(100 + (seed % 50000) / 10, 2),
        },
    }


TAXAS = {
    "InfinitePay": {"débito": "0,75%", "crédito à vista": "2,69%", "Pix": "0%"},
    "CloudWalk": {"débito": "0,75%", "crédito à vista": "2,69%", "Pix": "0%"},
    "JIM": {"débito (debit)": "1,99%", "crédito (credit)": "2,99%"},
}


def consultar_taxas(customer_id: str | None, brand: str) -> dict:
    return {"tool": "consultar_taxas", "plano": "padrão (fictício)", "taxas": TAXAS.get(brand, TAXAS["CloudWalk"])}


def status_dispositivo(customer_id: str | None, brand: str) -> dict:
    seed = _seed(customer_id, "device")
    state = ["online", "online", "sem_comunicacao", "bateria_baixa"][seed % 4]
    steps = {
        "online": ["Confirme se o chip/wi-fi está conectado.", "Reinicie a maquininha segurando o botão por 10 s."],
        "sem_comunicacao": ["Reinicie a maquininha.", "Troque para wi-fi ou outro chip.", "Atualize o app e tente de novo."],
        "bateria_baixa": ["Carregue a maquininha por 30 minutos antes de vender."],
    }[state]
    return {"tool": "status_dispositivo", "modelo": "Smart (fictício)", "estado": state, "passos": steps}


def consultar_saldo(customer_id: str | None, brand: str) -> dict:
    seed = _seed(customer_id, "balance")
    return {"tool": "consultar_saldo", "saldo_disponivel": round((seed % 200000) / 10, 2), "moeda": "USD" if brand == "JIM" else "BRL"}


TOOLS = {
    "consultar_transacao": consultar_transacao,
    "consultar_repasse": consultar_repasse,
    "consultar_taxas": consultar_taxas,
    "status_dispositivo": status_dispositivo,
    "consultar_saldo": consultar_saldo,
}
