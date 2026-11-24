import json
from datetime import timedelta
from urllib.error import URLError

from django.test import TestCase, override_settings
from django.utils import timezone

from core.management.commands.deliver_webhooks import deliver_batch
from core.models import AuditEntry, OutboxEvent
from core.tests.helpers import TEST_SETTINGS, WEBHOOK_SECRET, new_message
from core.webhooks import sign, verify


class Recorder:
    def __init__(self, fail_times=0, status=202):
        self.calls = []
        self.fail_times = fail_times
        self.status = status

    def __call__(self, url, payload, *, secret, timeout):
        self.calls.append(payload)
        body = json.dumps(payload).encode()
        assert verify(secret, body, sign(secret, body))
        if self.fail_times:
            self.fail_times -= 1
            raise URLError("broker fora do ar")
        return self.status


@override_settings(**TEST_SETTINGS)
class WebhookDeliveryTests(TestCase):
    def test_signature_roundtrip_and_tamper_detection(self):
        body = b'{"a":1}'
        header = sign(WEBHOOK_SECRET, body)
        self.assertTrue(verify(WEBHOOK_SECRET, body, header))
        self.assertFalse(verify(WEBHOOK_SECRET, b'{"a":2}', header))
        self.assertFalse(verify("outro", body, header))
        old = sign(WEBHOOK_SECRET, body, timestamp=int(timezone.now().timestamp()) - 3600)
        self.assertFalse(verify(WEBHOOK_SECRET, body, old))

    def test_delivers_and_marks_published(self):
        new_message()
        sender = Recorder()
        self.assertEqual(deliver_batch(sender=sender), (1, 0))
        self.assertEqual(sender.calls[0]["event_type"], "message.received")
        self.assertIsNotNone(OutboxEvent.objects.get().published_at)
        self.assertEqual(deliver_batch(sender=sender), (0, 0))

    def test_failure_schedules_retry_with_backoff(self):
        new_message()
        self.assertEqual(deliver_batch(sender=Recorder(fail_times=1)), (0, 1))
        event = OutboxEvent.objects.get()
        self.assertEqual(event.attempts, 1)
        self.assertGreater(event.next_attempt_at, timezone.now())
        self.assertEqual(deliver_batch(sender=Recorder()), (0, 0))  # ainda em backoff
        OutboxEvent.objects.update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(deliver_batch(sender=Recorder()), (1, 0))

    def test_non_2xx_counts_as_failure(self):
        new_message()
        self.assertEqual(deliver_batch(sender=Recorder(status=500)), (0, 1))

    def test_marks_failed_after_max_attempts_and_audits(self):
        conversation, _, _ = new_message()
        deliver_batch(sender=Recorder(fail_times=1), max_attempts=1)
        event = OutboxEvent.objects.get()
        self.assertIsNotNone(event.failed_at)
        self.assertTrue(AuditEntry.objects.filter(conversation=conversation, action="webhook.failed").exists())

    def test_preserves_order_within_conversation(self):
        conversation, _, _ = new_message(customer_ref="ordem")
        new_message("segunda", customer_ref="ordem")
        new_message("outra conversa", customer_ref="outro")
        sender = Recorder(fail_times=1)
        delivered, failed = deliver_batch(sender=sender)
        self.assertEqual((delivered, failed), (1, 1))
        # o 2º evento da conversa que falhou não foi enviado antes do 1º
        sent_ids = [call["conversation_id"] for call in sender.calls]
        self.assertEqual(sent_ids.count(str(conversation.id)), 1)
