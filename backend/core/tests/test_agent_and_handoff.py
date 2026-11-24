from django.test import TestCase, override_settings

from core.models import AuditEntry, Conversation, Handoff, Message, OutboxEvent, UserProfile
from core.services import request_handoff
from core.tests.helpers import (
    AGENT_TOKEN, TEST_SETTINGS, action_payload, logged_client, make_user, new_message, post_json, queue,
)


@override_settings(**TEST_SETTINGS)
class AgentActionApiTests(TestCase):
    url = "/api/agent/actions"

    def send(self, payload, token=AGENT_TOKEN):
        return post_json(self.client, self.url, payload, HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_requires_agent_token(self):
        conversation, message, _ = new_message()
        self.assertEqual(self.send(action_payload(conversation, message), token="x").status_code, 401)

    def test_reply_is_applied_once_and_generates_outgoing_event(self):
        conversation, message, _ = new_message()
        payload = action_payload(conversation, message)
        first = self.send(payload)
        second = self.send(payload)
        self.assertEqual(first.json()["status"], "applied")
        self.assertEqual(second.json()["status"], "duplicate")
        replies = Message.objects.filter(author=Message.Author.ASSISTANT)
        self.assertEqual(replies.count(), 1)
        self.assertEqual(replies.get().in_reply_to, message.id)
        self.assertEqual(OutboxEvent.objects.filter(topic="message.sent").count(), 1)
        audit = AuditEntry.objects.get(action="assistant.replied")
        self.assertEqual(audit.details["rule"], "A1_repasse")
        self.assertEqual(audit.details["tools"], ["consultar_repasse"])
        self.assertTrue(audit.details["actor"].startswith("assistant:"))
        conversation.refresh_from_db()
        self.assertEqual(conversation.status, Conversation.Status.WAITING)

    def test_escalation_creates_handoff_with_summary_context_and_reason(self):
        conversation, message, _ = new_message("quero falar com um atendente", customer_ref="c-esc")
        response = self.send(action_payload(
            conversation, message, type="escalate", content="Vou transferir você.",
            reason="Cliente pediu atendimento humano.", summary="Resumo gerado pelo agente.",
            decision={"intent": "outro", "rule": "R1_pedido_humano"},
        ))
        self.assertEqual(response.status_code, 200)
        handoff = Handoff.objects.get()
        self.assertTrue(handoff.requested_by.startswith("assistant:"))
        self.assertIn("Cliente pediu atendimento humano.", handoff.summary)
        self.assertIn("Resumo gerado pelo agente.", handoff.summary)
        authors = [item["author"] for item in handoff.context["messages"]]
        self.assertEqual(authors[:2], ["customer", "assistant"])
        conversation.refresh_from_db()
        self.assertEqual(conversation.assigned_to, Conversation.Assignee.HUMAN)
        self.assertTrue(AuditEntry.objects.filter(action="assistant.escalated", details__rule="R1_pedido_humano").exists())
        self.assertTrue(OutboxEvent.objects.filter(topic="conversation.escalated").exists())

    def test_late_action_is_skipped_when_human_took_over(self):
        conversation, message, _ = new_message()
        request_handoff(conversation_id=conversation.id, reason="operador")
        response = self.send(action_payload(conversation, message))
        self.assertEqual(response.json()["status"], "skipped")
        self.assertFalse(Message.objects.filter(author=Message.Author.ASSISTANT).exists())

    def test_close_conversation(self):
        conversation, message, _ = new_message("obrigado, resolvido")
        self.send(action_payload(conversation, message, close_conversation=True))
        conversation.refresh_from_db()
        self.assertEqual(conversation.status, Conversation.Status.RESOLVED)

    def test_invalid_actions_return_422(self):
        conversation, message, _ = new_message()
        other, other_message, _ = new_message("outra")
        self.assertEqual(self.send({"type": "reply"}).status_code, 422)
        self.assertEqual(self.send(action_payload(conversation, message, type="delete")).status_code, 422)
        self.assertEqual(self.send(action_payload(conversation, other_message)).status_code, 422)
        self.assertEqual(self.send(action_payload(conversation, message, content="")).status_code, 422)


@override_settings(**TEST_SETTINGS)
class HandoffQueueTests(TestCase):
    def setUp(self):
        self.admin = make_user("admin", superuser=True)
        self.analyst = make_user("ana", brands=["InfinitePay"], queues=[queue("InfinitePay · Pagamentos"), queue("Urgências · Prioridade alta")])
        self.other = make_user("bob", brands=["JIM"], queues=[queue("JIM · Payments")])

    def _escalated(self, content, brand="InfinitePay"):
        conversation, _, _ = new_message(content, brand=brand)
        request_handoff(conversation_id=conversation.id, reason="teste")
        return conversation

    def test_list_is_ordered_by_priority_then_age(self):
        low = self._escalated("dúvida sobre pagamento")
        high = self._escalated("fraude no pagamento")
        items = logged_client(self.admin).get("/api/handoffs").json()["items"]
        self.assertEqual([item["conversation"]["id"] for item in items], [str(high.id), str(low.id)])

    def test_claim_next_respects_scope_and_priority(self):
        self._escalated("dúvida sobre pagamento")
        urgent = self._escalated("fraude no pagamento")
        self._escalated("payment issue", brand="JIM")
        response = post_json(logged_client(self.analyst), "/api/handoffs/next", {})
        self.assertEqual(response.json()["conversation_id"], str(urgent.id))
        handoff = Handoff.objects.get(conversation=urgent)
        self.assertEqual(handoff.claimed_by, "ana")
        # Analista da JIM não vê escalas da InfinitePay
        items = logged_client(self.other).get("/api/handoffs").json()["items"]
        self.assertTrue(all(item["conversation"]["brand"] == "JIM" for item in items))

    def test_operator_handoff_records_requester(self):
        conversation, _, _ = new_message("pagamento")
        response = post_json(logged_client(self.analyst), f"/api/conversations/{conversation.id}/handoff", {"reason": "cliente irritado"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["handoff"]["requested_by"], "operator:ana")

    def test_full_human_cycle_preserves_history(self):
        conversation = self._escalated("pagamento recusado")
        client = logged_client(self.analyst)
        handoff = Handoff.objects.get(conversation=conversation)
        self.assertEqual(post_json(client, f"/api/handoffs/{handoff.id}/claim", {}).status_code, 200)
        self.assertEqual(post_json(client, f"/api/conversations/{conversation.id}/replies", {"content": "Olá, sou a Ana."}).status_code, 201)
        self.assertEqual(post_json(client, f"/api/conversations/{conversation.id}/resolve", {}).status_code, 200)
        authors = list(conversation.messages.values_list("author", flat=True))
        self.assertEqual(authors, ["customer", "system", "analyst", "system"])
        self.assertEqual(OutboxEvent.objects.filter(topic="message.sent").count(), 1)

    def test_service_agent_role_cannot_claim(self):
        agent = make_user("svc", role=UserProfile.Role.AGENT, brands=["InfinitePay"], queues=[queue("InfinitePay · Pagamentos")])
        self._escalated("pagamento")
        self.assertEqual(post_json(logged_client(agent), "/api/handoffs/next", {}).status_code, 403)

    def test_metrics_endpoint(self):
        self._escalated("pagamento")
        data = logged_client(self.admin).get("/api/metrics").json()
        self.assertEqual(data["handoffs"]["pending"], 1)
        self.assertGreaterEqual(data["webhooks"]["backlog"], 1)
        self.assertEqual(logged_client(self.analyst).get("/api/metrics").status_code, 403)
