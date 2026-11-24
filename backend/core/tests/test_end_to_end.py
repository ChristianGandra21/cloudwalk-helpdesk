"""Teste ponta a ponta: canal -> help desk -> webhook -> broker -> barramento -> agente -> broker -> API.

Usa o servidor HTTP real do Django (LiveServerTestCase) e o broker/agente reais do pacote
`integration/`, com o barramento em memória no lugar do Kafka.
"""

import json
import sys
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen

from django.db import close_old_connections, connection
from django.test import LiveServerTestCase, override_settings

from core.management.commands.deliver_webhooks import deliver_batch
from core.models import AuditEntry, Handoff, Message, OutboxEvent
from core.tests.helpers import AGENT_TOKEN, CHANNEL_TOKEN, TEST_SETTINGS, WEBHOOK_SECRET

INTEGRATION_DIR = Path(__file__).resolve().parents[3] / "integration"
if INTEGRATION_DIR.exists() and str(INTEGRATION_DIR) not in sys.path:
    sys.path.insert(0, str(INTEGRATION_DIR))

try:
    from helpdesk_integration.config import BrokerConfig, FaultConfig
    from helpdesk_integration.local_stack import start_local_stack
    from helpdesk_integration.agent.llm import DraftWriter
except ImportError:  # pragma: no cover - imagem do backend não inclui o pacote de integração
    start_local_stack = None


class Dispatcher(threading.Thread):
    """Roda o entregador de webhooks em segundo plano, como o serviço webhook-dispatcher."""

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url = url
        self.stop = threading.Event()

    def run(self):
        try:
            while not self.stop.is_set():
                delivered, failed = deliver_batch(url=self.url, secret=WEBHOOK_SECRET, timeout=5, max_attempts=50)
                if failed:
                    # acelera o backoff no teste
                    OutboxEvent.objects.filter(published_at__isnull=True).update(next_attempt_at=None)
                if not delivered:
                    time.sleep(0.05)
        finally:
            close_old_connections()
            connection.close()


@override_settings(**TEST_SETTINGS)
class EndToEndTests(LiveServerTestCase):
    def setUp(self):
        if start_local_stack is None:
            self.skipTest("pacote integration/ indisponível")

    def start_stack(self, **faults):
        config = BrokerConfig(host="127.0.0.1", port=0, signing_secret=WEBHOOK_SECRET, helpdesk_url=self.live_server_url,
                              agent_api_token=AGENT_TOKEN, faults=FaultConfig(**faults))
        bus, broker, agents = start_local_stack(config, agent_workers=2, action_workers=2, writer=DraftWriter(), seed=42)
        dispatcher = Dispatcher(f"http://127.0.0.1:{config.port}/webhooks/helpdesk")
        dispatcher.start()

        def cleanup():
            dispatcher.stop.set()
            dispatcher.join(5)
            broker.stop()
            for agent in agents:
                agent.stop()

        self.addCleanup(cleanup)
        return broker, agents

    def inbound(self, channel, body):
        request = Request(
            f"{self.live_server_url}/api/channels/{channel}/inbound",
            data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {CHANNEL_TOKEN}"},
        )
        with urlopen(request, timeout=10) as response:
            return json.loads(response.read())

    def wait_terminal(self, message_ids, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            done = set(
                AuditEntry.objects.filter(action__in=["assistant.replied", "assistant.escalated"])
                .values_list("details__source_message_id", flat=True)
            )
            if set(message_ids) <= done:
                return True
            time.sleep(0.1)
        return False

    def test_reply_and_escalation_flow(self):
        self.start_stack()
        reply = self.inbound("whatsapp", {"from": "+5511900000001", "text": "Quando cai meu repasse?", "brand": "InfinitePay"})
        escalate = self.inbound("email", {"from": "loja@example.com", "subject": "Ajuda", "body": "Quero falar com um atendente", "brand": "JIM"})
        self.assertTrue(self.wait_terminal([reply["message_id"], escalate["message_id"]]))

        answer = Message.objects.get(in_reply_to=reply["message_id"])
        self.assertEqual(answer.author, Message.Author.ASSISTANT)
        self.assertIn("repasse", answer.content)

        handoff = Handoff.objects.get(conversation_id=escalate["conversation_id"])
        self.assertTrue(handoff.requested_by.startswith("assistant:"))
        self.assertIn("pediu atendimento humano", handoff.summary)
        self.assertEqual(handoff.context["messages"][0]["author"], "customer")

        # Memória: a segunda mensagem do mesmo cliente chega ao agente com o histórico
        follow = self.inbound("whatsapp", {"from": "+5511900000001", "text": "E a taxa do débito?", "brand": "InfinitePay"})
        self.assertEqual(follow["conversation_id"], reply["conversation_id"])
        self.assertTrue(self.wait_terminal([follow["message_id"]]))
        event = OutboxEvent.objects.filter(topic="message.received", payload__message_id=follow["message_id"]).get()
        self.assertEqual(len(event.payload["context"]["messages"]), 3)

    def test_exactly_one_outcome_per_message_under_faults(self):
        broker, agents = self.start_stack(webhook_503_rate=0.3, publish_duplicate_rate=0.3,
                                          action_duplicate_rate=0.3, agent_crash_rate=0.3)
        texts = ["Quando cai meu repasse?", "Qual a taxa do crédito?", "quero falar com um atendente", "minha maquininha não liga"]
        ids = [
            self.inbound("web", {"customer_id": f"loja-{index}", "text": texts[index % len(texts)], "brand": "InfinitePay"})["message_id"]
            for index in range(24)
        ]
        self.assertTrue(self.wait_terminal(ids, timeout=60), "nem todas as mensagens tiveram desfecho")
        for message_id in ids:
            outcomes = AuditEntry.objects.filter(
                action__in=["assistant.replied", "assistant.escalated"], details__source_message_id=message_id
            ).count()
            self.assertEqual(outcomes, 1, message_id)
            self.assertLessEqual(Message.objects.filter(in_reply_to=message_id).count(), 1)
        stats = broker.stats.snapshot()
        self.assertGreater(stats["webhooks_injected_503"], 0)
        self.assertGreater(stats["duplicates_published"] + stats["actions_duplicate_injected"], 0)
        self.assertGreater(sum(agent.stats["simulated_crashes"] for agent in agents), 0)
