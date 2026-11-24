"""Política de decisão do atendente de IA simulado.

A decisão (responder, escalar ou encerrar) é determinística e explicável: cada ação carrega a regra
que disparou, a intenção detectada e as ferramentas consultadas. Um LLM opcional apenas redige o
texto da resposta a partir do rascunho (ver llm.py); ele nunca decide escalar nem executa ações.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from helpdesk_integration.agent import tools

AGENT_VERSION = "mock-agent/2.0"
MAX_CUSTOMER_TURNS_BEFORE_ESCALATION = 4


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def has_any(text: str, terms) -> bool:
    return any(term in text for term in terms)


HUMAN_REQUEST = ("atendente", "humano", "pessoa de verdade", "falar com alguem", "falar com uma pessoa", "human agent", "talk to a person")
SECURITY = ("fraude", "golpe", "roubaram", "roubo", "clonad", "nao reconheco", "invadiram", "hackearam", "fraud", "stolen")
NEEDS_OPERATION = ("contestacao", "contestar", "chargeback", "estorno", "estornar", "cancelar venda", "cancelar a venda", "aumentar limite", "aumento de limite", "aumentar meu limite", "limite de credito")
COMPLAINT = ("procon", "reclame aqui", "advogado", "processo judicial", "vou processar")
CLOSING = ("obrigad", "valeu", "resolvido", "resolveu", "deu certo", "thanks", "thank you")

INTENTS = [
    # (intenção, termos, ferramenta)
    ("repasse", ("repasse", "recebimento", "quando cai", "receber minhas vendas", "dinheiro das vendas", "payout"), "consultar_repasse"),
    ("taxas", ("taxa", "tarifa", "fee"), "consultar_taxas"),
    ("dispositivo", ("maquininha", "dispositivo", "leitor", "nao liga", "terminal", "nao passa cartao"), "status_dispositivo"),
    ("transacao", ("pagamento", "venda", "compra", "transacao", "recusad", "cartao"), "consultar_transacao"),
    ("saldo", ("saldo", "extrato", "balance"), "consultar_saldo"),
    ("pix", ("pix", "transferencia", "ted"), None),
    ("acesso", ("senha", "login", "acesso", "entrar no app", "codigo"), None),
]


@dataclass
class Decision:
    type: str                      # "reply" | "escalate"
    content: str
    intent: str
    rule: str
    reason: str = ""
    summary: str = ""
    close_conversation: bool = False
    confidence: float = 0.9
    tool_results: list[dict] = field(default_factory=list)

    def metadata(self):
        return {
            "intent": self.intent,
            "rule": self.rule,
            "confidence": self.confidence,
            "tools": [item["tool"] for item in self.tool_results],
            "agent_version": AGENT_VERSION,
        }


def _customer_turns(context: dict) -> int:
    return sum(1 for item in context.get("messages", []) if item.get("author") == "customer")


def _escalate(intent, rule, reason, event, context, message=None):
    turns = _customer_turns(context)
    summary = (
        f"Cliente {event.get('brand')} via {event.get('channel')}; intenção '{intent}'; "
        f"{turns} mensagem(ns) do cliente nesta conversa. Gatilho: {reason}"
    )
    return Decision(
        type="escalate",
        content=message or "Vou transferir seu atendimento para uma pessoa da nossa equipe, que já recebe todo o histórico. "
                           "Você não precisa repetir as informações.",
        intent=intent,
        rule=rule,
        reason=reason,
        summary=summary,
    )


def detect_intent(text: str):
    for intent, terms, tool in INTENTS:
        if has_any(text, terms):
            return intent, tool
    return "outro", None


def _fmt_money(value, currency):
    return f"{'US$' if currency == 'USD' else 'R$'} {value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def draft_reply(intent: str, result: dict | None, brand: str) -> str:
    if intent == "repasse":
        info = result["proximo_repasse"]
        status = {"agendado": "está agendado", "pago": "já foi pago", "em_processamento": "está em processamento"}[info["status"]]
        day = "/".join(reversed(info["data"].split("-")))
        return (f"Consultei aqui: seu próximo repasse {status} para {day}, no valor de "
                f"{_fmt_money(info['valor'], 'BRL' if brand != 'JIM' else 'USD')} (dados simulados). Posso ajudar com mais alguma coisa?")
    if intent == "taxas":
        rates = ", ".join(f"{name}: {value}" for name, value in result["taxas"].items())
        return f"As taxas do seu plano ({result['plano']}) são: {rates}. Quer que eu explique alguma delas?"
    if intent == "dispositivo":
        steps = " ".join(f"{index}) {step}" for index, step in enumerate(result["passos"], 1))
        return f"Verifiquei sua maquininha {result['modelo']}: estado '{result['estado'].replace('_', ' ')}'. Tente: {steps} Se continuar, me avise."
    if intent == "transacao":
        tx = result["ultima_transacao"]
        extra = f" Motivo: {tx['motivo']}." if tx.get("motivo") else ""
        return (f"Encontrei sua última transação de {_fmt_money(tx['valor'], tx['moeda'])}: status {tx['status']}.{extra} "
                "Se for outra transação, me diga a data aproximada (sem dados de cartão).")
    if intent == "saldo":
        return f"Seu saldo disponível é {_fmt_money(result['saldo_disponivel'], result['moeda'])} (dados simulados). Precisa do extrato detalhado?"
    if intent == "pix":
        return "Pix e transferências caem em instantes, 24h por dia. Se uma transferência não apareceu, me diga há quanto tempo foi feita."
    if intent == "acesso":
        return "Posso ajudar com o acesso. Por segurança, nunca envie senhas ou códigos por aqui. Use 'Esqueci minha senha' no app; se não funcionar, me avise."
    return "Recebi sua mensagem. Pode me contar com um pouco mais de detalhe o que aconteceu? Assim consigo verificar para você."


def decide(event: dict, *, tool_registry=None) -> Decision:
    tool_registry = tool_registry or tools.TOOLS
    context = event.get("context") or {}
    customer = context.get("customer") or {}
    customer_id = customer.get("id")
    brand = event.get("brand") or "CloudWalk"
    text = normalize(event.get("content", ""))
    intent, tool_name = detect_intent(text)

    # 1) Regras de escalonamento (ordem = precedência)
    if has_any(text, HUMAN_REQUEST):
        return _escalate(intent, "R1_pedido_humano", "Cliente pediu atendimento humano.", event, context)
    if has_any(text, SECURITY):
        return _escalate("seguranca", "R2_seguranca_fraude", "Possível fraude ou incidente de segurança.", event, context,
                         "Entendi a gravidade. Vou passar seu caso agora para nossa equipe de segurança, com prioridade. "
                         "Não compartilhe senhas ou códigos com ninguém.")
    if has_any(text, NEEDS_OPERATION):
        return _escalate(intent, "R3_operacao_restrita", "Pedido exige operação que o atendente não executa (contestação/estorno/limite).", event, context)
    if has_any(text, COMPLAINT):
        return _escalate(intent, "R4_reclamacao_formal", "Menção a reclamação formal ou ação legal.", event, context)
    if int(event.get("priority") or 3) >= 5:
        return _escalate(intent, "R5_prioridade_critica", "Triagem classificou o caso como prioridade 5.", event, context)
    if _customer_turns(context) >= MAX_CUSTOMER_TURNS_BEFORE_ESCALATION:
        return _escalate(intent, "R6_sem_resolucao", f"{_customer_turns(context)} mensagens do cliente sem resolução.", event, context)
    previous = customer.get("previous_conversations") or []
    if any(item.get("had_handoff") and item.get("category") == event.get("category") and event.get("category") != "other" for item in previous):
        return _escalate(intent, "R7_recorrencia", "Cliente já precisou de analista para o mesmo tema.", event, context)

    # 2) Encerramento cordial
    if has_any(text, CLOSING) and len(text) < 80 and "?" not in text:
        return Decision("reply", "Que bom que ajudou! Vou encerrar este atendimento. Se precisar, é só chamar.",
                        intent="encerramento", rule="C1_encerramento", close_conversation=True)

    # 3) Esclarecimento que não evoluiu -> humano
    if intent == "outro":
        assistant_asked = sum(1 for item in context.get("messages", []) if item.get("author") == "assistant" and "mais de detalhe" in normalize(item.get("content", "")))
        if assistant_asked >= 1:
            return _escalate(intent, "R8_intencao_nao_identificada", "Intenção não identificada após pedido de esclarecimento.", event, context)
        return Decision("reply", draft_reply(intent, None, brand), intent=intent, rule="A0_esclarecimento", confidence=0.5)

    # 4) Resposta com ferramenta
    results = []
    result = None
    if tool_name:
        result = tool_registry[tool_name](customer_id, brand)
        results.append(result)
    return Decision("reply", draft_reply(intent, result, brand), intent=intent, rule=f"A1_{intent}", tool_results=results)
