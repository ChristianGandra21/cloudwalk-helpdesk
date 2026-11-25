"""Abstração mínima de mensageria (Kafka/Redpanda em produção; memória em testes).

Semântica exigida pelos consumidores: at-least-once.
- `produce` só retorna depois do ACK do broker (ou levanta exceção).
- O consumidor confirma o offset (`commit`) somente após processar com sucesso.
- Em falha transitória, `rewind` reposiciona a partição para reler a mesma mensagem.
"""

from __future__ import annotations

import logging
import os
import threading
import zlib
from dataclasses import dataclass
from typing import Protocol


@dataclass
class BusMessage:
    topic: str
    partition: int
    offset: int
    key: bytes | None
    value: bytes


class Consumer(Protocol):
    def poll(self, timeout: float) -> BusMessage | None: ...
    def commit(self, message: BusMessage) -> None: ...
    def rewind(self, message: BusMessage) -> None: ...
    def close(self) -> None: ...


class Bus(Protocol):
    def produce(self, topic: str, key: str | None, value: bytes, timeout: float = 10.0) -> None: ...
    def consumer(self, group: str, topics: list[str], member: int = 0, members: int = 1) -> Consumer: ...


logger = logging.getLogger("bus")


class BusError(RuntimeError):
    pass


# --------------------------------------------------------------------------------------
# Kafka / Redpanda
# --------------------------------------------------------------------------------------

class KafkaBus:
    def __init__(self, brokers: str | None = None):
        from confluent_kafka import Producer

        self.brokers = brokers or os.getenv("REDPANDA_BROKERS", "localhost:19092")
        self._producer = Producer({
            "bootstrap.servers": self.brokers,
            "enable.idempotence": True,
            "acks": "all",
            "linger.ms": 2,
        })
        self._lock = threading.Lock()

    def produce(self, topic, key, value, timeout=10.0):
        errors = []

        def on_delivery(error, _message):
            if error is not None:
                errors.append(error)

        with self._lock:
            self._producer.produce(topic, key=key.encode() if key else None, value=value, on_delivery=on_delivery)
            remaining = self._producer.flush(timeout)
        if remaining:
            raise BusError(f"{remaining} mensagem(ns) sem confirmação do broker após {timeout}s")
        if errors:
            raise BusError(str(errors[0]))

    def consumer(self, group, topics, member=0, members=1):
        # No Kafka a divisão de partições entre membros do grupo é feita pelo próprio coordenador.
        return _KafkaConsumer(self.brokers, group, topics)


class _KafkaConsumer:
    def __init__(self, brokers, group, topics):
        from confluent_kafka import Consumer as RawConsumer

        self._consumer = RawConsumer({
            "bootstrap.servers": brokers,
            "group.id": group,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            "enable.partition.eof": False,
        })
        self._consumer.subscribe(topics)

    def poll(self, timeout):
        message = self._consumer.poll(timeout)
        if message is None:
            return None
        error = message.error()
        if error:
            # Erros transitórios (broker reiniciando, tópico ainda não criado, rebalance) são
            # reportados como eventos pelo librdkafka e se resolvem sozinhos: não derrubam o consumidor.
            if error.fatal():
                raise BusError(str(error))
            logger.warning("Aviso do Kafka (transitório): %s", error)
            return None
        return BusMessage(message.topic(), message.partition(), message.offset(), message.key(), message.value())

    def commit(self, message):
        from confluent_kafka import TopicPartition

        self._consumer.commit(offsets=[TopicPartition(message.topic, message.partition, message.offset + 1)], asynchronous=False)

    def rewind(self, message):
        from confluent_kafka import TopicPartition

        self._consumer.seek(TopicPartition(message.topic, message.partition, message.offset))

    def close(self):
        self._consumer.close()


# --------------------------------------------------------------------------------------
# Memória (testes e execução sem Kafka) — reproduz partições, offsets e reentrega
# --------------------------------------------------------------------------------------

class MemoryBus:
    def __init__(self, partitions: int = 6):
        self.partitions = partitions
        self._logs: dict[str, list[list[BusMessage]]] = {}
        self._committed: dict[tuple[str, str, int], int] = {}
        self._condition = threading.Condition()

    def _topic(self, topic):
        return self._logs.setdefault(topic, [[] for _ in range(self.partitions)])

    def produce(self, topic, key, value, timeout=10.0):
        with self._condition:
            partition = zlib.crc32(key.encode()) % self.partitions if key else 0
            log = self._topic(topic)[partition]
            log.append(BusMessage(topic, partition, len(log), key.encode() if key else None, value))
            self._condition.notify_all()

    def consumer(self, group, topics, member=0, members=1):
        return _MemoryConsumer(self, group, topics, member, members)

    def messages(self, topic):
        with self._condition:
            return [message for log in self._topic(topic) for message in log]

    def lag(self, group, topic):
        with self._condition:
            return sum(len(log) - self._committed.get((group, topic, index), 0) for index, log in enumerate(self._topic(topic)))


class _MemoryConsumer:
    def __init__(self, bus: MemoryBus, group, topics, member=0, members=1):
        self.bus, self.group, self.topics = bus, group, topics
        with bus._condition:
            # Atribuição estática de partições entre membros do grupo (equivalente ao rebalance do Kafka).
            self._positions = {
                (topic, index): bus._committed.get((group, topic, index), 0)
                for topic in topics
                for index in range(bus.partitions)
                if index % members == member
            }
        self._cursor = 0

    def _next(self):
        keys = list(self._positions)
        for step in range(len(keys)):
            topic, index = keys[(self._cursor + step) % len(keys)]
            log = self.bus._topic(topic)[index]
            position = self._positions[(topic, index)]
            if position < len(log):
                self._cursor = (self._cursor + step + 1) % len(keys)
                self._positions[(topic, index)] = position + 1
                return log[position]
        return None

    def poll(self, timeout):
        with self.bus._condition:
            message = self._next()
            if message is None:
                self.bus._condition.wait(timeout)
                message = self._next()
            return message

    def commit(self, message):
        with self.bus._condition:
            self.bus._committed[(self.group, message.topic, message.partition)] = message.offset + 1

    def rewind(self, message):
        with self.bus._condition:
            self._positions[(message.topic, message.partition)] = message.offset

    def close(self):
        pass


def bus_from_env() -> Bus:
    return KafkaBus()
