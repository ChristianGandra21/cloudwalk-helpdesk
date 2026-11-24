from django.contrib import admin

from core.models import AuditEntry, Conversation, Customer, Handoff, Message, OutboxEvent, ProcessedEvent, Queue, UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "display_name", "role")
    list_filter = ("role",)
    search_fields = ("user__username", "user__email", "display_name")
    filter_horizontal = ("queues",)


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0
    readonly_fields = ("id", "direction", "content", "created_at")


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ("id", "customer_name", "brand", "assigned_queue", "priority", "assigned_to", "status", "updated_at")
    list_filter = ("brand", "channel", "status", "assigned_to", "priority")
    search_fields = ("customer_name", "brand", "id")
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
    list_display = ("id", "topic", "created_at", "published_at", "attempts", "failed_at")
    list_filter = ("topic",)
    readonly_fields = ("id", "topic", "payload", "created_at", "published_at", "attempts", "last_error", "next_attempt_at", "failed_at")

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


@admin.register(Queue)
class QueueAdmin(admin.ModelAdmin):
    list_display = ("name", "brand", "team", "category", "min_priority", "max_priority", "routing_order", "active")
    list_filter = ("active", "brand", "team", "category")
    search_fields = ("name", "brand", "team", "category")


@admin.register(Handoff)
class HandoffAdmin(admin.ModelAdmin):
    list_display = ("conversation", "status", "requested_by", "claimed_by", "requested_at")
    list_filter = ("status", "requested_by")
    readonly_fields = ("id", "conversation", "summary", "context", "reason", "requested_by", "status", "claimed_by", "requested_at", "claimed_at", "completed_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("display_name", "brand", "created_at")
    list_filter = ("brand",)
    readonly_fields = ("id", "brand", "ref_hash", "created_at")
