"""Database-backed limits for actions that can trigger paid or quota-limited work."""

import hashlib
import hmac
import math
from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from core.models import IncomingMessageWindow


def consume_incoming_message_slot(user):
    """Consume one per-user minute slot and return (allowed, retry_after_seconds)."""
    return _consume_slot(f"incoming-messages:{user.pk}", settings.INCOMING_MESSAGES_PER_MINUTE)


def consume_customer_inbound_slot(customer_ref_hash):
    """Limite por cliente nos canais de entrada (protege contra loops e abuso)."""
    return _consume_slot(
        f"inbound-customer:{customer_ref_hash}", settings.INBOUND_MESSAGES_PER_CUSTOMER_PER_MINUTE
    )


def _consume_slot(actor_key, limit):
    now = timezone.now()
    window_start = now.replace(second=0, microsecond=0)
    actor_hash = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        actor_key.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    table = connection.ops.quote_name(IncomingMessageWindow._meta.db_table)
    actor_column = connection.ops.quote_name("actor_hash")
    window_column = connection.ops.quote_name("window_start")
    count_column = connection.ops.quote_name("request_count")

    statement = (
        f"INSERT INTO {table} ({actor_column}, {window_column}, {count_column}) VALUES (%s, %s, 1) "
        f"ON CONFLICT ({actor_column}, {window_column}) DO UPDATE "
        f"SET {count_column} = {table}.{count_column} + 1 RETURNING {count_column}"
    )
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(statement, [actor_hash, window_start])
            request_count = cursor.fetchone()[0]
        if request_count == 1:
            IncomingMessageWindow.objects.filter(window_start__lt=now - timedelta(hours=2)).delete()

    retry_after = max(1, math.ceil((window_start + timedelta(minutes=1) - now).total_seconds()))
    return request_count <= limit, retry_after
