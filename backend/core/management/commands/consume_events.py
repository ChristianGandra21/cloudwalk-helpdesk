import json
import logging
import os

from confluent_kafka import Consumer, KafkaError
from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Consome eventos do tópico inicial do help desk."

    def handle(self, *args, **options):
        consumer = Consumer(
            {
                "bootstrap.servers": os.getenv("REDPANDA_BROKERS", "localhost:9092"),
                "group.id": "helpdesk-starter-worker",
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
            }
        )
        consumer.subscribe(["helpdesk.incoming"])
        self.stdout.write(self.style.SUCCESS("Worker conectado ao tópico helpdesk.incoming."))

        try:
            while True:
                message = consumer.poll(1.0)
                if message is None:
                    continue
                if message.error():
                    if message.error().code() == KafkaError._PARTITION_EOF:
                        continue
                    raise RuntimeError(message.error())

                raw_value = message.value().decode("utf-8")
                try:
                    event = json.loads(raw_value)
                except json.JSONDecodeError:
                    logger.exception("Evento inválido; offset não confirmado.")
                    continue

                # Ponto de extensão: validar contrato, persistir idempotentemente
                # e acionar o agente simulado antes de confirmar o offset.
                logger.info("Evento recebido para futura implementação: %s", event)
                consumer.commit(message=message, asynchronous=False)
        except KeyboardInterrupt:
            self.stdout.write("Encerrando worker.")
        finally:
            consumer.close()
