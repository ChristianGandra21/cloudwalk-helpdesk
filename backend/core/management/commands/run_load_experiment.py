import json
import math
import os
import statistics
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from core.models import AuditEntry, Conversation, Message, OutboxEvent, ProcessedEvent
from core.services import enqueue_incoming_message


class Command(BaseCommand):
    help = "Executa um ensaio de carga com mensagens sintéticas pelo fluxo real de outbox e broker."

    def add_arguments(self, parser):
        parser.add_argument("--messages", type=int, default=25)
        parser.add_argument("--concurrency", type=int, default=4)
        parser.add_argument("--timeout", type=float, default=120)
        parser.add_argument("--keep-data", action="store_true")

    def handle(self, *args, **options):
        count = options["messages"]
        concurrency = options["concurrency"]
        timeout = options["timeout"]
        if not 1 <= count <= 500 or not 1 <= concurrency <= 16 or not 5 <= timeout <= 600:
            raise CommandError("Use --messages 1..500, --concurrency 1..16 e --timeout 5..600.")

        # Benchmarking with Groq would consume account quota and mix provider latency
        # with local broker/database measurements. Keep the experiment deterministic.
        if os.getenv("ASSISTANT_PROVIDER", "groq").strip().casefold() != "deterministic":
            raise CommandError(
                "O comando mede somente o pipeline local. Configure ASSISTANT_PROVIDER=deterministic "
                "e reinicie também o serviço worker antes de executá-lo."
            )

        prefix = f"Carga sintética {uuid.uuid4().hex[:10]}"
        submitted = []
        started = time.perf_counter()

        def submit(index):
            close_old_connections()
            try:
                message = f"{prefix}: solicito ajuda simulada com cartão, caso {index + 1}."
                conversation, incoming, created = enqueue_incoming_message(
                    content=message,
                    idempotency_key=uuid.uuid4(),
                    customer_name=f"{prefix} {index + 1}",
                    brand="CloudWalk",
                    channel=Conversation.Channel.WEB,
                )
                return {
                    "conversation_id": conversation.id,
                    "message_id": incoming.id,
                    "created_at": incoming.created_at,
                    "created": created,
                }
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(submit, index) for index in range(count)]
            for future in as_completed(futures):
                submitted.append(future.result())
        enqueue_seconds = time.perf_counter() - started
        conversation_ids = [item["conversation_id"] for item in submitted]
        created_at_by_conversation = {item["conversation_id"]: item["created_at"] for item in submitted}

        deadline = time.monotonic() + timeout
        responses = {}
        while time.monotonic() < deadline:
            rows = Message.objects.filter(
                conversation_id__in=conversation_ids,
                author=Message.Author.ASSISTANT,
            ).order_by("created_at").values("conversation_id", "created_at")
            for row in rows:
                responses.setdefault(row["conversation_id"], row["created_at"])
            if len(responses) == len(conversation_ids):
                break
            time.sleep(0.25)

        elapsed_seconds = time.perf_counter() - started
        latencies = sorted(
            (responses[conversation_id] - created_at).total_seconds() * 1000
            for conversation_id, created_at in created_at_by_conversation.items()
            if conversation_id in responses
        )
        p95 = latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)] if latencies else None
        modes = sorted({
            item.get("mode", "unknown")
            for item in AuditEntry.objects.filter(
                conversation_id__in=conversation_ids,
                action="assistant.replied",
            ).values_list("details", flat=True)
        })
        report = {
            "experiment": "synthetic_helpdesk_pipeline",
            "measured_at": timezone.now().isoformat(),
            "provider": "deterministic",
            "observed_provider_modes": modes,
            "messages_submitted": count,
            "responses_received": len(responses),
            "timed_out": count - len(responses),
            "concurrency": concurrency,
            "timeout_seconds": timeout,
            "enqueue_seconds": round(enqueue_seconds, 3),
            "end_to_end_seconds": round(elapsed_seconds, 3),
            "enqueue_messages_per_second": round(count / enqueue_seconds, 2) if enqueue_seconds else None,
            "completed_messages_per_second": round(len(responses) / elapsed_seconds, 2) if elapsed_seconds else None,
            "latency_ms": {
                "median": round(statistics.median(latencies), 2) if latencies else None,
                "p95": round(p95, 2) if p95 is not None else None,
                "max": round(max(latencies), 2) if latencies else None,
            },
            "data_policy": "synthetic only; generated application records are retained",
        }
        isolated_pipeline = modes == ["deterministic"]
        if len(responses) == len(conversation_ids) and isolated_pipeline and not options["keep_data"]:
            event_ids = list(OutboxEvent.objects.filter(
                payload__conversation_id__in=[str(value) for value in conversation_ids]
            ).values_list("payload__event_id", flat=True))
            ProcessedEvent.objects.filter(pk__in=event_ids).delete()
            OutboxEvent.objects.filter(
                payload__conversation_id__in=[str(value) for value in conversation_ids]
            ).delete()
            Conversation.objects.filter(pk__in=conversation_ids, customer_name__startswith=prefix).delete()
            report["data_policy"] = "synthetic only; completed application records were deleted; broker topic history may remain"
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))

        if len(responses) != count:
            raise CommandError("Ensaio incompleto; registros foram mantidos para diagnóstico.")
        if not isolated_pipeline:
            raise CommandError("O worker usou outro modo; registros foram mantidos e a medição não é comparável.")
