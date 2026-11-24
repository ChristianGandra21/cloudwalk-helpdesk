"""Executa broker + atendente de IA em um único processo com barramento em memória.

Útil para desenvolvimento e para o experimento quando não há Kafka/Redpanda disponível
(ex.: ambientes sem Docker). As fronteiras HTTP (webhook e API do help desk) são reais; só o
Kafka é substituído por uma implementação em memória com partições, offsets e reentrega.
Uso: python -m helpdesk_integration.local_stack
"""

import logging
import os
import time

from helpdesk_integration.agent.llm import writer_from_env
from helpdesk_integration.agent.worker import AgentWorker
from helpdesk_integration.broker import Broker
from helpdesk_integration.bus import MemoryBus
from helpdesk_integration.config import BrokerConfig, FaultConfig


def start_local_stack(config: BrokerConfig, *, agent_workers=2, action_workers=2, partitions=6, writer=None, seed=None):
    import random

    bus = MemoryBus(partitions=partitions)
    rng = random.Random(seed)
    broker = Broker(bus, config, rng=random.Random(rng.random())).start(action_workers=action_workers)
    agents = [
        AgentWorker(bus, writer=writer or writer_from_env(), faults=config.faults, rng=random.Random(rng.random()),
                    member=index, members=agent_workers).start()
        for index in range(agent_workers)
    ]
    return bus, broker, agents


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    config = BrokerConfig.from_env()
    config.faults = FaultConfig.from_env()
    bus, broker, agents = start_local_stack(
        config,
        agent_workers=int(os.getenv("AGENT_WORKERS", "2")),
        action_workers=int(os.getenv("BROKER_ACTION_WORKERS", "2")),
    )
    logging.getLogger("local_stack").info("Broker em :%s (barramento em memória), API: %s", config.port, config.helpdesk_url)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        broker.stop()
        for agent in agents:
            agent.stop()


if __name__ == "__main__":
    main()
