from django.contrib import admin
from django.urls import path
from core.views import conversation_collection, conversation_detail, conversation_messages, health

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health", health, name="health"),
    path("api/conversations", conversation_collection, name="conversations"),
    path("api/conversations/<uuid:conversation_id>", conversation_detail, name="conversation-detail"),
    path("api/conversations/<uuid:conversation_id>/messages", conversation_messages, name="conversation-messages"),
]
