import hashlib
import hmac
import uuid

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import AuditEntry, Conversation, Customer, Handoff, Message, OutboxEvent, ProcessedEvent
from core.routing import TRIAGE_RULE_VERSION, choose_queue, classify_message
from core.sanitization import redact_sensitive_data

ACTIVE_STATUSES = (
    Conversation.Status.OPEN,
    Conversation.Status.WAITING,
    Conversation.Status.ESCALATED,
    Conversation.Status.HUMAN_ACTIVE,
)


class AgentActionError(ValueError):
    """Ação do agente inválida (responde 4xx; o broker não deve tentar de novo)."""


def customer_ref_hash(*, brand, channel, raw_ref):
    """Pseudonimiza o identificador do canal (telefone, e-mail, id do app) antes de persistir."""
    message = f"{brand}:{channel}:{str(raw_ref).strip().casefold()}".encode("utf-8")
    return hmac.new(settings.CUSTOMER_REF_SALT.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _webhook_event(event_type, conversation, **payload):
    """Grava, na mesma transação do fato, a intenção de entregar o webhook ao broker."""
    event_id = uuid.uuid4()
    OutboxEvent.objects.create(
        id=event_id,
        topic=event_type,
        payload={
            "event_id": str(event_id),
            "event_type": event_type,
            "occurred_at": timezone.now().isoformat(),
            "conversation_id": str(conversation.id),
            "brand": conversation.brand,
            "channel": conversation.channel,
            **payload,
        },
    )
    return event_id


def _enqueue_outgoing_message(conversation, message):
    """Evento para o adaptador de canal entregar a resposta (mesma transação da mensagem)."""
    _webhook_event(
        "message.sent",
        conversation,
        message_id=str(message.id),
        content=message.content,
        author=message.author,
        in_reply_to=str(message.in_reply_to) if message.in_reply_to else None,
    )


def customer_memory(customer, *, exclude_conversation_id=None, limit=None):
    """Resumo das últimas conversas do mesmo cliente: memória entre interações."""
    if customer is None:
        return []
    limit = limit or settings.CUSTOMER_MEMORY_CONVERSATIONS
    conversations = customer.conversations.exclude(pk=exclude_conversation_id).order_by("-created_at")[:limit]
    memory = []
    for item in conversations:
        last_customer = item.messages.filter(author=Message.Author.CUSTOMER).order_by("-created_at").first()
        memory.append({
            "conversation_id": str(item.id),
            "created_at": item.created_at.isoformat(),
            "channel": item.channel,
            "category": item.category,
            "status": item.status,
            "had_handoff": item.handoffs.exists(),
            "last_customer_message": redact_sensitive_data(last_customer.content)[0][:280] if last_customer else None,
        })
    return memory


def agent_context(conversation):
    messages = list(
        conversation.messages.exclude(direction=Message.Direction.SYSTEM)
        .order_by("-created_at")
        .values("author", "content", "created_at")[: settings.AGENT_CONTEXT_MESSAGES]
    )
    messages.reverse()
    return {
        "customer": {
            "id": str(conversation.customer_id) if conversation.customer_id else None,
            "previous_conversations": customer_memory(conversation.customer, exclude_conversation_id=conversation.id),
        },
        "category": conversation.category,
        "priority": conversation.priority,
        "queue": conversation.assigned_queue.name if conversation.assigned_queue_id else None,
        "status": conversation.status,
        "messages": [
            {"author": item["author"], "content": redact_sensitive_data(item["content"])[0], "created_at": item["created_at"].isoformat()}
            for item in messages
        ],
    }


def _resolve_customer(*, brand, channel, customer_ref, display_name):
    if not customer_ref:
        return None
    ref_hash = customer_ref_hash(brand=brand, channel=channel, raw_ref=customer_ref)
    customer, _ = Customer.objects.get_or_create(brand=brand, ref_hash=ref_hash, defaults={"display_name": display_name})
    return customer


def enqueue_incoming_message(*, content, idempotency_key, customer_name=None, brand=None, channel=None,
                             conversation_id=None, customer_ref=None):
    """Persiste a mensagem, tria, roteia e grava o webhook para o atendente na mesma transação."""
    if idempotency_key:
        existing = Message.objects.filter(idempotency_key=idempotency_key).select_related("conversation").first()
        if existing:
            return existing.conversation, existing, False

    safe_content, redacted_categories = redact_sensitive_data(content)
    safe_customer_name, name_categories = redact_sensitive_data(customer_name or "Cliente de demonstração")
    try:
        with transaction.atomic():
            brand = brand or "CloudWalk"
            channel = channel or Conversation.Channel.WEB
            category, priority = classify_message(safe_content)
            conversation = None
            customer = None
            if conversation_id:
                conversation = Conversation.objects.select_for_update(of=("self",)).get(pk=conversation_id)
            else:
                customer = _resolve_customer(brand=brand, channel=channel, customer_ref=customer_ref, display_name=safe_customer_name)
                if customer is not None:
                    # Mesma pessoa, mesmo canal, atendimento ainda aberto: continua a conversa.
                    conversation = (
                        Conversation.objects.select_for_update(of=("self",))
                        .filter(customer=customer, channel=channel, status__in=ACTIVE_STATUSES)
                        .order_by("-updated_at")
                        .first()
                    )
            created_conversation = conversation is None
            if conversation is not None:
                if conversation.status == Conversation.Status.RESOLVED:
                    conversation.status = Conversation.Status.OPEN
                    conversation.assigned_to = Conversation.Assignee.ASSISTANT
                if conversation.assigned_to == Conversation.Assignee.ASSISTANT:
                    conversation.status = Conversation.Status.OPEN
                    # A prioridade nunca diminui dentro da mesma conversa.
                    priority = max(priority, conversation.priority)
                    if category == "other":
                        category = conversation.category
                    conversation.category = category
                    conversation.priority = priority
                    conversation.assigned_queue = choose_queue(brand=conversation.brand, category=category, priority=priority)
                else:
                    category = conversation.category
                    priority = conversation.priority
            else:
                conversation = Conversation.objects.create(
                    customer=customer,
                    customer_name=safe_customer_name,
                    brand=brand,
                    channel=channel,
                    category=category,
                    priority=priority,
                )
                conversation.assigned_queue = choose_queue(brand=brand, category=category, priority=priority)

            message = Message.objects.create(
                conversation=conversation,
                direction=Message.Direction.INCOMING,
                author=Message.Author.CUSTOMER,
                content=safe_content,
                idempotency_key=idempotency_key,
            )
            conversation.updated_at = timezone.now()
            conversation.save(update_fields=["updated_at", "status", "assigned_to", "brand", "category", "priority", "assigned_queue"])
            AuditEntry.objects.create(
                conversation=conversation,
                action="message.received",
                details={
                    "message_id": str(message.id),
                    "channel": conversation.channel,
                    "brand": conversation.brand,
                    "new_conversation": created_conversation,
                    "customer_id": str(conversation.customer_id) if conversation.customer_id else None,
                },
            )
            if redacted_categories:
                AuditEntry.objects.create(
                    conversation=conversation,
                    action="message.sensitive_data_redacted",
                    details={"message_id": str(message.id), "categories": redacted_categories},
                )
            if name_categories:
                AuditEntry.objects.create(
                    conversation=conversation,
                    action="conversation.customer_data_redacted",
                    details={"categories": name_categories},
                )
            human = conversation.assigned_to == Conversation.Assignee.HUMAN
            AuditEntry.objects.create(
                conversation=conversation,
                action=("queue.retained_human" if human else
                        "queue.routed" if conversation.assigned_queue_id else "queue.unmatched"),
                details={
                    "queue_id": str(conversation.assigned_queue_id) if conversation.assigned_queue_id else None,
                    "queue_name": conversation.assigned_queue.name if conversation.assigned_queue_id else None,
                    "brand": conversation.brand,
                    "category": category,
                    "priority": priority,
                    "rule": TRIAGE_RULE_VERSION,
                },
            )
            if human:
                # Caso já está com analista: a plataforma não aciona o atendente de IA.
                AuditEntry.objects.create(
                    conversation=conversation,
                    action="assistant.not_notified_human_assignment",
                    details={"message_id": str(message.id)},
                )
            else:
                event_id = _webhook_event(
                    "message.received",
                    conversation,
                    message_id=str(message.id),
                    content=safe_content,
                    category=category,
                    priority=priority,
                    queue_id=str(conversation.assigned_queue_id) if conversation.assigned_queue_id else None,
                    context=agent_context(conversation),
                )
                AuditEntry.objects.create(
                    conversation=conversation,
                    action="webhook.enqueued",
                    details={"event_id": str(event_id), "event_type": "message.received", "message_id": str(message.id)},
                )
        return conversation, message, True
    except IntegrityError:
        # Retentativa concorrente com a mesma chave: desfaz tudo e devolve o registro original.
        if idempotency_key:
            existing = Message.objects.filter(idempotency_key=idempotency_key).select_related("conversation").first()
            if existing:
                return existing.conversation, existing, False
        raise


def _validate_action(action):
    if not isinstance(action, dict):
        raise AgentActionError("A ação deve ser um objeto JSON.")
    try:
        action_id = uuid.UUID(str(action["action_id"]))
        conversation_id = uuid.UUID(str(action["conversation_id"]))
        message_id = uuid.UUID(str(action["message_id"]))
    except (KeyError, ValueError, TypeError):
        raise AgentActionError("action_id, conversation_id e message_id devem ser UUIDs.")
    action_type = action.get("type")
    if action_type not in {"reply", "escalate"}:
        raise AgentActionError("type deve ser reply ou escalate.")
    content = action.get("content") or ""
    if not isinstance(content, str) or len(content) > 4000:
        raise AgentActionError("content deve ser texto de até 4000 caracteres.")
    if action_type == "reply" and not content.strip():
        raise AgentActionError("Uma resposta precisa de conteúdo.")
    reason = action.get("reason") or ""
    if not isinstance(reason, str) or len(reason) > 1000:
        raise AgentActionError("reason deve ser texto de até 1000 caracteres.")
    decision = action.get("decision") or {}
    if not isinstance(decision, dict):
        raise AgentActionError("decision deve ser um objeto.")
    return action_id, conversation_id, message_id, action_type, content.strip(), reason.strip(), decision


def apply_agent_action(action, *, actor):
    """Aplica, uma única vez, a decisão do atendente de IA recebida pela API (via broker).

    Retorna (status, detalhes) com status em {"applied", "duplicate", "skipped"}.
    """
    action_id, conversation_id, message_id, action_type, content, reason, decision = _validate_action(action)
    if ProcessedEvent.objects.filter(pk=action_id).exists():
        return "duplicate", {}
    safe_content, reply_redactions = redact_sensitive_data(content)
    safe_reason, _ = redact_sensitive_data(reason)
    audit_decision = {
        key: decision[key]
        for key in ("intent", "rule", "tools", "confidence", "provider", "model", "mode", "usage", "fallback_reason",
                    "agent_version", "latency_ms")
        if key in decision
    }
    try:
        with transaction.atomic():
            try:
                conversation = Conversation.objects.select_for_update(of=("self",)).select_related("assigned_queue").get(pk=conversation_id)
            except Conversation.DoesNotExist:
                raise AgentActionError("Conversa não encontrada.")
            if not Message.objects.filter(pk=message_id, conversation=conversation).exists():
                raise AgentActionError("A mensagem referenciada não pertence à conversa.")
            ProcessedEvent.objects.create(id=action_id)
            if conversation.assigned_to == Conversation.Assignee.HUMAN or conversation.status == Conversation.Status.RESOLVED:
                AuditEntry.objects.create(
                    conversation=conversation,
                    action="assistant.action_skipped",
                    details={"action_id": str(action_id), "type": action_type, "reason": "conversation_not_with_assistant"},
                )
                return "skipped", {}
            response = None
            if safe_content:
                response = Message.objects.create(
                    conversation=conversation,
                    direction=Message.Direction.OUTGOING,
                    author=Message.Author.ASSISTANT,
                    content=safe_content,
                    in_reply_to=message_id,
                )
                _enqueue_outgoing_message(conversation, response)
            details = {
                "action_id": str(action_id),
                "source_message_id": str(message_id),
                "source_event_id": str(action.get("source_event_id") or ""),
                "message_id": str(response.id) if response else None,
                "actor": actor,
                **audit_decision,
            }
            if reply_redactions:
                AuditEntry.objects.create(
                    conversation=conversation,
                    action="assistant.response_sensitive_data_redacted",
                    details={"message_id": str(response.id), "categories": reply_redactions},
                )
            if action_type == "reply":
                close = bool(action.get("close_conversation"))
                conversation.status = Conversation.Status.RESOLVED if close else Conversation.Status.WAITING
                conversation.save(update_fields=["status", "updated_at"])
                AuditEntry.objects.create(conversation=conversation, action="assistant.replied", details=details)
                if close:
                    AuditEntry.objects.create(conversation=conversation, action="conversation.resolved_by_assistant", details={"action_id": str(action_id)})
                return "applied", {"message_id": details["message_id"]}

            AuditEntry.objects.create(conversation=conversation, action="assistant.escalated", details={**details, "reason": safe_reason})
            handoff = request_handoff(
                conversation_id=conversation.id,
                reason=safe_reason or "Escalado pelo atendente de IA.",
                requested_by=actor,
                agent_summary=action.get("summary") if isinstance(action.get("summary"), str) else None,
                source_message_id=message_id,
            )
            return "applied", {"handoff_id": str(handoff.id), "message_id": details["message_id"]}
    except IntegrityError:
        # Mesma ação aplicada em paralelo por outra entrega.
        if ProcessedEvent.objects.filter(pk=action_id).exists():
            return "duplicate", {}
        raise


def build_handoff_context(conversation, *, return_redactions=False):
    messages = list(conversation.messages.order_by("-created_at").values(
        "id", "direction", "author", "content", "created_at"
    )[:30])
    messages.reverse()
    categories = set()
    safe_messages = []
    for message in messages:
        safe_content, redactions = redact_sensitive_data(message["content"])
        categories.update(redactions)
        safe_messages.append({
            **message,
            "id": str(message["id"]),
            "content": safe_content,
            "created_at": message["created_at"].isoformat(),
        })
    context = {
        "brand": conversation.brand,
        "channel": conversation.channel,
        "category": conversation.category,
        "priority": conversation.priority,
        "queue": conversation.assigned_queue.name if conversation.assigned_queue_id else None,
        "messages": safe_messages,
        "customer_history": customer_memory(conversation.customer, exclude_conversation_id=conversation.id),
    }
    if return_redactions:
        return context, sorted(categories)
    return context


AUTHOR_LABELS = {
    Message.Author.CUSTOMER: "Cliente",
    Message.Author.ASSISTANT: "Agente de IA",
    Message.Author.ANALYST: "Analista",
    Message.Author.SYSTEM: "Sistema",
}


def handoff_summary(context, reason, agent_summary=None):
    transcript = [item for item in context["messages"] if item["author"] != Message.Author.SYSTEM]
    latest = [f"{AUTHOR_LABELS.get(item['author'], 'Atendimento')}: {item['content']}" for item in transcript[-6:]]
    safe_reason, _ = redact_sensitive_data(reason)
    prefix = safe_reason.strip() if safe_reason and safe_reason.strip() else "Solicitada análise humana."
    lines = [
        f"Motivo: {prefix}",
        f"Marca: {context['brand']} · Canal: {context['channel']} · Categoria: {context['category']} · Prioridade: {context['priority']}/5",
    ]
    if agent_summary:
        lines.append(f"Resumo do agente: {redact_sensitive_data(agent_summary)[0][:1000]}")
    history = context.get("customer_history") or []
    if history:
        recurring = sum(1 for item in history if item["category"] == context["category"])
        lines.append(f"Histórico do cliente: {len(history)} conversa(s) anteriores, {recurring} na mesma categoria.")
    lines.append("Contexto recente:")
    return "\n".join(lines + latest)


def request_handoff(*, conversation_id, reason="", requested_by="operator", agent_summary=None, source_message_id=None):
    with transaction.atomic():
        conversation = Conversation.objects.select_for_update(of=("self",)).select_related("assigned_queue").get(pk=conversation_id)
        if conversation.status == Conversation.Status.RESOLVED:
            raise ValueError("A conversa já foi resolvida.")
        if conversation.assigned_to == Conversation.Assignee.HUMAN:
            raise ValueError("A conversa já está com a equipe humana.")
        context, redacted_categories = build_handoff_context(conversation, return_redactions=True)
        safe_reason, reason_categories = redact_sensitive_data(reason)
        redacted_categories = sorted(set(redacted_categories) | set(reason_categories))
        handoff = Handoff.objects.create(
            conversation=conversation,
            summary=handoff_summary(context, safe_reason, agent_summary),
            context=context,
            reason=safe_reason,
            requested_by=requested_by,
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
            details={
                "handoff_id": str(handoff.id),
                "summary": handoff.summary,
                "queue": context["queue"],
                "requested_by": requested_by,
                "reason": safe_reason,
                "context_messages": len(context["messages"]),
                "source_message_id": str(source_message_id) if source_message_id else None,
            },
        )
        _webhook_event(
            "conversation.escalated",
            conversation,
            handoff_id=str(handoff.id),
            requested_by=requested_by,
            queue_id=str(conversation.assigned_queue_id) if conversation.assigned_queue_id else None,
        )
        if redacted_categories:
            AuditEntry.objects.create(
                conversation=conversation,
                action="handoff.context_sensitive_data_redacted",
                details={"handoff_id": str(handoff.id), "categories": redacted_categories},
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


def claim_next_handoff(*, analyst, scope):
    """Distribuição por puxada: entrega ao analista a escala pendente mais prioritária e mais antiga do seu escopo."""
    with transaction.atomic():
        handoff = (
            Handoff.objects.select_for_update(skip_locked=True, of=("self",))
            .filter(status=Handoff.Status.PENDING, conversation__in=scope)
            .order_by("-conversation__priority", "requested_at")
            .first()
        )
        if handoff is None:
            return None
        return claim_handoff(handoff_id=handoff.id, analyst=analyst)


def send_human_reply(*, conversation_id, content, analyst, idempotency_key=None):
    if idempotency_key:
        existing = Message.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing, False
    safe_content, redacted_categories = redact_sensitive_data(content)
    try:
        with transaction.atomic():
            conversation = Conversation.objects.select_for_update().get(pk=conversation_id)
            if conversation.status != Conversation.Status.HUMAN_ACTIVE:
                raise ValueError("Assuma a escala antes de responder como analista.")
            message = Message.objects.create(
                conversation=conversation,
                direction=Message.Direction.OUTGOING,
                author=Message.Author.ANALYST,
                content=safe_content,
                idempotency_key=idempotency_key,
            )
            _enqueue_outgoing_message(conversation, message)
            conversation.save(update_fields=["updated_at"])
            AuditEntry.objects.create(
                conversation=conversation,
                action="analyst.replied",
                details={"message_id": str(message.id), "analyst": analyst},
            )
            if redacted_categories:
                AuditEntry.objects.create(
                    conversation=conversation,
                    action="message.sensitive_data_redacted",
                    details={"message_id": str(message.id), "categories": redacted_categories},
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
