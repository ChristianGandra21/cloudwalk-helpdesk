"""Atendente de IA simulado: consome helpdesk.incoming e publica decisões em agent.actions.

O agente não acessa o banco do help desk: recebe o evento (com contexto e memória do cliente)
pelo Kafka e devolve a ação pelo broker, que chama a API como um usuário de serviço.
O action_id é derivado do event_id (UUIDv5): reprocessar o mesmo evento gera a mesma ação,
e o help desk descarta a duplicata.
"""

from __future__ import annotations

import json
import logging
import random
import threading
import time
import uuid

from helpdesk_integration.agent.llm import DraftWriter
from helpdesk_integration.agent.policy import decide
from helpdesk_integration.bus import Bus, BusError
from helpdesk_integration.config import TOPIC_AGENT_ACTIONS, TOPIC_DEAD_LETTER, TOPIC_INCOMING, FaultConfig

logger = logging.getLogger("agent")
ACTION_NAMESPACE = uuid.UUID("6f1c2a52-6a4e-4a1b-9a50-1d9b7c0c4a11")


class InvalidEvent(ValueError):
    pass


class SimulatedCrash(RuntimeError):
    pass


def validate_event(raw: bytes) -> dict:
    try:
        event = json.loads(raw)
    except (UnicodeDecodeError, ValueError) as error:
        raise InvalidEvent(f"JSON inválido: {error}")
    if not isinstance(event, dict) or event.get("event_type") != "message.received":
        raise InvalidEvent("Tipo de evento não suportado.")
    for name in ("event_id", "conversation_id", "message_id", "content"):
        if not event.get(name):
            raise InvalidEvent(f"Campo obrigatório ausente: {name}.")
    if not isinstance(event["content"], str) or len(event["content"]) > 4000:
        raise InvalidEvent("Conteúdo inválido.")
    return event


def build_action(event: dict, writer=None) -> dict:
    writer = writer or DraftWriter()
    started = time.perf_counter()
    decision = decide(event)
    content, writer_meta = decision.content, {"provider": "deterministic", "mode": "deterministic"}
    if decision.type == "reply" and decision.rule != "C1_encerramento":
        content, writer_meta = writer.write(
            decision.content, tool_results=decision.tool_results, history=(event.get("context") or {}).get("messages"),
        )
    return {
        "action_id": str(uuid.uuid5(ACTION_NAMESPACE, str(event["event_id"]))),
        "source_event_id": event["event_id"],
        "conversation_id": event["conversation_id"],
        "message_id": event["message_id"],
        "type": decision.type,
        "content": content,
        "reason": decision.reason,
        "summary": decision.summary,
        "close_conversation": decision.close_conversation,
        "decision": {
            **decision.metadata(),
            **writer_meta,
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        },
    }


class AgentWorker:
    def __init__(self, bus: Bus, *, writer=None, faults: FaultConfig | None = None, rng=None,
                 group="ai-agent-mock", member=0, members=1):
        self.bus = bus
        self.writer = writer or DraftWriter()
        self.faults = faults or FaultConfig()
        self.rng = rng or random.Random()
        self.group, self.member, self.members = group, member, members
        self.stats = {"processed": 0, "invalid": 0, "simulated_crashes": 0, "transient_errors": 0}
        self._stop = threading.Event()

    def handle(self, message) -> None:
        """Processa uma mensagem do Kafka. Levanta exceção para falhas transitórias."""
        try:
            event = validate_event(message.value)
        except InvalidEvent as error:
            logger.error("Evento inválido enviado à DLQ: %s", error)
            self.stats["invalid"] += 1
            self.bus.produce(TOPIC_DEAD_LETTER, message.key.decode() if message.key else None, message.value)
            return
        action = build_action(event, self.writer)
        self.bus.produce(TOPIC_AGENT_ACTIONS, event["conversation_id"], json.dumps(action, ensure_ascii=False).encode())
        if self.rng.random() < self.faults.agent_crash_rate:
            # Simula queda depois de publicar e antes de confirmar o offset: o evento será relido.
            self.stats["simulated_crashes"] += 1
            raise SimulatedCrash("queda simulada antes do commit")
        self.stats["processed"] += 1

    def run(self, poll_timeout=0.5):
        consumer = self.bus.consumer(self.group, [TOPIC_INCOMING], member=self.member, members=self.members)
        try:
            while not self._stop.is_set():
                try:
                    message = consumer.poll(poll_timeout)
                except BusError as error:
                    logger.error("Falha ao ler do Kafka (%s); nova tentativa em 2 s.", error)
                    self._stop.wait(2.0)
                    continue
                if message is None:
                    continue
                try:
                    self.handle(message)
                except SimulatedCrash:
                    consumer.rewind(message)
                    continue
                except (BusError, OSError) as error:
                    self.stats["transient_errors"] += 1
                    logger.warning("Falha transitória (%s); relendo a mensagem.", error)
                    consumer.rewind(message)
                    self._stop.wait(1.0)
                    continue
                consumer.commit(message)
        finally:
            consumer.close()

    def start(self):
        thread = threading.Thread(target=self.run, name=f"agent-{self.member}", daemon=True)
        thread.start()
        self._thread = thread
        return self

    def stop(self):
        self._stop.set()
        if getattr(self, "_thread", None):
            self._thread.join(timeout=5)
