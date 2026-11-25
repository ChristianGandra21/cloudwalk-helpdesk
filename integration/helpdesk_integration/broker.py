"""Broker de mensageria entre o help desk e o atendente de IA.

Ida:   help desk --(webhook HMAC)--> broker --(Kafka: helpdesk.incoming)--> agente
Volta: agente --(Kafka: agent.actions)--> broker --(API REST + token)--> help desk

Garantias:
- O webhook só recebe 202 depois do ACK do Kafka; sem ACK devolve 503 e o help desk tenta de novo.
- A ação só tem o offset confirmado depois de a API responder 2xx. Erros 5xx/rede/429 são tentados
  de novo com backoff; 4xx (ação inválida) vai para a dead-letter e não bloqueia a partição.
- A deduplicação fica nas pontas (event_id/action_id); o broker é at-least-once por desenho.
"""

from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from helpdesk_integration import signing
from helpdesk_integration.bus import Bus, BusError, bus_from_env
from helpdesk_integration.config import (
    EVENT_ROUTES,
    TOPIC_AGENT_ACTIONS,
    TOPIC_DEAD_LETTER,
    TOPIC_EVENTS,
    BrokerConfig,
)

logger = logging.getLogger("broker")


class Stats:
    def __init__(self):
        self._lock = threading.Lock()
        self.values = {
            "webhooks_accepted": 0,
            "webhooks_rejected_signature": 0,
            "webhooks_injected_503": 0,
            "publish_failures": 0,
            "duplicates_published": 0,
            "actions_delivered": 0,
            "actions_duplicate_injected": 0,
            "actions_retried": 0,
            "actions_dead_lettered": 0,
        }

    def incr(self, key, amount=1):
        with self._lock:
            self.values[key] = self.values.get(key, 0) + amount

    def snapshot(self):
        with self._lock:
            return dict(self.values)


