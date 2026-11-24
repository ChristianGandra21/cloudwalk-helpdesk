import json
import uuid
from json import JSONDecodeError

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from core.models import AuditEntry, Conversation, Handoff, Message, OutboxEvent, Queue, UserProfile
from core.rate_limits import consume_customer_inbound_slot, consume_incoming_message_slot
from core.sanitization import redact_sensitive_data, redact_structure
from core.services import (
    AgentActionError,
    apply_agent_action,
    claim_handoff,
    claim_next_handoff,
    customer_memory,
    customer_ref_hash,
    enqueue_incoming_message,
    request_handoff,
    resolve_handoff,
    send_human_reply,
)
from core.webhooks import bearer_token_matches


def profile_for(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    return profile


def scoped_queues(profile):
    if profile.effective_role == UserProfile.Role.ADMIN:
        return Queue.objects.all()
    brands = profile.brands if isinstance(profile.brands, list) else []
    if not brands:
        return Queue.objects.none()
    return profile.queues.filter(Q(brand__in=brands) | Q(brand=""))


def scoped_conversations(profile):
    if profile.effective_role == UserProfile.Role.ADMIN:
        return Conversation.objects.all()
    brands = profile.brands if isinstance(profile.brands, list) else []
    return Conversation.objects.filter(brand__in=brands, assigned_queue__in=scoped_queues(profile))


def deny_unless_admin(request):
    if profile_for(request).effective_role == UserProfile.Role.ADMIN:
        return None
    return JsonResponse({"error": "Ação restrita a administradores."}, status=403)


def deny_when_message_limit_reached(request):
    allowed, retry_after = consume_incoming_message_slot(request.user)
    if allowed:
        return None
    response = JsonResponse(
        {"error": "Limite temporário de mensagens atingido.", "retry_after_seconds": retry_after},
        status=429,
    )
    response["Retry-After"] = str(retry_after)
    return response


def serialize_message(message):
    safe_content, _ = redact_sensitive_data(message.content)
    return {
        "id": str(message.id),
        "direction": message.direction,
        "author": message.author,
        "content": safe_content,
        "created_at": message.created_at.isoformat(),
    }


def serialize_conversation(conversation, include_details=True):
    safe_customer_name, _ = redact_sensitive_data(conversation.customer_name)
    result = {
        "id": str(conversation.id),
        "customer_name": safe_customer_name,
        "brand": conversation.brand,
        "channel": conversation.channel,
        "status": conversation.status,
        "category": conversation.category,
        "priority": conversation.priority,
        "assigned_to": conversation.assigned_to,
        "queue": (
            {"id": str(conversation.assigned_queue_id), "name": conversation.assigned_queue.name, "team": conversation.assigned_queue.team}
            if conversation.assigned_queue_id else None
        ),
        "created_at": conversation.created_at.isoformat(),
        "updated_at": conversation.updated_at.isoformat(),
    }
    if include_details:
        result["messages"] = [serialize_message(message) for message in conversation.messages.all()]
        result["audit"] = [
            {"action": entry.action, "details": redact_structure(entry.details)[0], "created_at": entry.created_at.isoformat()}
            for entry in conversation.audit_entries.all()
        ]
        handoff = conversation.handoffs.first()
        result["handoff"] = serialize_handoff(handoff) if handoff else None
        result["customer_history"] = customer_memory(conversation.customer, exclude_conversation_id=conversation.id)
    else:
        latest = conversation.messages.order_by("-created_at").first()
        result["last_message"] = redact_sensitive_data(latest.content)[0] if latest else "Sem mensagens"
    return result


def serialize_handoff(handoff):
    safe_summary, _ = redact_sensitive_data(handoff.summary)
    safe_context, _ = redact_structure(handoff.context)
    return {
        "id": str(handoff.id),
        "status": handoff.status,
        "summary": safe_summary,
        "context": safe_context,
        "reason": redact_sensitive_data(handoff.reason)[0],
        "requested_by": handoff.requested_by,
        "claimed_by": handoff.claimed_by,
        "requested_at": handoff.requested_at.isoformat(),
    }


def serialize_queue(queue):
    return {
        "id": str(queue.id),
        "name": queue.name,
        "brand": queue.brand,
        "team": queue.team,
        "category": queue.category,
        "min_priority": queue.min_priority,
        "max_priority": queue.max_priority,
        "routing_order": queue.routing_order,
        "active": queue.active,
        "conversation_count": queue.conversations.exclude(status=Conversation.Status.RESOLVED).count(),
    }


def parse_json(request):
    try:
        data = json.loads(request.body or b"{}")
        if not isinstance(data, dict):
            raise ValueError
        return data, None
    except (JSONDecodeError, UnicodeDecodeError, ValueError):
        return None, JsonResponse({"error": "O corpo deve ser um objeto JSON válido."}, status=400)


def idempotency_key(request, data):
    value = request.headers.get("Idempotency-Key") or data.get("idempotency_key")
    if not value:
        return uuid.uuid4(), None
    try:
        return uuid.UUID(str(value)), None
    except (ValueError, TypeError, AttributeError):
        return None, JsonResponse({"error": "Idempotency-Key deve ser um UUID."}, status=400)


@require_GET
def health(request):
    from django.db import connection
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return JsonResponse({"status": "unhealthy", "database": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "database": "ok"})


@require_GET
def conversations(request):
    profile = profile_for(request)
    items = scoped_conversations(profile)[:100]
    return JsonResponse({"items": [serialize_conversation(item, include_details=False) for item in items]})


def conversation_collection(request):
    if request.method == "GET":
        return conversations(request)
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    denied = deny_unless_admin(request)
    if denied:
        return denied
    limited = deny_when_message_limit_reached(request)
    if limited:
        return limited
    data, error = parse_json(request)
    if error:
        return error
    content = data.get("content", "")
    customer_name = str(data.get("customer_name", "Cliente de demonstração")).strip()
    channel = data.get("channel", Conversation.Channel.WEB)
    brand = data.get("brand", "CloudWalk")
    if not isinstance(content, str) or not content.strip() or len(content) > 4000:
        return JsonResponse({"error": "A mensagem deve ter entre 1 e 4000 caracteres."}, status=400)
    if not customer_name or len(customer_name) > 120:
        return JsonResponse({"error": "O nome deve ter entre 1 e 120 caracteres."}, status=400)
    if not isinstance(brand, str) or not brand.strip() or len(brand.strip()) > 100:
        return JsonResponse({"error": "A marca deve ter entre 1 e 100 caracteres."}, status=400)
    if channel not in Conversation.Channel.values:
        return JsonResponse({"error": "Canal inválido."}, status=400)
    key, error = idempotency_key(request, data)
    if error:
        return error
    conversation, _, created = enqueue_incoming_message(
        content=content.strip(), idempotency_key=key, customer_name=customer_name,
        brand=brand.strip(), channel=channel
    )
    conversation.refresh_from_db()
    return JsonResponse({"conversation": serialize_conversation(conversation), "created": created}, status=201 if created else 200)


@require_GET
def conversation_detail(request, conversation_id):
    try:
        conversation = scoped_conversations(profile_for(request)).get(pk=conversation_id)
    except (Conversation.DoesNotExist, ValueError):
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    return JsonResponse({"conversation": serialize_conversation(conversation)})


def conversation_messages(request, conversation_id):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    denied = deny_unless_admin(request)
    if denied:
        return denied
    profile = profile_for(request)
    try:
        scoped_conversations(profile).get(pk=conversation_id)
    except (Conversation.DoesNotExist, ValueError):
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    limited = deny_when_message_limit_reached(request)
    if limited:
        return limited
    data, error = parse_json(request)
    if error:
        return error
    content = data.get("content", "")
    if not isinstance(content, str) or not content.strip() or len(content) > 4000:
        return JsonResponse({"error": "A mensagem deve ter entre 1 e 4000 caracteres."}, status=400)
    key, error = idempotency_key(request, data)
    if error:
        return error
    try:
        conversation, _, created = enqueue_incoming_message(
            content=content.strip(), idempotency_key=key, conversation_id=conversation_id
        )
    except Conversation.DoesNotExist:
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    conversation.refresh_from_db()
    return JsonResponse({"conversation": serialize_conversation(conversation), "created": created}, status=201 if created else 200)


def queue_collection(request):
    if request.method == "GET":
        queues = scoped_queues(profile_for(request))
        return JsonResponse({"items": [serialize_queue(item) for item in queues]})
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    denied = deny_unless_admin(request)
    if denied:
        return denied
    data, error = parse_json(request)
    if error:
        return error
    try:
        queue = Queue(**validated_queue_data(data))
        queue.full_clean()
        queue.save()
    except (ValueError, TypeError, KeyError, ValidationError) as cause:
        return JsonResponse({"error": str(cause)}, status=400)
    except IntegrityError:
        return JsonResponse({"error": "Já existe uma fila com esse nome."}, status=409)
    return JsonResponse({"queue": serialize_queue(queue)}, status=201)


def validated_queue_data(data, existing=None):
    allowed = {"name", "brand", "team", "category", "min_priority", "max_priority", "routing_order", "active"}
    if set(data) - allowed:
        raise ValueError("A configuração contém campos desconhecidos.")
    values = {field: getattr(existing, field) for field in allowed} if existing else {
        "name": "", "brand": "", "team": "", "category": "",
        "min_priority": 1, "max_priority": 5, "routing_order": 100, "active": True,
    }
    values.update(data)
    for field, limit in (("name", 120), ("brand", 100), ("team", 120), ("category", 40)):
        values[field] = str(values[field]).strip()
        if field in ("name", "team") and not values[field]:
            raise ValueError("Nome e equipe são obrigatórios.")
        if len(values[field]) > limit:
            raise ValueError(f"O campo {field} excede {limit} caracteres.")
    for field in ("min_priority", "max_priority"):
        value = values[field]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 5:
            raise ValueError("A prioridade deve estar entre 1 e 5.")
    if values["min_priority"] > values["max_priority"]:
        raise ValueError("A prioridade mínima não pode superar a máxima.")
    order = values["routing_order"]
    if isinstance(order, bool) or not isinstance(order, int) or order < 0 or order > 10000:
        raise ValueError("A ordem de roteamento deve estar entre 0 e 10000.")
    if not isinstance(values["active"], bool):
        raise ValueError("O campo active deve ser booleano.")
    return values


def queue_detail(request, queue_id):
    try:
        queue = scoped_queues(profile_for(request)).get(pk=queue_id)
    except (Queue.DoesNotExist, ValueError):
        return JsonResponse({"error": "Fila não encontrada."}, status=404)
    if request.method == "GET":
        return JsonResponse({"queue": serialize_queue(queue)})
    if request.method != "PATCH":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    denied = deny_unless_admin(request)
    if denied:
        return denied
    data, error = parse_json(request)
    if error:
        return error
    try:
        for field, value in validated_queue_data(data, existing=queue).items():
            setattr(queue, field, value)
        queue.full_clean()
        queue.save()
    except (ValueError, TypeError, KeyError, ValidationError) as cause:
        return JsonResponse({"error": str(cause)}, status=400)
    except IntegrityError:
        return JsonResponse({"error": "Já existe uma fila com esse nome."}, status=409)
    return JsonResponse({"queue": serialize_queue(queue)})


@require_GET
def handoff_collection(request):
    profile = profile_for(request)
    # Fila de escalas: mais prioritárias primeiro, depois as mais antigas (FIFO dentro da prioridade).
    handoffs = Handoff.objects.filter(status__in=[Handoff.Status.PENDING, Handoff.Status.ACCEPTED], conversation__in=scoped_conversations(profile)).select_related(
        "conversation", "conversation__assigned_queue"
    ).order_by("-conversation__priority", "requested_at")
    return JsonResponse({
        "items": [
            {"handoff": serialize_handoff(item), "conversation": serialize_conversation(item.conversation)}
            for item in handoffs
        ]
    })


def conversation_handoff(request, conversation_id):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    profile = profile_for(request)
    if profile.effective_role == UserProfile.Role.AGENT:
        return JsonResponse({"error": "Agentes de serviço não podem abrir escalas humanas."}, status=403)
    try:
        conversation = scoped_conversations(profile).get(pk=conversation_id)
    except (Conversation.DoesNotExist, ValueError):
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    data, error = parse_json(request)
    if error:
        return error
    reason = data.get("reason", "")
    if not isinstance(reason, str) or len(reason) > 500:
        return JsonResponse({"error": "O motivo deve ter até 500 caracteres."}, status=400)
    try:
        handoff = request_handoff(
            conversation_id=conversation_id, reason=reason,
            requested_by=f"operator:{request.user.get_username()}",
        )
    except Conversation.DoesNotExist:
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    except ValueError as cause:
        return JsonResponse({"error": str(cause)}, status=409)
    except IntegrityError:
        return JsonResponse({"error": "Já existe uma escala ativa para esta conversa."}, status=409)
    return JsonResponse({"handoff": serialize_handoff(handoff)}, status=201)


def handoff_claim_view(request, handoff_id):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    profile = profile_for(request)
    if profile.effective_role == UserProfile.Role.AGENT:
        return JsonResponse({"error": "Agentes de serviço não podem assumir escalas."}, status=403)
    try:
        handoff = Handoff.objects.select_related("conversation").get(pk=handoff_id, conversation__in=scoped_conversations(profile))
    except (Handoff.DoesNotExist, ValueError):
        return JsonResponse({"error": "Escala não encontrada."}, status=404)
    data, error = parse_json(request)
    if error:
        return error
    analyst = request.user.get_username()
    if not analyst or len(analyst) > 120:
        return JsonResponse({"error": "Informe um nome de analista de até 120 caracteres."}, status=400)
    try:
        handoff = claim_handoff(handoff_id=handoff_id, analyst=analyst)
    except Handoff.DoesNotExist:
        return JsonResponse({"error": "Escala não encontrada."}, status=404)
    except ValueError as cause:
        return JsonResponse({"error": str(cause)}, status=409)
    return JsonResponse({"handoff": serialize_handoff(handoff)})


def conversation_human_reply(request, conversation_id):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    profile = profile_for(request)
    if profile.effective_role == UserProfile.Role.AGENT:
        return JsonResponse({"error": "Agentes de serviço não podem responder como analistas."}, status=403)
    try:
        scoped_conversations(profile).get(pk=conversation_id)
    except (Conversation.DoesNotExist, ValueError):
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    data, error = parse_json(request)
    if error:
        return error
    content = data.get("content", "")
    if not isinstance(content, str) or not content.strip() or len(content) > 4000:
        return JsonResponse({"error": "A mensagem deve ter entre 1 e 4000 caracteres."}, status=400)
    key, error = idempotency_key(request, data)
    if error:
        return error
    if profile.effective_role != UserProfile.Role.ADMIN:
        active = Handoff.objects.filter(conversation_id=conversation_id, status=Handoff.Status.ACCEPTED).first()
        if active and active.claimed_by != request.user.get_username():
            return JsonResponse({"error": "Somente o analista que assumiu a escala pode responder."}, status=403)
    try:
        message, created = send_human_reply(
            conversation_id=conversation_id, content=content.strip(),
            analyst=request.user.get_username(), idempotency_key=key,
        )
    except Conversation.DoesNotExist:
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    except ValueError as cause:
        return JsonResponse({"error": str(cause)}, status=409)
    return JsonResponse({"message": serialize_message(message), "created": created}, status=201 if created else 200)


def conversation_resolve(request, conversation_id):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    profile = profile_for(request)
    if profile.effective_role == UserProfile.Role.AGENT:
        return JsonResponse({"error": "Agentes de serviço não podem concluir escalas."}, status=403)
    try:
        scoped_conversations(profile).get(pk=conversation_id)
    except (Conversation.DoesNotExist, ValueError):
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    data, error = parse_json(request)
    if error:
        return error
    analyst = request.user.get_username()
    if profile.effective_role != UserProfile.Role.ADMIN:
        active = Handoff.objects.filter(conversation_id=conversation_id, status=Handoff.Status.ACCEPTED).first()
        if active and active.claimed_by != analyst:
            return JsonResponse({"error": "Somente o analista que assumiu a escala pode concluí-la."}, status=403)
    try:
        handoff = resolve_handoff(conversation_id=conversation_id, analyst=analyst)
    except Conversation.DoesNotExist:
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    except ValueError as cause:
        return JsonResponse({"error": str(cause)}, status=409)
    return JsonResponse({"handoff": serialize_handoff(handoff)})


def handoff_claim_next(request):
    """Distribuição por puxada: o analista recebe a próxima escala do seu escopo."""
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    profile = profile_for(request)
    if profile.effective_role == UserProfile.Role.AGENT:
        return JsonResponse({"error": "Agentes de serviço não podem assumir escalas."}, status=403)
    handoff = claim_next_handoff(analyst=request.user.get_username(), scope=scoped_conversations(profile))
    if handoff is None:
        return JsonResponse({"handoff": None, "message": "Nenhuma escala pendente no seu escopo."}, status=200)
    return JsonResponse({"handoff": serialize_handoff(handoff), "conversation_id": str(handoff.conversation_id)})


# --------------------------------------------------------------------------------------
# Entradas por token (sem sessão): canais simulados e atendente de IA via broker
# --------------------------------------------------------------------------------------

CHANNEL_FIELDS = {
    # canal: (campo do identificador do cliente, campos de texto)
    "whatsapp": ("from", ("text",)),
    "email": ("from", ("subject", "body")),
    "web": ("customer_id", ("text",)),
}


def _normalize_inbound(channel, data):
    ref_field, text_fields = CHANNEL_FIELDS[channel]
    raw_ref = data.get(ref_field)
    if not isinstance(raw_ref, str) or not raw_ref.strip() or len(raw_ref) > 200:
        raise ValueError(f"Campo {ref_field} obrigatório (até 200 caracteres).")
    parts = []
    for field in text_fields:
        value = data.get(field, "")
        if not isinstance(value, str):
            raise ValueError(f"Campo {field} deve ser texto.")
        if value.strip():
            parts.append(value.strip())
    content = "\n\n".join(parts)
    if not content or len(content) > 4000:
        raise ValueError("A mensagem deve ter entre 1 e 4000 caracteres.")
    brand = data.get("brand", "CloudWalk")
    if not isinstance(brand, str) or not brand.strip() or len(brand.strip()) > 100:
        raise ValueError("A marca deve ter entre 1 e 100 caracteres.")
    name = data.get("name") or "Cliente"
    if not isinstance(name, str) or len(name) > 120:
        raise ValueError("O nome deve ter até 120 caracteres.")
    provider_id = data.get("message_id")
    if provider_id is not None and (not isinstance(provider_id, str) or len(provider_id) > 200):
        raise ValueError("message_id deve ser texto de até 200 caracteres.")
    return raw_ref.strip(), content, brand.strip(), name.strip() or "Cliente", provider_id


@csrf_exempt
@require_POST
def channel_inbound(request, channel):
    """Webhook de entrada dos canais simulados (chat no app, WhatsApp, e-mail)."""
    if not bearer_token_matches(request.headers.get("Authorization"), settings.CHANNEL_INBOUND_TOKEN):
        return JsonResponse({"error": "Token de canal inválido."}, status=401)
    if channel not in CHANNEL_FIELDS:
        return JsonResponse({"error": "Canal inválido."}, status=404)
    data, error = parse_json(request)
    if error:
        return error
    try:
        raw_ref, content, brand, name, provider_id = _normalize_inbound(channel, data)
    except ValueError as cause:
        return JsonResponse({"error": str(cause)}, status=400)
    ref_hash = customer_ref_hash(brand=brand, channel=channel, raw_ref=raw_ref)
    allowed, retry_after = consume_customer_inbound_slot(ref_hash)
    if not allowed:
        response = JsonResponse({"error": "Limite de mensagens por cliente atingido.", "retry_after_seconds": retry_after}, status=429)
        response["Retry-After"] = str(retry_after)
        return response
    # O id do provedor vira chave de idempotência: reentregas do canal não duplicam a mensagem.
    key = uuid.uuid5(uuid.NAMESPACE_URL, f"inbound:{channel}:{provider_id}") if provider_id else uuid.uuid4()
    conversation, message, created = enqueue_incoming_message(
        content=content, idempotency_key=key, customer_name=name, brand=brand,
        channel=channel, customer_ref=raw_ref,
    )
    return JsonResponse(
        {"conversation_id": str(conversation.id), "message_id": str(message.id), "created": created},
        status=202 if created else 200,
    )


def agent_service_user():
    user, created = get_user_model().objects.get_or_create(
        username=settings.AGENT_SERVICE_USERNAME, defaults={"is_active": True}
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
        UserProfile.objects.filter(user=user).update(role=UserProfile.Role.AGENT, display_name="Agente de IA (mock)")
    return user


@csrf_exempt
@require_POST
def agent_actions(request):
    """API usada pelo broker para entregar as ações do atendente de IA (responder ou escalar)."""
    if not bearer_token_matches(request.headers.get("Authorization"), settings.AGENT_API_TOKEN):
        return JsonResponse({"error": "Token do atendente inválido."}, status=401)
    data, error = parse_json(request)
    if error:
        return error
    actor = f"assistant:{agent_service_user().get_username()}"
    try:
        status, details = apply_agent_action(data, actor=actor)
    except AgentActionError as cause:
        return JsonResponse({"error": str(cause)}, status=422)
    except ValueError as cause:
        return JsonResponse({"error": str(cause)}, status=409)
    return JsonResponse({"status": status, **details}, status=200)


@require_GET
def operations_metrics(request):
    """Indicadores operacionais para o painel e para o experimento."""
    denied = deny_unless_admin(request)
    if denied:
        return denied
    now = timezone.now()
    open_by_queue = (
        Conversation.objects.exclude(status=Conversation.Status.RESOLVED)
        .values("assigned_queue__name", "assigned_to")
        .annotate(total=Count("id"))
    )
    pending_handoffs = Handoff.objects.filter(status=Handoff.Status.PENDING)
    oldest = pending_handoffs.order_by("requested_at").first()
    backlog = OutboxEvent.objects.filter(published_at__isnull=True, failed_at__isnull=True)
    return JsonResponse({
        "generated_at": now.isoformat(),
        "open_conversations": [
            {"queue": row["assigned_queue__name"], "assigned_to": row["assigned_to"], "total": row["total"]}
            for row in open_by_queue
        ],
        "handoffs": {
            "pending": pending_handoffs.count(),
            "accepted": Handoff.objects.filter(status=Handoff.Status.ACCEPTED).count(),
            "oldest_pending_seconds": round((now - oldest.requested_at).total_seconds(), 1) if oldest else None,
            "by_requester": list(Handoff.objects.values("requested_by").annotate(total=Count("id")).order_by("-total")[:10]),
        },
        "webhooks": {
            "backlog": backlog.count(),
            "retrying": backlog.filter(attempts__gt=0).count(),
            "failed": OutboxEvent.objects.filter(failed_at__isnull=False).count(),
        },
        "assistant": {
            "replied": AuditEntry.objects.filter(action="assistant.replied").count(),
            "escalated": AuditEntry.objects.filter(action="assistant.escalated").count(),
            "skipped": AuditEntry.objects.filter(action="assistant.action_skipped").count(),
        },
    })
