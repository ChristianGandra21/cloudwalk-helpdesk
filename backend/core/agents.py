import os
from typing import Protocol


class Responder(Protocol):
    mode: str

    def respond(self, content: str, *, context: dict | None = None) -> str: ...


class DeterministicResponder:
    """Local rule-based responder; implements the seam for a later LLM adapter."""

    mode = "deterministic"

    def respond(self, content: str, *, context: dict | None = None) -> str:
        text = content.casefold()
        if any(term in text for term in ("saldo", "limite", "extrato")):
            return "Posso ajudar com informações de saldo e limite. Este é um atendimento simulado; nenhuma conta real foi consultada."
        if any(term in text for term in ("cartão", "cartao", "compra", "pagamento")):
            return "Entendi que sua dúvida é sobre cartão ou pagamento. Este é um atendimento simulado; posso encaminhar para uma pessoa da equipe."
        if any(term in text for term in ("senha", "acesso", "entrar", "login")):
            return "Posso orientar sobre acesso. Por segurança, não envie senhas ou códigos por aqui. Este atendimento é uma simulação."
        return "Recebi sua mensagem e vou ajudar. Este é um atendimento simulado; conte um pouco mais sobre o que você precisa."


def get_responder() -> Responder:
    provider = os.getenv("ASSISTANT_PROVIDER", "deterministic")
    if provider == "deterministic":
        return DeterministicResponder()
    raise RuntimeError(f"Provedor de atendimento não configurado: {provider}")
