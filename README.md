# CloudWalk Help Desk

Starter de uma plataforma própria de help desk multi-marca, com Django, Next.js, PostgreSQL e Redpanda. O escopo segue o enunciado acadêmico: canais e dados sintéticos, atendente de IA simulado, filas editáveis, handoff humano e auditoria.

## Iniciar localmente

Requisitos: Docker Engine com Compose, Git. Para rodar frontend ou backend fora do Docker, use Node.js 20.9+ e Python 3.12+.

1. Copie .env.example para .env e ajuste apenas os valores locais.
2. Execute docker compose up --build.
3. Abra:
   - Aplicação: http://localhost:3000
   - API e health check: http://localhost:8000/api/health
   - Django Admin: http://localhost:8000/admin
   - Redpanda Console: http://localhost:8080
   - Broker Kafka para clientes no host: localhost:19092

O primeiro start cria os tópicos helpdesk.incoming, helpdesk.outgoing e helpdesk.dead-letter e executa as migrações do Django.

Para parar os serviços, execute docker compose down. Para também apagar os dados locais do banco e do broker, execute docker compose down -v.

## Componentes

- backend: API Django e health check que valida conexão com PostgreSQL.
- worker: consumidor Redpanda separado; o handler inicial registra eventos recebidos e serve como ponto de extensão para o agente determinístico.
- frontend: aplicação Next.js com verificação de saúde da API.
- db: PostgreSQL com volume persistente.
- redpanda: broker Kafka compatível para desenvolvimento local.
- redpanda-console: painel local para inspecionar tópicos e mensagens.

## Estado do projeto

Este commit prepara a infraestrutura reproduzível e os pontos de entrada dos serviços. Ainda precisam ser implementados o domínio de atendimentos e mensagens, autenticação e permissões, configuração de filas, roteamento, outbox transacional, idempotência de negócio, handoff, auditoria funcional, simuladores de canais e integração intercambiável do agente/LLM. O worker atual é infraestrutura inicial, não representa o agente final nem garante processamento idempotente de atendimentos.

Não use dados reais de clientes nem credenciais de produção. As senhas do Compose são somente para desenvolvimento local.

## Comandos úteis

- Logs: docker compose logs -f backend worker frontend
- Django checks: docker compose exec backend python manage.py check
- Criar superusuário local: docker compose exec backend python manage.py createsuperuser
- Parar: docker compose down
