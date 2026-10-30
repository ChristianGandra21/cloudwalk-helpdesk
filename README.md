# CloudWalk Help Desk

Protótipo funcional de uma plataforma própria de help desk multi-marca, com Django, Next.js, PostgreSQL e Redpanda. O primeiro fluxo vertical simula a chegada e o processamento de mensagens, com resposta determinística e trilha de eventos.

## Iniciar localmente

Requisitos: Docker Engine com Compose, Git.

1. Copie `.env.example` para `.env` se quiser substituir valores locais.
2. Execute `docker compose up --build`.
3. Abra a aplicação em http://localhost:3000.
4. Para inspecionar eventos, abra o Redpanda Console em http://localhost:8080.

O primeiro start cria os tópicos `helpdesk.incoming`, `helpdesk.outgoing` e `helpdesk.dead-letter` e executa as migrações do Django. O frontend permite criar uma conversa fictícia e enviar mensagens simuladas por WhatsApp, e-mail ou web. A resposta aparece após o relay publicar a outbox e o worker processar o evento.

## Fluxo implementado

1. A API valida a mensagem, a chave `Idempotency-Key` e o canal.
2. Em uma transação PostgreSQL, salva conversa, mensagem recebida, auditoria e evento de outbox.
3. O serviço `outbox-relay` publica eventos pendentes no Redpanda e marca publicação após confirmação do broker.
4. O worker valida o evento, gera uma resposta determinística e registra resposta, auditoria e `ProcessedEvent` na mesma transação.
5. O offset Kafka só é confirmado após sucesso no banco. Eventos inválidos vão para `helpdesk.dead-letter`; falhas transitórias são tentadas novamente.
6. O Next.js consulta a lista e linha do tempo e envia dados pelo proxy de API.

O relay pode publicar um evento novamente se falhar depois do ACK do broker e antes de atualizar o banco; a chave de evento persistida em `ProcessedEvent` evita uma segunda resposta. A garantia de deduplicação vale para as respostas produzidas por este worker, não para futuras integrações externas de canal.

## Componentes

- `backend`: API e domínio Django.
- `outbox-relay`: publicador da outbox transacional.
- `worker`: processamento determinístico assíncrono.
- `frontend`: painel Next.js com lista e timeline de conversas.
- `db`: PostgreSQL local persistente.
- `redpanda`: broker Kafka compatível para desenvolvimento.
- `redpanda-console`: inspeção visual dos tópicos.

## Filas e escala humana

A tela `/queues` permite criar, editar, pausar e reativar filas. Cada regra aceita marca e categoria específicas ou coringas, equipe, faixa de prioridade e ordem. A triagem inicial classifica por palavras-chave e escolhe a primeira regra ativa compatível. Uma regra geral pré-configurada recebe casos que não correspondem a regras específicas.

Na conversa, a operação pode transferir o atendimento para análise humana. O sistema salva resumo, marca, canal, categoria, prioridade e até 30 mensagens de contexto no handoff, preservando o histórico original. A tela `/analyst` lista escalas pendentes e assumidas; um analista autenticado pode assumir, responder e concluir escalas do próprio escopo. Depois da transferência, o worker registra a mensagem recebida, mas não gera resposta automática.

## Login e permissões

O acesso às telas operacionais usa sessão Django com proteção CSRF. O backend exige autenticação nas APIs, aplica escopo de marca/fila e valida as ações independentemente do que a interface mostra.

Para entrar pela primeira vez, crie um superusuário com `docker compose exec backend python manage.py createsuperuser` e abra http://localhost:3000. Depois, use http://localhost:8000/admin para criar usuários de equipe e editar seus perfis:

- **Administrador**: acesso a todas as marcas e filas, criação de conversas fictícias e configuração das filas.
- **Analista**: acesso às conversas e escalas que correspondem às marcas e filas atribuídas; pode assumir, responder e concluir suas próprias escalas.
- **Agente de serviço**: leitura limitada às marcas e filas atribuídas; não pode executar ações de analista.

O perfil é criado automaticamente para novos usuários e pode ser configurado em **Core → Perfis de usuário**. Para analistas e agentes, preencha `brands` como uma lista JSON (por exemplo, `["CloudWalk"]`) e marque as filas permitidas. Novos usuários sem escopo atribuído não veem conversas nem filas.

## Limites deste fluxo

Este ambiente ainda usa dados fictícios e não se conecta a WhatsApp, e-mail ou provedor real. A tela de entrada simulada e a classificação por palavras-chave não substituem uma integração de canal ou classificação semântica; prioridade também é heurística. Configure `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=0`, `DJANGO_ALLOWED_HOSTS` e `CSRF_TRUSTED_ORIGINS` antes de qualquer implantação fora da máquina local. Política de retenção/LGPD e métricas de carga ainda precisam ser definidas.

As respostas do agente usam regras determinísticas em `backend/core/agents.py`, por trás do contrato `Responder`. `ASSISTANT_PROVIDER` seleciona o provedor; por enquanto, somente `deterministic` está disponível. Um adaptador LLM poderá implementar o mesmo contrato em etapa posterior.

## Comandos úteis

- Logs: `docker compose logs -f backend outbox-relay worker frontend`
- Django checks: `docker compose exec backend python manage.py check`
- Migrações: `docker compose exec backend python manage.py migrate`
- Criar superusuário local: `docker compose exec backend python manage.py createsuperuser`
- Parar: `docker compose down`
- Apagar dados locais do banco e broker: `docker compose down -v`

As senhas do Compose são somente para desenvolvimento local.