class Broker:
    def __init__(self, bus: Bus, config: BrokerConfig, *, rng: random.Random | None = None):
        self.bus = bus
        self.config = config
        self.stats = Stats()
        self.rng = rng or random.Random()
        self._stop = threading.Event()
        self._server: ThreadingHTTPServer | None = None
        self._threads: list[threading.Thread] = []

    # ---------------------------------------------------------------- webhook -> Kafka
    def handle_webhook(self, body: bytes, signature: str | None) -> tuple[int, dict]:
        if not signing.verify(self.config.signing_secret, body, signature):
            self.stats.incr("webhooks_rejected_signature")
            return 401, {"error": "assinatura inválida"}
        try:
            event = json.loads(body)
            event_type = event["event_type"]
            event_id = event["event_id"]
            key = str(event.get("conversation_id") or event_id)
        except (ValueError, KeyError, TypeError):
            return 400, {"error": "evento inválido"}
        if self.rng.random() < self.config.faults.webhook_503_rate:
            self.stats.incr("webhooks_injected_503")
            return 503, {"error": "falha injetada"}
        topic = EVENT_ROUTES.get(event_type, TOPIC_EVENTS)
        try:
            self.bus.produce(topic, key, body)
            if self.rng.random() < self.config.faults.publish_duplicate_rate:
                self.bus.produce(topic, key, body)
                self.stats.incr("duplicates_published")
        except BusError as error:
            self.stats.incr("publish_failures")
            logger.warning("Kafka indisponível (%s); help desk tentará de novo.", error)
            return 503, {"error": "broker indisponível"}
        self.stats.incr("webhooks_accepted")
        return 202, {"accepted": event_id, "topic": topic}

    # ---------------------------------------------------------------- Kafka -> API
    def _post_action(self, body: bytes) -> int:
        request = Request(
            f"{self.config.helpdesk_url}/api/agent/actions",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.agent_api_token}",
                "User-Agent": "cloudwalk-broker/1.0",
            },
        )
        try:
            with urlopen(request, timeout=self.config.http_timeout) as response:
                response.read()
                return response.status
        except HTTPError as error:
            return error.code

    def deliver_action(self, body: bytes) -> str:
        """Retorna 'delivered', 'dead_letter' ou 'retry'."""
        try:
            status = self._post_action(body)
        except (URLError, TimeoutError, OSError) as error:
            logger.warning("API do help desk indisponível: %s", error)
            return "retry"
        if 200 <= status < 300:
            if self.rng.random() < self.config.faults.action_duplicate_rate:
                self.stats.incr("actions_duplicate_injected")
                try:
                    self._post_action(body)
                except (URLError, TimeoutError, OSError):
                    pass
            self.stats.incr("actions_delivered")
            return "delivered"
        if status == 429 or status >= 500:
            return "retry"
        return "dead_letter"

    def run_action_relay(self, *, group="broker-action-relay", poll_timeout=0.5, member=0, members=1):
        consumer = self.bus.consumer(group, [TOPIC_AGENT_ACTIONS], member=member, members=members)
        attempts = 0
        try:
            while not self._stop.is_set():
                try:
                    message = consumer.poll(poll_timeout)
                except BusError as error:
                    logger.error("Falha ao ler do Kafka (%s); nova tentativa em 2 s.", error)
                    self._stop.wait(2.0)
                    continue
                if message is None:
                    continue
                outcome = self.deliver_action(message.value)
                if outcome == "retry":
                    attempts += 1
                    self.stats.incr("actions_retried")
                    consumer.rewind(message)
                    self._stop.wait(min(10.0, 0.2 * (2 ** min(attempts, 6))))
                    continue
                attempts = 0
                if outcome == "dead_letter":
                    self.stats.incr("actions_dead_lettered")
                    try:
                        self.bus.produce(TOPIC_DEAD_LETTER, message.key.decode() if message.key else None, message.value)
                    except BusError:
                        consumer.rewind(message)
                        continue
                consumer.commit(message)
        finally:
            consumer.close()

    # ---------------------------------------------------------------- HTTP
    def make_handler(self):
        broker = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/health":
                    self._send(200, {"status": "ok", "faults": broker.config.faults.as_dict(), "stats": broker.stats.snapshot()})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                if self.path == "/admin/faults" and broker.config.admin_enabled:
                    length = int(self.headers.get("Content-Length") or 0)
                    try:
                        changes = json.loads(self.rfile.read(length) or b"{}")
                        for name, value in changes.items():
                            if not hasattr(broker.config.faults, name):
                                raise ValueError(name)
                            setattr(broker.config.faults, name, min(max(float(value), 0.0), 1.0))
                    except (ValueError, TypeError, AttributeError):
                        self._send(400, {"error": "falha desconhecida"})
                        return
                    logger.warning("Falhas alteradas em tempo de execução: %s", broker.config.faults.as_dict())
                    self._send(200, {"faults": broker.config.faults.as_dict()})
                    return
                if self.path != "/webhooks/helpdesk":
                    self._send(404, {"error": "not found"})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 256 * 1024:
                    self._send(413 if length else 400, {"error": "corpo inválido"})
                    return
                body = self.rfile.read(length)
                status, payload = broker.handle_webhook(body, self.headers.get(signing.SIGNATURE_HEADER))
                self._send(status, payload)

        return Handler

    def start(self, *, http=True, action_relay=True, action_workers=1):
        if http:
            self._server = ThreadingHTTPServer((self.config.host, self.config.port), self.make_handler())
            self._server.daemon_threads = True
            self.config.port = self._server.server_address[1]
            self._threads.append(threading.Thread(target=self._server.serve_forever, name="broker-http", daemon=True))
        if action_relay:
            for member in range(action_workers):
                self._threads.append(threading.Thread(
                    target=self.run_action_relay, kwargs={"member": member, "members": action_workers},
                    name=f"broker-actions-{member}", daemon=True,
                ))
        for thread in self._threads:
            thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._server:
            self._server.shutdown()
            self._server.server_close()
        for thread in self._threads:
            thread.join(timeout=5)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    config = BrokerConfig.from_env()
    workers = max(1, int(os.getenv("BROKER_ACTION_WORKERS", "2")))
    broker = Broker(bus_from_env(), config).start(action_workers=workers)
    logger.info("Broker ouvindo webhooks em :%s; repassando ações para %s; falhas injetadas: %s",
                config.port, config.helpdesk_url, config.faults.as_dict())
    try:
        while True:
            time.sleep(15)
            if not all(thread.is_alive() for thread in broker._threads):
                logger.error("Uma thread do broker parou; encerrando para reinício.")
                raise SystemExit(1)
    except KeyboardInterrupt:
        broker.stop()


if __name__ == "__main__":
    main()
