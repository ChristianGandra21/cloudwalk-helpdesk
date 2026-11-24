import os
from dataclasses import dataclass, field

# Tópicos (criados pelo serviço broker-init do Compose)
TOPIC_INCOMING = "helpdesk.incoming"          # mensagens de clientes -> atendente de IA
TOPIC_OUTGOING = "helpdesk.outgoing"          # respostas -> adaptadores de canal
TOPIC_EVENTS = "helpdesk.events"              # demais eventos (ex.: conversation.escalated)
TOPIC_AGENT_ACTIONS = "agent.actions"         # decisões do atendente -> broker -> API do help desk
TOPIC_DEAD_LETTER = "helpdesk.dead-letter"    # eventos inválidos / ações rejeitadas

EVENT_ROUTES = {
    "message.received": TOPIC_INCOMING,
    "message.sent": TOPIC_OUTGOING,
}


def _rate(name):
    value = float(os.getenv(name, "0") or 0)
    return min(max(value, 0.0), 1.0)


@dataclass
class FaultConfig:
    """Injeção de falhas para o experimento (desligada por padrão)."""

    webhook_503_rate: float = 0.0        # broker recusa o webhook (o help desk deve tentar de novo)
    publish_duplicate_rate: float = 0.0  # broker publica o evento 2x no Kafka (reentrega ao agente)
    action_duplicate_rate: float = 0.0   # broker entrega a mesma ação 2x à API
    agent_crash_rate: float = 0.0        # agente "cai" após publicar a ação e antes do commit

    @classmethod
    def from_env(cls):
        return cls(
            webhook_503_rate=_rate("FAULT_WEBHOOK_503_RATE"),
            publish_duplicate_rate=_rate("FAULT_PUBLISH_DUPLICATE_RATE"),
            action_duplicate_rate=_rate("FAULT_ACTION_DUPLICATE_RATE"),
            agent_crash_rate=_rate("FAULT_AGENT_CRASH_RATE"),
        )

    def as_dict(self):
        return dict(self.__dict__)

    def enabled(self):
        return any(self.__dict__.values())


@dataclass
class BrokerConfig:
    host: str = "0.0.0.0"
    port: int = 8090
    signing_secret: str = "local-webhook-secret-change-me"
    helpdesk_url: str = "http://backend:8000"
    agent_api_token: str = "local-agent-token-change-me"
    http_timeout: float = 5.0
    faults: FaultConfig = field(default_factory=FaultConfig)
    admin_enabled: bool = False  # habilita POST /admin/faults (somente para o experimento)

    @classmethod
    def from_env(cls):
        return cls(
            host=os.getenv("BROKER_HOST", "0.0.0.0"),
            port=int(os.getenv("BROKER_PORT", "8090")),
            signing_secret=os.getenv("WEBHOOK_SIGNING_SECRET", "local-webhook-secret-change-me"),
            helpdesk_url=os.getenv("HELPDESK_API_URL", "http://backend:8000").rstrip("/"),
            agent_api_token=os.getenv("AGENT_API_TOKEN", "local-agent-token-change-me"),
            http_timeout=float(os.getenv("BROKER_HTTP_TIMEOUT_SECONDS", "5")),
            faults=FaultConfig.from_env(),
            admin_enabled=os.getenv("BROKER_ADMIN_ENABLED", "0") == "1",
        )
