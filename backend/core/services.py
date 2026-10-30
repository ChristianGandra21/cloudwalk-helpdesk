import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.agents import get_responder
from core.models import AuditEntry, Conversation, Handoff, Message, OutboxEvent, ProcessedEvent
from core.routing import choose_queue, classify_message


def enqueue_incoming_message(*, content, idempotency_key, customer_name=None, brand=None, channel=None, conversation_id=None):
    """Persist the incoming message and its publication intent atomically."""
    if idempotency_key:
        existing = Message.objects.filter(idempotency_key=idempotency_key).select_related("conversation").first()
        if existing:
            return existing.conversation, existing, False

    try:
        with transaction.atomic():
            brand = brand or "CloudWalk"
            category, priority = classify_message(content)
            if conversation_id:
                conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
                if conversation.status == Conversation.Status.RESOLVED:
                    conversation.status = Conversation.Status.OPEN
                    conversation.assigned_to = Conversation.Assignee.ASSISTANT
                if conversation.assigned_to == Conversation.Assignee.ASSISTANT:
                    conversation.category = category
                    conversation.priority = priority
                    conversation.assigned_queue = choose_queue(brand=conversation.brand, category=category, priority=priority)
                else:
                    category = conversation.category
                    priority = conversation.priority
            else:
                conversation = Conversation.objects.create(
                    customer_name=customer_name or "Cliente de demonstração",
                    brand=brand,
                    channel=channel or Conversation.Channel.WEB,
                    category=category,
                    priority=priority,
                )
                conversation.assigned_queue = choose_queue(brand=brand, category=category, priority=priority)

            message = Message.objects.create(
                conversation=conversation,
                direction=Message.Direction.INCOMING,
                author=Message.Author.CUSTOMER,
                content=content,
                idempotency_key=idempotency_key,
            )
            conversation.updated_at = timezone.now()
            conversation.save(update_fields=["updated_at", "status", "assigned_to", "brand", "category", "priority", "assigned_queue"])
            AuditEntry.objects.create(
                conversation=conversation,
                action="message.received",
                details={"message_id": str(message.id), "channel": conversation.channel, "brand": conversation.brand},
            )
            AuditEntry.objects.create(
                conversation=conversation,
                action=("queue.retained_human" if conversation.assigned_to == Conversation.Assignee.HUMAN else
                        "queue.routed" if conversation.assigned_queue_id else "queue.unmatched"),
                details={
                    "queue_id": str(conversation.assigned_queue_id) if conversation.assigned_queue_id else None,
                    "queue_name": conversation.assigned_queue.name if conversation.assigned_queue_id else None,
                    "brand": conversation.brand,
                    "category": category,
                    "priority": priority,
                },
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
                    "brand": conversation.brand,
                    "category": category,
                    "priority": priority,
                    "queue_id": str(conversation.assigned_queue_id) if conversation.assigned_queue_id else None,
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
    """Apply an incoming event once and keep response generation outside DB locks."""
    event_id = uuid.UUID(event["event_id"])
    conversation_id = uuid.UUID(event["conversation_id"])
    message_id = uuid.UUID(event["message_id"])

    with transaction.atomic():
        if ProcessedEvent.objects.filter(pk=event_id).exists():
            return False
        conversation = Conversation.objects.select_for_update(of=("self",)).select_related("assigned_queue").get(pk=conversation_id)
        if not Message.objects.filter(pk=message_id, conversation=conversation).exists():
            raise ValueError("A mensagem referenciada não pertence à conversa.")
        if conversation.assigned_to == Conversation.Assignee.HUMAN:
            AuditEntry.objects.create(
                conversation=conversation,
                action="assistant.skipped_human_assignment",
                details={"source_event_id": str(event_id)},
            )
            ProcessedEvent.objects.create(id=event_id)
            return False
        context = {
            "brand": conversation.brand,
            "category": conversation.category,
            "queue": conversation.assigned_queue.name if conversation.assigned_queue_id else None,
            "messages": list(conversation.messages.order_by("-created_at").values("author", "content")[:10]),
        }
        context["messages"].reverse()

    responder = get_responder()
    reply = responder.respond(event["content"], context=context)

    with transaction.atomic():
        if ProcessedEvent.objects.filter(pk=event_id).exists():
            return False
        conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
        if conversation.assigned_to == Conversation.Assignee.HUMAN:
            AuditEntry.objects.create(
                conversation=conversation,
                action="assistant.skipped_human_assignment",
                details={"source_event_id": str(event_id)},
            )
            ProcessedEvent.objects.create(id=event_id)
            return False
        if not Message.objects.filter(pk=message_id, conversation=conversation).exists():
            raise ValueError("A mensagem referenciada não pertence à conversa.")
        response = Message.objects.create(
            conversation=conversation,
            direction=Message.Direction.OUTGOING,
            author=Message.Author.ASSISTANT,
            content=reply,
        )
        conversation.save(update_fields=["updated_at"])
        AuditEntry.objects.create(
            conversation=conversation,
            action="assistant.replied",
            details={
                "message_id": str(response.id),
                "source_event_id": str(event_id),
                "mode": responder.mode,
                **getattr(responder, "audit_metadata", {}),
            },
        )
        ProcessedEvent.objects.create(id=event_id)
    return True


def build_handoff_context(conversation):
    messages = list(conversation.messages.order_by("-created_at").values(
        "id", "direction", "author", "content", "created_at"
    )[:30])
    messages.reverse()
    return {
        "brand": conversation.brand,
        "channel": conversation.channel,
        "category": conversation.category,
        "priority": conversation.priority,
        "queue": conversation.assigned_queue.name if conversation.assigned_queue_id else None,
        "messages": [
            {
                **message,
                "id": str(message["id"]),
                "created_at": message["created_at"].isoformat(),
            }
            for message in messages
        ],
    }


def handoff_summary(context, reason):
    transcript = context["messages"]
    latest = [f"{'Cliente' if item['author'] == Message.Author.CUSTOMER else 'Atendimento'}: {item['content']}" for item in transcript[-6:]]
    prefix = reason.strip() if reason and reason.strip() else "Solicitada análise humana."
    return f"{prefix}\nMarca: {context['brand']} · Categoria: {context['category']} · Prioridade: {context['priority']}/5\nContexto recente:\n" + "\n".join(latest)


def request_handoff(*, conversation_id, reason=""):
    with transaction.atomic():
        conversation = Conversation.objects.select_for_update(of=("self",)).select_related("assigned_queue").get(pk=conversation_id)
        if conversation.status == Conversation.Status.RESOLVED:
            raise ValueError("A conversa já foi resolvida.")
        if conversation.assigned_to == Conversation.Assignee.HUMAN:
            raise ValueError("A conversa já está com a equipe humana.")
        context = build_handoff_context(conversation)
        handoff = Handoff.objects.create(
            conversation=conversation,
            summary=handoff_summary(context, reason),
            context=context,
        )
        conversation.status = Conversation.Status.ESCALATED
        conversation.assigned_to = Conversation.Assignee.HUMAN
        conversation.save(update_fields=["status", "assigned_to", "updated_at"])
        Message.objects.create(
            conversation=conversation,
            direction=Message.Direction.SYSTEM,
            author=Message.Author.SYSTEM,
            content="Conversa transferida para a fila de atendimento humano.",
        )
        AuditEntry.objects.create(
            conversation=conversation,
            action="handoff.requested",
            details={"handoff_id": str(handoff.id), "summary": handoff.summary, "queue": context["queue"]},
        )
        return handoff


def claim_handoff(*, handoff_id, analyst):
    with transaction.atomic():
        handoff = Handoff.objects.select_for_update().select_related("conversation").get(pk=handoff_id)
        if handoff.status != Handoff.Status.PENDING:
            raise ValueError("Esta escala já foi assumida ou concluída.")
        handoff.status = Handoff.Status.ACCEPTED
        handoff.claimed_by = analyst
        handoff.claimed_at = timezone.now()
        handoff.save(update_fields=["status", "claimed_by", "claimed_at"])
        conversation = handoff.conversation
        conversation.status = Conversation.Status.HUMAN_ACTIVE
        conversation.save(update_fields=["status", "updated_at"])
        AuditEntry.objects.create(
            conversation=conversation,
            action="handoff.claimed",
            details={"handoff_id": str(handoff.id), "analyst": analyst},
        )
        return handoff


def send_human_reply(*, conversation_id, content, analyst, idempotency_key=None):
    if idempotency_key:
        existing = Message.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing, False
    try:
        with transaction.atomic():
            conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
            if conversation.status != Conversation.Status.HUMAN_ACTIVE:
                raise ValueError("Assuma a escala antes de responder como analista.")
            message = Message.objects.create(
                conversation=conversation,
                direction=Message.Direction.OUTGOING,
                author=Message.Author.ANALYST,
                content=content,
                idempotency_key=idempotency_key,
            )
            conversation.save(update_fields=["updated_at"])
            AuditEntry.objects.create(
                conversation=conversation,
                action="analyst.replied",
                details={"message_id": str(message.id), "analyst": analyst},
            )
        return message, True
    except IntegrityError:
        if idempotency_key:
            existing = Message.objects.filter(idempotency_key=idempotency_key).first()
            if existing:
                return existing, False
        raise


def resolve_handoff(*, conversation_id, analyst):
    with transaction.atomic():
        conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
        handoff = conversation.handoffs.filter(status=Handoff.Status.ACCEPTED).first()
        if not handoff:
            raise ValueError("Não há uma escala assumida para concluir.")
        handoff.status = Handoff.Status.COMPLETED
        handoff.completed_at = timezone.now()
        handoff.save(update_fields=["status", "completed_at"])
        conversation.status = Conversation.Status.RESOLVED
        conversation.save(update_fields=["status", "updated_at"])
        Message.objects.create(
            conversation=conversation,
            direction=Message.Direction.SYSTEM,
            author=Message.Author.SYSTEM,
            content="Atendimento humano concluído.",
        )
        AuditEntry.objects.create(
            conversation=conversation,
            action="handoff.completed",
            details={"handoff_id": str(handoff.id), "analyst": analyst},
        )
        return handoff
