import json
import logging
import os

from confluent_kafka import Consumer, KafkaError, Producer
from django.core.management.base import BaseCommand

from core.services import process_incoming_event

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Consome mensagens recebidas e gera respostas determinísticas idempotentes."

    def handle(self, *args, **options):
        brokers = os.getenv("REDPANDA_BROKERS", "localhost:9092")
        consumer = Consumer({
            "bootstrap.servers": brokers,
            "group.id": "helpdesk-response-worker-v1",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        })
        dead_letter = Producer({"bootstrap.servers": brokers})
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
                raw_value = message.value()
                try:
                    event = json.loads(raw_value.decode("utf-8"))
                    if not isinstance(event, dict):
                        raise ValueError("O evento precisa ser um objeto JSON.")
                    if event.get("event_type") != "message.received":
                        raise ValueError("Tipo de evento não suportado.")
                    for field in ("event_id", "conversation_id", "message_id", "content"):
                        if field not in event:
                            raise ValueError(f"Campo obrigatório ausente: {field}.")
                    if not isinstance(event["content"], str) or not event["content"].strip() or len(event["content"]) > 4000:
                        raise ValueError("Conteúdo da mensagem inválido.")
                    process_incoming_event(event)
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError, KeyError) as error:
                    logger.error("Evento inválido enviado à DLQ: %s", error)
                    dead_letter.produce("helpdesk.dead-letter", key=message.key(), value=raw_value)
                    if dead_letter.flush(10):
                        logger.error("DLQ indisponível; offset mantido para nova tentativa.")
                        continue
                except Exception:
                    logger.exception("Erro transitório ao processar evento; offset mantido para nova tentativa.")
                    continue
                consumer.commit(message=message, asynchronous=False)
        except KeyboardInterrupt:
            self.stdout.write("Encerrando worker.")
        finally:
            consumer.close()
            dead_letter.flush(10)
