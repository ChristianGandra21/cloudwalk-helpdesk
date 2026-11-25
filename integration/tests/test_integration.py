import json
import random
import uuid

import pytest

from helpdesk_integration import signing
from helpdesk_integration.agent.policy import decide, normalize
from helpdesk_integration.agent.worker import AgentWorker, build_action, validate_event, InvalidEvent
from helpdesk_integration.broker import Broker
from helpdesk_integration.bus import BusError, MemoryBus
from helpdesk_integration.config import (
    TOPIC_AGENT_ACTIONS, TOPIC_DEAD_LETTER, TOPIC_EVENTS, TOPIC_INCOMING, BrokerConfig, FaultConfig,
)

SECRET = "s3cret"


def event(content="Quando cai meu repasse?", priority=3, category="payments", messages=None, previous=None, **extra):
    data = {
        "event_id": str(uuid.uuid4()), "event_type": "message.received", "conversation_id": str(uuid.uuid4()),
        "message_id": str(uuid.uuid4()), "content": content, "brand": "InfinitePay", "channel": "whatsapp",
        "priority": priority, "category": category,
        "context": {"customer": {"id": "cliente-x", "previous_conversations": previous or []},
                    "messages": messages or [{"author": "customer", "content": content}]},
    }
    data.update(extra)
    return data


# ------------------------------------------------------------------ política do agente
@pytest.mark.parametrize("text,expected_type,rule", [
    ("Quando cai meu repasse?", "reply", "A1_repasse"),
    ("Qual a taxa do crédito?", "reply", "A1_taxas"),
    ("A maquininha não liga", "reply", "A1_dispositivo"),
    ("Minha venda foi recusada", "reply", "A1_transacao"),
    ("Quero falar com um atendente", "escalate", "R1_pedido_humano"),
    ("Acho que é golpe, não reconheço essa compra", "escalate", "R2_seguranca_fraude"),
    ("Preciso de estorno de uma venda", "escalate", "R3_operacao_restrita"),
    ("Vou abrir reclamação no Procon", "escalate", "R4_reclamacao_formal"),
    ("Obrigado, resolvido!", "reply", "C1_encerramento"),
    ("oi", "reply", "A0_esclarecimento"),
])
def test_policy_rules(text, expected_type, rule):
    decision = decide(event(text))
    assert (decision.type, decision.rule) == (expected_type, rule)


def test_priority_5_escalates():
    assert decide(event("preciso de ajuda", priority=5)).rule == "R5_prioridade_critica"


def test_many_turns_escalate():
    messages = [{"author": "customer", "content": f"msg {i}"} for i in range(4)]
    assert decide(event("e a taxa?", messages=messages)).rule == "R6_sem_resolucao"


def test_recurrence_uses_customer_memory():
    previous = [{"category": "payments", "had_handoff": True}]
    assert decide(event("minha venda", previous=previous)).rule == "R7_recorrencia"
    previous = [{"category": "device", "had_handoff": True}]
    assert decide(event("minha venda", previous=previous)).rule == "A1_transacao"


def test_unclear_intent_after_clarification_escalates():
    messages = [
        {"author": "customer", "content": "oi"},
        {"author": "assistant", "content": "Pode me contar com um pouco mais de detalhe o que aconteceu?"},
        {"author": "customer", "content": "não sei"},
    ]
    assert decide(event("não sei", messages=messages)).rule == "R8_intencao_nao_identificada"


def test_tools_are_deterministic_per_customer():
    first = build_action(event("Quando cai meu repasse?"))
    second = build_action(event("Quando cai meu repasse?"))
    assert first["content"] == second["content"]
    assert first["decision"]["tools"] == ["consultar_repasse"]


def test_action_id_is_stable_for_same_event():
    data = event()
    assert build_action(data)["action_id"] == build_action(data)["action_id"]


def test_normalize_removes_accents():
    assert normalize("Não RECONHEÇO") == "nao reconheco"


def test_validate_event():
    with pytest.raises(InvalidEvent):
        validate_event(b"not json")
    with pytest.raises(InvalidEvent):
        validate_event(json.dumps({"event_type": "message.received"}).encode())


# ------------------------------------------------------------------ barramento
def test_memory_bus_redelivers_after_rewind_and_resumes_from_commit():
    bus = MemoryBus(partitions=2)
    bus.produce("t", "k", b"1")
    bus.produce("t", "k", b"2")
    consumer = bus.consumer("g", ["t"])
    first = consumer.poll(0.1)
    consumer.rewind(first)
    again = consumer.poll(0.1)
    assert again.value == first.value == b"1"
    consumer.commit(again)
    restarted = bus.consumer("g", ["t"])
    assert restarted.poll(0.1).value == b"2"


def test_memory_bus_group_members_split_partitions():
    bus = MemoryBus(partitions=4)
    for index in range(20):
        bus.produce("t", f"k{index}", str(index).encode())
    seen = []
    for member in range(2):
        consumer = bus.consumer("g", ["t"], member=member, members=2)
        while (message := consumer.poll(0.01)) is not None:
            seen.append(message.value)
    assert sorted(seen, key=int) == [str(i).encode() for i in range(20)]


