"""Entregador de webhooks da outbox transacional para o broker (at-least-once).

Fluxo: o help desk grava o fato + OutboxEvent na mesma transação; este processo lê eventos
pendentes (SKIP LOCKED permite várias réplicas), envia um POST assinado (HMAC) ao broker e só
marca o evento como entregue após resposta 2xx. Falhas recebem backoff exponencial com jitter;
após WEBHOOK_MAX_ATTEMPTS o evento vai para estado "failed" e é auditado.
"""

import json
import logging
import random
import time
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections, transaction
from django.db.models import Q
from django.utils import timezone

from core.models import AuditEntry, Message, OutboxEvent
from core.sanitization import redact_sensitive_data
from core.webhooks import EVENT_ID_HEADER, EVENT_TYPE_HEADER, SIGNATURE_HEADER, sign

logger = logging.getLogger(__name__)


def backoff_seconds(attempts):
    """0,5 s, 1 s, 2 s ... até 60 s, com jitter de ±20%."""
    base = min(60.0, 0.5 * (2 ** max(0, attempts - 1)))
    return base * random.uniform(0.8, 1.2)


def post_webhook(url, payload, *, secret, timeout):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "cloudwalk-helpdesk-webhooks/1.0",
            SIGNATURE_HEADER: sign(secret, body),
            EVENT_ID_HEADER: str(payload.get("event_id", "")),
            EVENT_TYPE_HEADER: str(payload.get("event_type", "")),
        },
    )
    with urlopen(request, timeout=timeout) as response:
        response.read()
        return response.status


def _sanitize_legacy_payload(event):
    """Eventos antigos ainda pendentes passam pela mesma redação antes de sair."""
    payload = event.payload
    content = payload.get("content")
    if not isinstance(content, str):
        return payload
    safe_content, categories = redact_sensitive_data(content)
    if not categories:
        return payload
    payload = {**payload, "content": safe_content}
    event.payload = payload
    event.save(update_fields=["payload"])
    message_id, conversation_id = payload.get("message_id"), payload.get("conversation_id")
    if message_id and conversation_id:
        Message.objects.filter(pk=message_id, conversation_id=conversation_id).update(content=safe_content)
        AuditEntry.objects.create(
            conversation_id=conversation_id,
            action="message.sensitive_data_redacted",
            details={"message_id": str(message_id), "categories": categories, "source": "webhook_dispatcher"},
        )
    return payload


def deliver_batch(*, url=None, secret=None, timeout=None, max_attempts=None, batch_size=50, sender=post_webhook):
    """Entrega um lote. Retorna (entregues, falhas). `sender` é injetável para testes."""
    url = url or settings.AGENT_WEBHOOK_URL
    secret = secret or settings.WEBHOOK_SIGNING_SECRET
    timeout = timeout or settings.WEBHOOK_TIMEOUT_SECONDS
    max_attempts = max_attempts or settings.WEBHOOK_MAX_ATTEMPTS
    delivered = failed = 0
    now = timezone.now()
    with transaction.atomic():
        events = list(
            OutboxEvent.objects.select_for_update(skip_locked=True)
            .filter(published_at__isnull=True, failed_at__isnull=True)
            .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
            .order_by("created_at")[:batch_size]
        )
        blocked_conversations = set()
        for event in events:
            conversation_id = event.payload.get("conversation_id")
            if conversation_id in blocked_conversations:
                # Preserva a ordem por conversa: não entrega um evento posterior antes do que falhou.
                continue
            payload = _sanitize_legacy_payload(event)
            try:
                status = sender(url, payload, secret=secret, timeout=timeout)
                if not 200 <= status < 300:
                    raise HTTPError(url, status, f"status {status}", None, None)
            except (HTTPError, URLError, TimeoutError, OSError) as error:
                failed += 1
                blocked_conversations.add(conversation_id)
                event.attempts += 1
                event.last_error = f"{type(error).__name__}: {error}"[:2000]
                if event.attempts >= max_attempts:
                    event.failed_at = timezone.now()
                    if conversation_id:
                        AuditEntry.objects.create(
                            conversation_id=conversation_id,
                            action="webhook.failed",
                            details={"event_id": str(event.id), "event_type": payload.get("event_type"), "attempts": event.attempts},
                        )
                else:
                    event.next_attempt_at = timezone.now() + timedelta(seconds=backoff_seconds(event.attempts))
                event.save(update_fields=["attempts", "last_error", "failed_at", "next_attempt_at"])
                continue
            delivered += 1
            event.published_at = timezone.now()
            event.last_error = ""
            event.save(update_fields=["published_at", "last_error"])
    return delivered, failed


class Command(BaseCommand):
    help = "Entrega os eventos da outbox ao broker por webhook assinado (HMAC), com retentativas."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Entrega o lote atual e encerra.")
        parser.add_argument("--batch-size", type=int, default=50)

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(f"Entregador de webhooks ativo → {settings.AGENT_WEBHOOK_URL}"))
        try:
            while True:
                close_old_connections()
                try:
                    delivered, failed = deliver_batch(batch_size=options["batch_size"])
                except Exception:
                    logger.exception("Falha inesperada no lote (ex.: banco indisponível); nova tentativa em 1 s.")
                    time.sleep(1.0)
                    continue
                if options["once"]:
                    return
                if not delivered:
                    # Eventos que falharam já ficam agendados em next_attempt_at; não há motivo para pausar a fila inteira.
                    time.sleep(0.05)
        except KeyboardInterrupt:
            self.stdout.write("Encerrando entregador de webhooks.")
