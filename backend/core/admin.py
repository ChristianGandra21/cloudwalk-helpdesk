from django.contrib import admin

from core.models import AuditEntry, Conversation, Message, OutboxEvent, ProcessedEvent


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0
    readonly_fields = ("id", "direction", "content", "created_at")


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ("id", "customer_name", "channel", "status", "updated_at")
    list_filter = ("channel", "status")
    search_fields = ("customer_name", "id")
    inlines = (MessageInline,)


@admin.register(AuditEntry)
class AuditEntryAdmin(admin.ModelAdmin):
    list_display = ("conversation", "action", "created_at")
    readonly_fields = ("id", "conversation", "action", "details", "created_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OutboxEvent)
class OutboxEventAdmin(admin.ModelAdmin):
    list_display = ("id", "topic", "created_at", "published_at", "attempts")
    readonly_fields = ("id", "topic", "payload", "created_at", "published_at", "attempts", "last_error")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ProcessedEvent)
class ProcessedEventAdmin(admin.ModelAdmin):
    list_display = ("id", "processed_at")
    readonly_fields = ("id", "processed_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
