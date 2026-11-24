"""Experimento técnico: carga em malha aberta + falhas injetadas + qualidade do handoff.

Envia mensagens sintéticas rotuladas pelos webhooks de canal (HTTP real), a uma taxa alvo fixa
(malha aberta: a taxa não depende da velocidade do sistema), e mede pelo banco:

- desfecho de cada mensagem (respondida / escalada / sem desfecho) e duplicatas;
- latência ponta a ponta (mensagem gravada -> ação do agente aplicada): p50, p95, p99, máx.;
- vazão de conclusão e atraso de fila (backlog de webhooks ao final do envio);
- matriz de confusão da decisão de escalar vs. rótulo (conjuntos "design" e "holdout");
- completude do handoff (resumo, motivo, contexto e solicitante preenchidos);
- estatísticas do broker (falhas injetadas, reentregas), lidas de GET /health.

Uso típico (dentro do container backend):
  python manage.py run_experiment --rates 5,20,50 --messages 300 --repetitions 3 --label baseline
"""

import csv
import json
import os
import math
import statistics
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from core.experiment_dataset import build_dataset
from core.models import AuditEntry, Handoff, Message, OutboxEvent
from core.routing import classify_message


def percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    return values[max(0, math.ceil(q * len(values)) - 1)]


def summarize(values):
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "p50": round(percentile(values, 0.50), 1),
        "p95": round(percentile(values, 0.95), 1),
        "p99": round(percentile(values, 0.99), 1),
        "max": round(max(values), 1),
        "mean": round(statistics.fmean(values), 1),
    }


def http_json(url, *, data=None, headers=None, timeout=10):
    request = Request(url, data=json.dumps(data).encode() if data is not None else None,
                      method="POST" if data is not None else "GET",
                      headers={"Content-Type": "application/json", **(headers or {})})
    started = time.perf_counter()
    try:
        with urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read() or b"{}")
            return response.status, body, (time.perf_counter() - started) * 1000
    except HTTPError as error:
        return error.code, {}, (time.perf_counter() - started) * 1000
    except (URLError, TimeoutError, OSError):
        return 0, {}, (time.perf_counter() - started) * 1000