# ------------------------------------------------------------------ broker
def signed(payload):
    body = json.dumps(payload).encode()
    return body, signing.sign(SECRET, body)


def make_broker(bus, **faults):
    return Broker(bus, BrokerConfig(signing_secret=SECRET, faults=FaultConfig(**faults)), rng=random.Random(1))


def test_broker_rejects_bad_signature():
    broker = make_broker(MemoryBus())
    body, _ = signed(event())
    assert broker.handle_webhook(body, "t=1,v1=abc")[0] == 401


def test_broker_routes_by_event_type():
    bus = MemoryBus()
    broker = make_broker(bus)
    assert broker.handle_webhook(*signed(event()))[0] == 202
    assert broker.handle_webhook(*signed({"event_type": "conversation.escalated", "event_id": "e", "conversation_id": "c"}))[0] == 202
    assert len(bus.messages(TOPIC_INCOMING)) == 1
    assert len(bus.messages(TOPIC_EVENTS)) == 1


def test_broker_returns_503_when_kafka_fails():
    class Down(MemoryBus):
        def produce(self, *args, **kwargs):
            raise BusError("sem líder")

    assert make_broker(Down()).handle_webhook(*signed(event()))[0] == 503


def test_broker_fault_injection_503_and_duplicates():
    bus = MemoryBus()
    broker = make_broker(bus, webhook_503_rate=1.0)
    assert broker.handle_webhook(*signed(event()))[0] == 503
    broker = make_broker(bus, publish_duplicate_rate=1.0)
    broker.handle_webhook(*signed(event()))
    assert len(bus.messages(TOPIC_INCOMING)) == 2


def test_action_relay_retries_5xx_and_dead_letters_4xx():
    bus = MemoryBus(partitions=1)
    broker = make_broker(bus)
    responses = [503, 200, 422]
    posted = []

    def fake_post(body):
        posted.append(body)
        return responses.pop(0)

    broker._post_action = fake_post
    bus.produce(TOPIC_AGENT_ACTIONS, "c", b'{"a":1}')
    bus.produce(TOPIC_AGENT_ACTIONS, "c", b'{"a":2}')
    import threading

    thread = threading.Thread(target=broker.run_action_relay, kwargs={"poll_timeout": 0.05})
    thread.start()
    import time

    deadline = time.time() + 5
    while time.time() < deadline and bus.lag("broker-action-relay", TOPIC_AGENT_ACTIONS):
        time.sleep(0.05)
    broker._stop.set()
    thread.join()
    assert posted == [b'{"a":1}', b'{"a":1}', b'{"a":2}']
    assert [m.value for m in bus.messages(TOPIC_DEAD_LETTER)] == [b'{"a":2}']
    assert broker.stats.snapshot()["actions_retried"] == 1


# ------------------------------------------------------------------ agente
def test_agent_crash_before_commit_republishes_same_action_id():
    bus = MemoryBus(partitions=1)
    agent = AgentWorker(bus, faults=FaultConfig(agent_crash_rate=1.0), rng=random.Random(0))
    data = event()
    bus.produce(TOPIC_INCOMING, data["conversation_id"], json.dumps(data).encode())
    consumer = bus.consumer("ai-agent-mock", [TOPIC_INCOMING])
    message = consumer.poll(0.1)
    with pytest.raises(Exception):
        agent.handle(message)
    agent.faults = FaultConfig()
    agent.handle(message)
    actions = [json.loads(m.value) for m in bus.messages(TOPIC_AGENT_ACTIONS)]
    assert len(actions) == 2 and actions[0]["action_id"] == actions[1]["action_id"]


def test_agent_sends_invalid_events_to_dead_letter():
    bus = MemoryBus(partitions=1)
    bus.produce(TOPIC_INCOMING, "x", b"{broken")
    agent = AgentWorker(bus)
    message = bus.consumer("g", [TOPIC_INCOMING]).poll(0.1)
    agent.handle(message)
    assert len(bus.messages(TOPIC_DEAD_LETTER)) == 1
    assert agent.stats["invalid"] == 1


def test_consumers_survive_poll_errors():
    """Um erro de leitura do Kafka não pode matar a thread do agente nem a do relay de ações."""
    class FlakyBus(MemoryBus):
        def consumer(self, group, topics, member=0, members=1):
            inner = super().consumer(group, topics, member, members)
            state = {"failed": False}
            original = inner.poll

            def poll(timeout):
                if not state["failed"]:
                    state["failed"] = True
                    raise BusError("broker reiniciando")
                return original(timeout)

            inner.poll = poll
            return inner

    import time

    bus = FlakyBus(partitions=1)
    data = event()
    bus.produce(TOPIC_INCOMING, data["conversation_id"], json.dumps(data).encode())
    agent = AgentWorker(bus).start()
    deadline = time.time() + 6
    while time.time() < deadline and not bus.messages(TOPIC_AGENT_ACTIONS):
        time.sleep(0.05)
    agent.stop()
    assert len(bus.messages(TOPIC_AGENT_ACTIONS)) == 1
