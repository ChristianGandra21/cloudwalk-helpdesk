import uuid

from django.test import TestCase, override_settings

from core.models import AuditEntry, Conversation, Customer, Message, OutboxEvent, Queue
from core.routing import choose_queue, classify_message
from core.sanitization import redact_sensitive_data
from core.services import request_handoff
from core.tests.helpers import CHANNEL_TOKEN, TEST_SETTINGS, new_message, post_json


class TriageTests(TestCase):
    def test_classify_priority_and_category(self):
        self.assertEqual(classify_message("Fraude no meu cartão"), ("payments", 5))
        self.assertEqual(classify_message("urgente: minha maquininha está parada"), ("device", 4))
        self.assertEqual(classify_message("quero saber do pix"), ("transfers", 3))
        self.assertEqual(classify_message("olá"), ("other", 3))

    def test_queue_by_brand_category_and_priority(self):
        self.assertEqual(choose_queue(brand="JIM", category="payments", priority=3).name, "JIM · Payments")
        self.assertEqual(choose_queue(brand="InfinitePay", category="payments", priority=3).name, "InfinitePay · Pagamentos")
        self.assertEqual(choose_queue(brand="JIM", category="payments", priority=5).name, "Urgências · Prioridade alta")
        self.assertEqual(choose_queue(brand="InfinitePay", category="device", priority=3).name, "Dispositivos · Maquininha")
        self.assertEqual(choose_queue(brand="Outra", category="other", priority=1).name, "Triagem geral")

    def test_queue_edits_change_routing_without_deploy(self):
        Queue.objects.filter(name="JIM · Payments").update(active=False)
        self.assertEqual(choose_queue(brand="JIM", category="payments", priority=3).name, "Triagem geral")
        Queue.objects.create(name="JIM · VIP", brand="JIM", team="VIP", category="payments", routing_order=1)
        self.assertEqual(choose_queue(brand="JIM", category="payments", priority=3).name, "JIM · VIP")


class IntakeTests(TestCase):
    def test_message_creates_webhook_with_context_and_audit(self):
        conversation, message, created = new_message("Quando cai meu repasse?", customer_ref="+5511999990000")
        self.assertTrue(created)
        event = OutboxEvent.objects.get(topic="message.received")
        self.assertEqual(event.payload["message_id"], str(message.id))
        self.assertEqual(event.payload["context"]["messages"][-1]["content"], "Quando cai meu repasse?")
        self.assertEqual(event.payload["queue_id"], str(conversation.assigned_queue_id))
        actions = list(conversation.audit_entries.values_list("action", flat=True))
        self.assertEqual(actions, ["message.received", "queue.routed", "webhook.enqueued"])

    def test_idempotency_key_prevents_duplicates(self):
        key = uuid.uuid4()
        from core.services import enqueue_incoming_message

        first = enqueue_incoming_message(content="oi", idempotency_key=key)
        second = enqueue_incoming_message(content="oi", idempotency_key=key)
        self.assertFalse(second[2])
        self.assertEqual(first[1].id, second[1].id)
        self.assertEqual(Message.objects.count(), 1)
        self.assertEqual(OutboxEvent.objects.count(), 1)

    def test_same_customer_continues_open_conversation_and_keeps_memory(self):
        first, _, _ = new_message("Minha maquininha não liga", customer_ref="cliente-1")
        second, _, _ = new_message("Continua sem ligar", customer_ref="cliente-1")
        self.assertEqual(first.id, second.id)
        self.assertEqual(Customer.objects.count(), 1)
        Conversation.objects.filter(pk=first.id).update(status=Conversation.Status.RESOLVED)
        third, _, _ = new_message("Agora é sobre taxa", customer_ref="cliente-1")
        self.assertNotEqual(third.id, first.id)
        payload = OutboxEvent.objects.filter(topic="message.received").latest("created_at").payload
        history = payload["context"]["customer"]["previous_conversations"]
        self.assertEqual(history[0]["conversation_id"], str(first.id))
        self.assertEqual(history[0]["category"], "device")

    def test_priority_never_decreases_inside_conversation(self):
        conversation, _, _ = new_message("urgente, conta bloqueada", customer_ref="c2")
        conversation, _, _ = new_message("e a taxa?", customer_ref="c2")
        self.assertEqual(conversation.priority, 4)

    def test_human_assigned_conversation_does_not_notify_agent(self):
        conversation, _, _ = new_message("oi", customer_ref="c3")
        request_handoff(conversation_id=conversation.id, reason="teste")
        before = OutboxEvent.objects.filter(topic="message.received").count()
        new_message("ainda aí?", customer_ref="c3")
        self.assertEqual(OutboxEvent.objects.filter(topic="message.received").count(), before)
        self.assertTrue(AuditEntry.objects.filter(action="assistant.not_notified_human_assignment").exists())

    def test_sensitive_data_is_redacted_before_storage_and_webhook(self):
        _, message, _ = new_message("meu cpf é 529.982.247-25 e email ana@example.com")
        self.assertNotIn("529.982.247-25", message.content)
        payload = OutboxEvent.objects.get(topic="message.received").payload
        self.assertNotIn("ana@example.com", str(payload))
        self.assertEqual(redact_sensitive_data("4111 1111 1111 1111")[1], ["payment_card"])


@override_settings(**TEST_SETTINGS)
class ChannelInboundTests(TestCase):
    url = "/api/channels/{}/inbound"

    def post(self, channel, data, token=CHANNEL_TOKEN):
        return post_json(self.client, self.url.format(channel), data, HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_rejects_invalid_token(self):
        response = self.post("whatsapp", {"from": "+55", "text": "oi"}, token="errado")
        self.assertEqual(response.status_code, 401)

    def test_email_subject_and_body_are_combined(self):
        response = self.post("email", {"from": "lojista@example.com", "subject": "Taxas", "body": "Qual a taxa do débito?", "brand": "InfinitePay"})
        self.assertEqual(response.status_code, 202)
        message = Message.objects.get()
        self.assertIn("Taxas", message.content)
        self.assertEqual(message.conversation.channel, "email")
        self.assertIsNotNone(message.conversation.customer_id)

    def test_provider_message_id_makes_redelivery_idempotent(self):
        body = {"from": "+5511988887777", "text": "oi", "message_id": "wamid.123"}
        first = self.post("whatsapp", body)
        second = self.post("whatsapp", body)
        self.assertEqual(first.status_code, 202)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(Message.objects.count(), 1)

    def test_validation_and_unknown_channel(self):
        self.assertEqual(self.post("whatsapp", {"text": "sem remetente"}).status_code, 400)
        self.assertEqual(self.post("telegram", {"from": "x", "text": "oi"}).status_code, 404)

    @override_settings(INBOUND_MESSAGES_PER_CUSTOMER_PER_MINUTE=2)
    def test_rate_limit_per_customer(self):
        statuses = [self.post("web", {"customer_id": "loja-1", "text": f"msg {i}"}).status_code for i in range(3)]
        self.assertEqual(statuses[-1], 429)

    def test_customer_identifier_is_not_stored_in_clear(self):
        self.post("whatsapp", {"from": "+5511977776666", "text": "oi"})
        customer = Customer.objects.get()
        self.assertNotIn("977776666", customer.ref_hash)
        self.assertEqual(len(customer.ref_hash), 64)
