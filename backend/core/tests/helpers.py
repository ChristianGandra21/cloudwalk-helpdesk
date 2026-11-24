import json
import uuid

from django.contrib.auth import get_user_model
from django.test import Client

from core.models import Queue, UserProfile
from core.services import enqueue_incoming_message

CHANNEL_TOKEN = "test-channel-token"
AGENT_TOKEN = "test-agent-token"
WEBHOOK_SECRET = "test-webhook-secret"

TEST_SETTINGS = {
    "CHANNEL_INBOUND_TOKEN": CHANNEL_TOKEN,
    "AGENT_API_TOKEN": AGENT_TOKEN,
    "WEBHOOK_SIGNING_SECRET": WEBHOOK_SECRET,
    "INBOUND_MESSAGES_PER_CUSTOMER_PER_MINUTE": 1000,
    "INCOMING_MESSAGES_PER_MINUTE": 1000,
}


def make_user(username, role=UserProfile.Role.ANALYST, brands=None, queues=None, superuser=False):
    User = get_user_model()
    if superuser:
        user = User.objects.create_superuser(username=username, password="x")
    else:
        user = User.objects.create_user(username=username, password="x")
    profile = user.profile
    profile.role = role
    profile.brands = brands or []
    profile.save()
    if queues:
        profile.queues.set(queues)
    return user


def logged_client(user):
    client = Client()
    client.force_login(user)
    return client


def new_message(content="Quando cai meu repasse?", brand="InfinitePay", channel="whatsapp", customer_ref=None, **extra):
    return enqueue_incoming_message(
        content=content, idempotency_key=uuid.uuid4(), customer_name="Cliente Teste", brand=brand,
        channel=channel, customer_ref=customer_ref, **extra,
    )


def post_json(client, url, data, **headers):
    return client.post(url, data=json.dumps(data), content_type="application/json", **headers)


def action_payload(conversation, message, **overrides):
    payload = {
        "action_id": str(uuid.uuid4()),
        "source_event_id": str(uuid.uuid4()),
        "conversation_id": str(conversation.id),
        "message_id": str(message.id),
        "type": "reply",
        "content": "Resposta do agente",
        "decision": {"intent": "repasse", "rule": "A1_repasse", "tools": ["consultar_repasse"], "confidence": 0.9},
    }
    payload.update(overrides)
    return payload


def queue(name):
    return Queue.objects.get(name=name)
