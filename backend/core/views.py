import json
import uuid
from json import JSONDecodeError

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from core.models import AuditEntry, Conversation, Message
from core.services import enqueue_incoming_message


def serialize_message(message):
    return {
        "id": str(message.id),
        "direction": message.direction,
        "content": message.content,
        "created_at": message.created_at.isoformat(),
    }


def serialize_conversation(conversation, include_details=True):
    result = {
        "id": str(conversation.id),
        "customer_name": conversation.customer_name,
        "channel": conversation.channel,
        "status": conversation.status,
        "created_at": conversation.created_at.isoformat(),
        "updated_at": conversation.updated_at.isoformat(),
    }
    if include_details:
        result["messages"] = [serialize_message(message) for message in conversation.messages.all()]
        result["audit"] = [
            {"action": entry.action, "details": entry.details, "created_at": entry.created_at.isoformat()}
            for entry in conversation.audit_entries.all()
        ]
    else:
        latest = conversation.messages.order_by("-created_at").first()
        result["last_message"] = latest.content if latest else "Sem mensagens"
    return result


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
    items = Conversation.objects.all()[:100]
    return JsonResponse({"items": [serialize_conversation(item, include_details=False) for item in items]})


@csrf_exempt
def conversation_collection(request):
    if request.method == "GET":
        return conversations(request)
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
    data, error = parse_json(request)
    if error:
        return error
    content = data.get("content", "")
    customer_name = str(data.get("customer_name", "Cliente de demonstração")).strip()
    channel = data.get("channel", Conversation.Channel.WEB)
    if not isinstance(content, str) or not content.strip() or len(content) > 4000:
        return JsonResponse({"error": "A mensagem deve ter entre 1 e 4000 caracteres."}, status=400)
    if not customer_name or len(customer_name) > 120:
        return JsonResponse({"error": "O nome deve ter entre 1 e 120 caracteres."}, status=400)
    if channel not in Conversation.Channel.values:
        return JsonResponse({"error": "Canal inválido."}, status=400)
    key, error = idempotency_key(request, data)
    if error:
        return error
    conversation, _, created = enqueue_incoming_message(
        content=content.strip(), idempotency_key=key, customer_name=customer_name, channel=channel
    )
    conversation.refresh_from_db()
    return JsonResponse({"conversation": serialize_conversation(conversation), "created": created}, status=201 if created else 200)


@require_GET
def conversation_detail(request, conversation_id):
    try:
        conversation = Conversation.objects.get(pk=conversation_id)
    except (Conversation.DoesNotExist, ValueError):
        return JsonResponse({"error": "Conversa não encontrada."}, status=404)
    return JsonResponse({"conversation": serialize_conversation(conversation)})


@csrf_exempt
def conversation_messages(request, conversation_id):
    if request.method != "POST":
        return JsonResponse({"error": "Método não permitido."}, status=405)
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
