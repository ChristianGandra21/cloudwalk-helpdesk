import json
import logging
import os
import time

from confluent_kafka import Producer
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.models import AuditEntry, Message, OutboxEvent
from core.sanitization import redact_sensitive_data

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Publica eventos persistidos na outbox para o Redpanda."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Publica o lote atual e encerra.")

    def handle(self, *args, **options):
        producer = Producer({"bootstrap.servers": os.getenv("REDPANDA_BROKERS", "localhost:9092")})
        self.stdout.write(self.style.SUCCESS("Relay da outbox conectado ao Redpanda."))
        try:
            while True:
                published = self.publish_batch(producer)
                if options["once"]:
                    return
                if not published:
                    time.sleep(1)
        except KeyboardInterrupt:
            self.stdout.write("Encerrando relay da outbox.")
        finally:
            producer.flush(10)

    def publish_batch(self, producer):
        sent_ids = []
        try:
            with transaction.atomic():
                events = list(
                    OutboxEvent.objects.select_for_update(skip_locked=True)
                    .filter(published_at__isnull=True)
                    .order_by("created_at")[:50]
                )
                for event in events:
                    payload = event.payload
                    original_content = payload.get("content")
                    if isinstance(original_content, str):
                        safe_content, categories = redact_sensitive_data(original_content)
                        if categories:
                            payload = {**payload, "content": safe_content}
                            event.payload = payload
                            event.save(update_fields=["payload"])
                            message_id = payload.get("message_id")
                            conversation_id = payload.get("conversation_id")
                            if message_id and conversation_id:
                                Message.objects.filter(
                                    pk=message_id,
                                    conversation_id=conversation_id,
                                ).update(content=safe_content)
                                AuditEntry.objects.create(
                                    conversation_id=conversation_id,
                                    action="message.sensitive_data_redacted",
                                    details={
                                        "message_id": str(message_id),
                                        "categories": categories,
                                        "source": "outbox_relay",
                                    },
                                )
                    producer.produce(
                        event.topic,
                        key=str(payload.get("conversation_id", "")),
                        value=json.dumps(payload, ensure_ascii=False),
                    )
                    sent_ids.append(event.id)
                remaining = producer.flush(10)
                if remaining:
                    raise RuntimeError(f"{remaining} mensagens aguardam confirmação do broker.")
                if sent_ids:
                    OutboxEvent.objects.filter(id__in=sent_ids).update(published_at=timezone.now(), last_error="")
            return len(sent_ids)
        except Exception as error:
            logger.exception("Falha ao publicar lote da outbox; os eventos serão tentados novamente.")
            OutboxEvent.objects.filter(id__in=sent_ids).update(attempts=F("attempts") + 1, last_error=str(error)[:2000])
            return 0
