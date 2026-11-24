import uuid
from django.conf import settings

from django.db import models
from django.db.models import Q
from django.core.validators import MaxValueValidator, MinValueValidator


class UserProfile(models.Model):
    class Role(models.TextChoices):
        ADMIN = "admin", "Administrador"
        ANALYST = "analyst", "Analista"
        AGENT = "agent", "Agente de serviço"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    display_name = models.CharField(max_length=120, blank=True)
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.ANALYST)
    brands = models.JSONField(default=list, blank=True)
    queues = models.ManyToManyField("Queue", blank=True, related_name="profiles")

    @property
    def effective_role(self):
        return self.Role.ADMIN if self.user.is_superuser else self.role

    @property
    def name(self):
        return self.display_name or self.user.get_full_name() or self.user.get_username()

    def __str__(self):
        return f"{self.name} ({self.get_role_display()})"


class Queue(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, unique=True)
    brand = models.CharField(max_length=100, blank=True, help_text="Em branco corresponde a qualquer marca.")
    team = models.CharField(max_length=120)
    category = models.CharField(max_length=40, blank=True, help_text="Em branco corresponde a qualquer categoria.")
    min_priority = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(5)])
    max_priority = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(5)])
    routing_order = models.PositiveIntegerField(default=100)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["routing_order", "name"]
        constraints = [
            models.CheckConstraint(condition=Q(min_priority__lte=models.F("max_priority")), name="queue_priority_range_valid"),
        ]

    def __str__(self):
        return self.name


class Customer(models.Model):
    """Cliente sintético identificado por hash do identificador do canal (sem guardar o valor bruto)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.CharField(max_length=100)
    ref_hash = models.CharField(max_length=64)
    display_name = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["brand", "ref_hash"], name="customer_brand_ref_unique")]

    def __str__(self):
        return f"{self.display_name} ({self.brand})"


class Conversation(models.Model):
    class Channel(models.TextChoices):
        WHATSAPP = "whatsapp", "WhatsApp simulado"
        EMAIL = "email", "E-mail simulado"
        WEB = "web", "Web"

    class Status(models.TextChoices):
        OPEN = "open", "Aberta"
        WAITING = "waiting", "Aguardando cliente"
        ESCALATED = "escalated", "Aguardando analista"
        HUMAN_ACTIVE = "human_active", "Em atendimento humano"
        RESOLVED = "resolved", "Resolvida"

    class Assignee(models.TextChoices):
        ASSISTANT = "assistant", "Agente simulado"
        HUMAN = "human", "Analista humano"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(Customer, related_name="conversations", null=True, blank=True, on_delete=models.SET_NULL)
    customer_name = models.CharField(max_length=120)
    brand = models.CharField(max_length=100, default="CloudWalk")
    channel = models.CharField(max_length=20, choices=Channel.choices, default=Channel.WEB)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    category = models.CharField(max_length=40, default="other")
    priority = models.PositiveSmallIntegerField(default=3, validators=[MinValueValidator(1), MaxValueValidator(5)])
    assigned_to = models.CharField(max_length=12, choices=Assignee.choices, default=Assignee.ASSISTANT)
    assigned_queue = models.ForeignKey(Queue, related_name="conversations", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]


class Message(models.Model):
    class Direction(models.TextChoices):
        INCOMING = "incoming", "Recebida"
        OUTGOING = "outgoing", "Enviada"
        SYSTEM = "system", "Sistema"

    class Author(models.TextChoices):
        CUSTOMER = "customer", "Cliente"
        ASSISTANT = "assistant", "Agente simulado"
        ANALYST = "analyst", "Analista"
        SYSTEM = "system", "Sistema"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(Conversation, related_name="messages", on_delete=models.CASCADE)
    direction = models.CharField(max_length=12, choices=Direction.choices)
    author = models.CharField(max_length=12, choices=Author.choices, default=Author.CUSTOMER)
    content = models.TextField(max_length=4000)
    idempotency_key = models.UUIDField(null=True, blank=True, unique=True)
    in_reply_to = models.UUIDField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class OutboxEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    topic = models.CharField(max_length=160)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["published_at", "created_at"], name="core_outbox_pub_created_idx"),
            models.Index(fields=["published_at", "failed_at", "next_attempt_at"], name="core_outbox_due_idx"),
        ]


class ProcessedEvent(models.Model):
    """Chave de idempotência de ações já aplicadas (ex.: action_id enviado pelo agente)."""

    id = models.UUIDField(primary_key=True, editable=False)
    processed_at = models.DateTimeField(auto_now_add=True)


class IncomingMessageWindow(models.Model):
    actor_hash = models.CharField(max_length=64)
    window_start = models.DateTimeField()
    request_count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["actor_hash", "window_start"], name="incoming_msg_window_unique"),
        ]
        indexes = [models.Index(fields=["window_start"], name="incoming_msg_window_start_idx")]


class Handoff(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pendente"
        ACCEPTED = "accepted", "Assumido"
        COMPLETED = "completed", "Concluído"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(Conversation, related_name="handoffs", on_delete=models.CASCADE)
    summary = models.TextField()
    context = models.JSONField(default=dict)
    reason = models.TextField(blank=True)
    requested_by = models.CharField(max_length=120, default="operator")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    claimed_by = models.CharField(max_length=120, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-requested_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["conversation"],
                condition=Q(status__in=["pending", "accepted"]),
                name="one_active_handoff_per_conversation",
            ),
        ]


class AuditEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(Conversation, related_name="audit_entries", on_delete=models.CASCADE)
    action = models.CharField(max_length=80)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