class Command(BaseCommand):
    help = "Executa o experimento de carga, robustez e handoff com dados sintéticos."

    def add_arguments(self, parser):
        parser.add_argument("--base-url", default="http://localhost:8000")
        parser.add_argument("--broker-url", default="http://broker:8090")
        parser.add_argument("--rates", default="5,20,50", help="Taxas alvo em mensagens/s, separadas por vírgula.")
        parser.add_argument("--messages", type=int, default=300, help="Mensagens por execução.")
        parser.add_argument("--repetitions", type=int, default=3)
        parser.add_argument("--timeout", type=float, default=180, help="Espera máxima pelos desfechos após o envio (s).")
        parser.add_argument("--senders", type=int, default=32, help="Threads de envio HTTP.")
        parser.add_argument("--label", default="baseline", help="Nome do cenário (ex.: baseline, falhas).")
        parser.add_argument("--seed", type=int, default=7)
        parser.add_argument("--outage-start", type=float, default=None,
                            help="Segundos após o início do envio para derrubar o webhook do broker (exige BROKER_ADMIN_ENABLED=1).")
        parser.add_argument("--outage-seconds", type=float, default=0, help="Duração da indisponibilidade simulada do broker.")
        parser.add_argument("--output", default=os.getenv("EXPERIMENT_OUTPUT_DIR", str(Path(settings.BASE_DIR).parent / "experiments" / "results")))

    def handle(self, *args, **options):
        rates = [float(value) for value in options["rates"].split(",") if value.strip()]
        if not rates or any(rate <= 0 or rate > 1000 for rate in rates):
            raise CommandError("Use taxas entre 0 e 1000 msg/s.")
        if not 1 <= options["messages"] <= 20000:
            raise CommandError("Use --messages entre 1 e 20000.")
        output = Path(options["output"])
        output.mkdir(parents=True, exist_ok=True)
        stamp = timezone.now().strftime("%Y%m%dT%H%M%S")
        reports = []
        for rate in rates:
            for repetition in range(1, options["repetitions"] + 1):
                seed = options["seed"] * 1000 + repetition
                self.stdout.write(f"▶ {options['label']} · {rate:g} msg/s · repetição {repetition} …")
                report = self.run_once(rate=rate, repetition=repetition, run_seed=seed, options=options)
                reports.append(report)
                self.stdout.write(json.dumps({k: report[k] for k in ("rate_target", "rate_achieved", "outcomes", "latency_ms", "duplicates")}, ensure_ascii=False))
        base = output / f"{stamp}_{options['label']}"
        base.with_suffix(".json").write_text(json.dumps(reports, ensure_ascii=False, indent=2))
        self.write_csv(base.with_suffix(".csv"), reports)
        self.stdout.write(self.style.SUCCESS(f"Resultados: {base}.json e {base}.csv"))

    # ------------------------------------------------------------------ execução
    def run_once(self, *, rate, repetition, run_seed, options):
        seed = run_seed
        run_label = f"exp-{options['label']}-{uuid.uuid4().hex[:8]}"
        dataset = build_dataset(options["messages"], seed=seed, run_label=run_label)
        headers = {"Authorization": f"Bearer {settings.CHANNEL_INBOUND_TOKEN}"}
        broker_before = self.broker_stats(options["broker_url"])
        sent = {}

        def send(item):
            target = started + item["index"] / rate
            delay = target - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            status, body, rtt = http_json(f"{options['base_url']}/api/channels/{item['channel']}/inbound", data=item["body"], headers=headers)
            return item, status, body, rtt, time.perf_counter() - started

        outage = None
        if options["outage_start"] is not None and options["outage_seconds"] > 0:
            outage = threading.Thread(target=self.simulate_outage, args=(options,), daemon=True)
        started = time.perf_counter()
        if outage:
            outage.start()
        with ThreadPoolExecutor(max_workers=options["senders"]) as pool:
            results = list(pool.map(send, dataset))
        if outage:
            outage.join()
        send_seconds = max(result[4] for result in results)
        for item, status, body, rtt, _ in results:
            sent[item["index"]] = {"item": item, "status": status, "rtt": rtt, "message_id": body.get("message_id"), "conversation_id": body.get("conversation_id")}
        accepted = {index: row for index, row in sent.items() if row["status"] in (200, 202) and row["message_id"]}
        backlog_after_send = OutboxEvent.objects.filter(published_at__isnull=True, failed_at__isnull=True).count()

        message_ids = [row["message_id"] for row in accepted.values()]
        deadline = time.monotonic() + options["timeout"]
        outcomes = {}
        while time.monotonic() < deadline:
            close_old_connections()
            for entry in AuditEntry.objects.filter(
                action__in=["assistant.replied", "assistant.escalated"],
                details__source_message_id__in=message_ids,
            ).values("action", "details", "created_at"):
                outcomes.setdefault(entry["details"]["source_message_id"], []).append(entry)
            if len(outcomes) >= len(message_ids):
                break
            outcomes.clear()
            time.sleep(0.5)
        drain_seconds = time.perf_counter() - started
        return self.build_report(
            rate=rate, repetition=repetition, seed=seed, options=options, dataset=dataset, sent=sent, accepted=accepted,
            outcomes=outcomes, send_seconds=send_seconds, drain_seconds=drain_seconds,
            backlog_after_send=backlog_after_send, broker_before=broker_before,
            broker_after=self.broker_stats(options["broker_url"]),
        )

    def simulate_outage(self, options):
        url = f"{options['broker_url']}/admin/faults"
        time.sleep(options["outage_start"])
        status, _, _ = http_json(url, data={"webhook_503_rate": 1.0})
        if status != 200:
            self.stderr.write("Não foi possível simular a queda (BROKER_ADMIN_ENABLED=1?).")
            return
        self.stdout.write(f"  ✖ broker indisponível por {options['outage_seconds']:g} s")
        time.sleep(options["outage_seconds"])
        http_json(url, data={"webhook_503_rate": 0.0})
        self.stdout.write("  ✔ broker restabelecido")

    def broker_stats(self, url):
        status, body, _ = http_json(f"{url}/health", timeout=3)
        return body if status == 200 else {}

    # ------------------------------------------------------------------ métricas
    def build_report(self, *, rate, repetition, seed, options, dataset, sent, accepted, outcomes, send_seconds,
                     drain_seconds, backlog_after_send, broker_before, broker_after):
        created = {
            str(row["id"]): row["created_at"]
            for row in Message.objects.filter(id__in=[row["message_id"] for row in accepted.values()]).values("id", "created_at")
        }
        latencies, duplicates, decisions = [], 0, []
        for index, row in accepted.items():
            entries = outcomes.get(row["message_id"], [])
            if len(entries) > 1:
                duplicates += len(entries) - 1
            if entries:
                first = min(entries, key=lambda entry: entry["created_at"])
                latencies.append((first["created_at"] - created[row["message_id"]]).total_seconds() * 1000)
                decision = "escalate" if first["action"] == "assistant.escalated" else "reply"
            else:
                decision = None
            item = row["item"]
            decisions.append({"subset": item["subset"], "expected": item["expected"], "observed": decision, "text": item["text"],
                              "triage_ok": classify_message(item["text"])[0] == item["expected_category"],
                              "rule": entries[0]["details"].get("rule") if entries else None})
        reply_counts = {}
        for value in Message.objects.filter(in_reply_to__in=[row["message_id"] for row in accepted.values()]).values_list("in_reply_to", flat=True):
            reply_counts[str(value)] = reply_counts.get(str(value), 0) + 1
        duplicate_replies = sum(count - 1 for count in reply_counts.values() if count > 1)

        handoffs = Handoff.objects.filter(conversation_id__in=[row["conversation_id"] for row in accepted.values()], requested_by__startswith="assistant:")
        complete = sum(1 for handoff in handoffs if handoff.summary and handoff.reason and handoff.context.get("messages"))
        events = OutboxEvent.objects.filter(topic="message.received", payload__message_id__in=[row["message_id"] for row in accepted.values()])
        attempts = [event.attempts for event in events]

        def confusion(subset=None):
            rows = [row for row in decisions if row["observed"] and (subset is None or row["subset"] == subset)]
            tp = sum(1 for row in rows if row["expected"] == "escalate" and row["observed"] == "escalate")
            fp = sum(1 for row in rows if row["expected"] == "reply" and row["observed"] == "escalate")
            fn = sum(1 for row in rows if row["expected"] == "escalate" and row["observed"] == "reply")
            tn = sum(1 for row in rows if row["expected"] == "reply" and row["observed"] == "reply")
            return {
                "n": len(rows), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                "precision": round(tp / (tp + fp), 3) if tp + fp else None,
                "recall": round(tp / (tp + fn), 3) if tp + fn else None,
                "accuracy": round((tp + tn) / len(rows), 3) if rows else None,
            }

        holdout_errors = sorted({row["text"] for row in decisions if row["subset"] == "holdout" and row["observed"] and row["observed"] != row["expected"]})
        stats_before, stats_after = broker_before.get("stats", {}), broker_after.get("stats", {})
        statuses = {}
        for row in sent.values():
            statuses[str(row["status"])] = statuses.get(str(row["status"]), 0) + 1
        return {
            "label": options["label"],
            "outage": {"start_s": options["outage_start"], "seconds": options["outage_seconds"]} if options["outage_start"] is not None else None,
            "measured_at": timezone.now().isoformat(),
            "rate_target": rate,
            "rate_achieved": round(len(sent) / send_seconds, 2) if send_seconds else None,
            "repetition": repetition,
            "seed": seed,
            "messages": len(dataset),
            "http_status": statuses,
            "ingest_rtt_ms": summarize([row["rtt"] for row in sent.values()]),
            "outcomes": {
                "accepted": len(accepted),
                "with_outcome": len(outcomes),
                "without_outcome": len(accepted) - len(outcomes),
                "replied": sum(1 for row in decisions if row["observed"] == "reply"),
                "escalated": sum(1 for row in decisions if row["observed"] == "escalate"),
            },
            "duplicates": {"extra_outcomes": duplicates, "extra_replies": duplicate_replies},
            "latency_ms": summarize(latencies),
            "throughput": {
                "send_seconds": round(send_seconds, 2),
                "drain_seconds": round(drain_seconds, 2),
                "completed_per_second": round(len(outcomes) / drain_seconds, 2) if drain_seconds else None,
                "webhook_backlog_after_send": backlog_after_send,
            },
            "webhooks": {
                "events": len(attempts),
                "retried_events": sum(1 for value in attempts if value > 0),
                "max_attempts": max(attempts) if attempts else 0,
                "failed": events.filter(failed_at__isnull=False).count(),
            },
            "handoff": {
                "assistant_handoffs": handoffs.count(),
                "complete": complete,
                "decision_all": confusion(),
                "decision_design": confusion("design"),
                "decision_holdout": confusion("holdout"),
                "holdout_errors": holdout_errors,
                "triage_category_accuracy": round(sum(row["triage_ok"] for row in decisions) / len(decisions), 3) if decisions else None,
            },
            "broker": {
                "faults": broker_after.get("faults"),
                "delta": {key: stats_after.get(key, 0) - stats_before.get(key, 0) for key in stats_after},
            },
        }

    def write_csv(self, path, reports):
        columns = [
            ("label", lambda r: r["label"]), ("rate_target", lambda r: r["rate_target"]), ("rate_achieved", lambda r: r["rate_achieved"]),
            ("repetition", lambda r: r["repetition"]), ("messages", lambda r: r["messages"]),
            ("accepted", lambda r: r["outcomes"]["accepted"]), ("without_outcome", lambda r: r["outcomes"]["without_outcome"]),
            ("extra_outcomes", lambda r: r["duplicates"]["extra_outcomes"]), ("extra_replies", lambda r: r["duplicates"]["extra_replies"]),
            ("lat_p50_ms", lambda r: r["latency_ms"].get("p50")), ("lat_p95_ms", lambda r: r["latency_ms"].get("p95")),
            ("lat_p99_ms", lambda r: r["latency_ms"].get("p99")), ("lat_max_ms", lambda r: r["latency_ms"].get("max")),
            ("ingest_p95_ms", lambda r: r["ingest_rtt_ms"].get("p95")),
            ("completed_per_s", lambda r: r["throughput"]["completed_per_second"]),
            ("backlog_after_send", lambda r: r["throughput"]["webhook_backlog_after_send"]),
            ("retried_webhooks", lambda r: r["webhooks"]["retried_events"]),
            ("handoffs_complete", lambda r: f"{r['handoff']['complete']}/{r['handoff']['assistant_handoffs']}"),
            ("precision_all", lambda r: r["handoff"]["decision_all"]["precision"]), ("recall_all", lambda r: r["handoff"]["decision_all"]["recall"]),
            ("recall_holdout", lambda r: r["handoff"]["decision_holdout"]["recall"]),
            ("precision_holdout", lambda r: r["handoff"]["decision_holdout"]["precision"]),
        ]
        with open(path, "w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow([name for name, _ in columns])
            for report in reports:
                writer.writerow([getter(report) for _, getter in columns])
