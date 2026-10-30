import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.agents import get_responder
from core.models import AuditEntry, Conversation, Message, OutboxEvent, ProcessedEvent


def enqueue_incoming_message(*, content, idempotency_key, customer_name=None, channel=None, conversation_id=None):
    """Persist the incoming message and its publication intent atomically."""
    if idempotency_key:
        existing = Message.objects.filter(idempotency_key=idempotency_key).select_related("conversation").first()
        if existing:
            return existing.conversation, existing, False

    try:
        with transaction.atomic():
            if conversation_id:
                conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
            else:
                conversation = Conversation.objects.create(
                    customer_name=customer_name or "Cliente de demonstração",
                    channel=channel or Conversation.Channel.WEB,
                )

            message = Message.objects.create(
                conversation=conversation,
                direction=Message.Direction.INCOMING,
                content=content,
                idempotency_key=idempotency_key,
            )
            conversation.updated_at = timezone.now()
            conversation.save(update_fields=["updated_at"])
            AuditEntry.objects.create(
                conversation=conversation,
                action="message.received",
                details={"message_id": str(message.id), "channel": conversation.channel},
            )
            event_id = uuid.uuid4()
            OutboxEvent.objects.create(
                id=event_id,
                topic="helpdesk.incoming",
                payload={
                    "event_id": str(event_id),
                    "event_type": "message.received",
                    "occurred_at": timezone.now().isoformat(),
                    "conversation_id": str(conversation.id),
                    "message_id": str(message.id),
                    "content": content,
                    "channel": conversation.channel,
                },
            )
        return conversation, message, True
    except IntegrityError:
        # Roll back the whole attempt (including a new conversation) on a concurrent retry.
        if idempotency_key:
            existing = Message.objects.filter(idempotency_key=idempotency_key).select_related("conversation").first()
            if existing:
                return existing.conversation, existing, False
        raise


def process_incoming_event(event):
    """Apply an incoming event once; the DB transaction is the idempotency boundary."""
    event_id = uuid.UUID(event["event_id"])
    conversation_id = uuid.UUID(event["conversation_id"])
    message_id = uuid.UUID(event["message_id"])
    try:
        with transaction.atomic():
            if ProcessedEvent.objects.filter(pk=event_id).exists():
                return False
            conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
            if not Message.objects.filter(pk=message_id, conversation=conversation).exists():
                raise ValueError("A mensagem referenciada não pertence à conversa.")
            responder = get_responder()
            reply = responder.respond(event["content"])
            response = Message.objects.create(
                conversation=conversation,
                direction=Message.Direction.OUTGOING,
                content=reply,
            )
            conversation.save(update_fields=["updated_at"])
            AuditEntry.objects.create(
                conversation=conversation,
                action="assistant.replied",
                details={"message_id": str(response.id), "source_event_id": str(event_id), "mode": responder.mode},
            )
            ProcessedEvent.objects.create(id=event_id)
        return True
    except IntegrityError:
        # Another worker may have completed the same event during a rebalance.
        if ProcessedEvent.objects.filter(pk=event_id).exists():
            return False
        raise
