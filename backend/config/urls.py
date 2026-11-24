from django.contrib import admin
from django.urls import path
from core.auth_views import csrf_cookie, current_user, login_view, logout_view
from core.views import (
    conversation_collection, conversation_detail, conversation_handoff,
    conversation_human_reply, conversation_messages, conversation_resolve,
    handoff_claim_view, handoff_collection, health, queue_collection, queue_detail,
    agent_actions, channel_inbound, handoff_claim_next, operations_metrics,
)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health", health, name="health"),
    path("api/auth/csrf", csrf_cookie, name="auth-csrf"),
    path("api/auth/login", login_view, name="auth-login"),
    path("api/auth/logout", logout_view, name="auth-logout"),
    path("api/auth/me", current_user, name="auth-me"),
    path("api/conversations", conversation_collection, name="conversations"),
    path("api/conversations/<uuid:conversation_id>", conversation_detail, name="conversation-detail"),
    path("api/conversations/<uuid:conversation_id>/messages", conversation_messages, name="conversation-messages"),
    path("api/conversations/<uuid:conversation_id>/handoff", conversation_handoff, name="conversation-handoff"),
    path("api/conversations/<uuid:conversation_id>/replies", conversation_human_reply, name="conversation-human-reply"),
    path("api/conversations/<uuid:conversation_id>/resolve", conversation_resolve, name="conversation-resolve"),
    path("api/queues", queue_collection, name="queues"),
    path("api/queues/<uuid:queue_id>", queue_detail, name="queue-detail"),
    path("api/handoffs", handoff_collection, name="handoffs"),
    path("api/handoffs/next", handoff_claim_next, name="handoff-claim-next"),
    path("api/channels/<str:channel>/inbound", channel_inbound, name="channel-inbound"),
    path("api/agent/actions", agent_actions, name="agent-actions"),
    path("api/metrics", operations_metrics, name="metrics"),
    path("api/handoffs/<uuid:handoff_id>/claim", handoff_claim_view, name="handoff-claim"),
]
