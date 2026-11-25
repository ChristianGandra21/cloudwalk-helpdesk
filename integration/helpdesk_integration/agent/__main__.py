import logging
import os
import time

from helpdesk_integration.agent.llm import writer_from_env
from helpdesk_integration.agent.worker import AgentWorker
from helpdesk_integration.bus import bus_from_env
from helpdesk_integration.config import FaultConfig

logger = logging.getLogger("agent")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    bus = bus_from_env()
    faults = FaultConfig.from_env()
    workers = max(1, int(os.getenv("AGENT_WORKERS", "2")))
    agents = [AgentWorker(bus, writer=writer_from_env(), faults=faults, member=i, members=workers).start() for i in range(workers)]
    logger.info("Atendente de IA (mock) com %s consumidor(es) em helpdesk.incoming; falhas injetadas: %s", workers, faults.as_dict())
    try:
        while True:
            time.sleep(15)
            if not all(agent._thread.is_alive() for agent in agents):
                # Deixa o Docker reiniciar o serviço em vez de ficar "vivo" sem consumir.
                logger.error("Um consumidor do agente parou; encerrando para reinício.")
                raise SystemExit(1)
            logger.debug("estatísticas: %s", [agent.stats for agent in agents])
    except KeyboardInterrupt:
        for agent in agents:
            agent.stop()


if __name__ == "__main__":
    main()
