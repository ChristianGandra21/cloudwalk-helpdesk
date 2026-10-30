from django.contrib import admin
from django.urls import path
from core.views import (
    conversation_collection, conversation_detail, conversation_handoff,
    conversation_human_reply, conversation_messages, conversation_resolve,
    handoff_claim_view, handoff_collection, health, queue_collection, queue_detail,
)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health", health, name="health"),
    path("api/conversations", conversation_collection, name="conversations"),
    path("api/conversations/<uuid:conversation_id>", conversation_detail, name="conversation-detail"),
    path("api/conversations/<uuid:conversation_id>/messages", conversation_messages, name="conversation-messages"),
    path("api/conversations/<uuid:conversation_id>/handoff", conversation_handoff, name="conversation-handoff"),
    path("api/conversations/<uuid:conversation_id>/replies", conversation_human_reply, name="conversation-human-reply"),
    path("api/conversations/<uuid:conversation_id>/resolve", conversation_resolve, name="conversation-resolve"),
    path("api/queues", queue_collection, name="queues"),
    path("api/queues/<uuid:queue_id>", queue_detail, name="queue-detail"),
    path("api/handoffs", handoff_collection, name="handoffs"),
    path("api/handoffs/<uuid:handoff_id>/claim", handoff_claim_view, name="handoff-claim"),
]
