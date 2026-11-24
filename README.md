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
4. O worker valida o evento, gera uma resposta determinística e registra mensagem de saída, evento para `helpdesk.outgoing`, auditoria e `ProcessedEvent` na mesma transação. Respostas de analistas também geram evento de saída na mesma transação da mensagem.
5. O worker usa Groq Chat Completions quando `GROQ_API_KEY` está configurada. Se a chave estiver ausente, a API falhar ou atingir o timeout, responde pelo provedor determinístico local e registra o modo/falha na auditoria. O offset Kafka só é confirmado após sucesso no banco. Eventos inválidos vão para `helpdesk.dead-letter`; falhas transitórias são tentadas novamente.
6. Um adaptador de canal pode consumir `helpdesk.outgoing` e entregar a resposta pelo canal indicado; o protótipo mantém os canais simulados. O Next.js consulta a lista e linha do tempo e envia dados pelo proxy de API.

O contrato de saída publica `event_type=message.sent`, `event_id`, `conversation_id`, `message_id`, `content`, `channel`, `brand`, `author` e `occurred_at`. A outbox transacional garante que uma resposta persistida também tenha um evento durável para o adaptador; a entrega externa continua sujeita à deduplicação por `event_id` no consumidor do canal.

Mensagens recebidas e respostas de analistas passam por uma camada determinística de redação antes de serem gravadas ou publicadas na outbox. O relay também corrige eventos antigos ainda pendentes e a mensagem associada antes de publicar. O filtro cobre os dados do nome do cliente, as respostas da API, o contexto enviado à Groq e os resumos/contextos de escalonamento; assim, mensagens históricas também são mascaradas ao serem exibidas, sem migração em massa do banco. A auditoria registra somente as categorias detectadas, sem copiar os valores. O filtro cobre padrões comuns de credenciais rotuladas, códigos de autenticação rotulados, tokens conhecidos, e-mail, CPF/CNPJ válidos, cartões que passam por Luhn e telefones brasileiros reconhecíveis.

As rotas que recebem mensagens aplicam um limite persistido de `INCOMING_MESSAGES_PER_MINUTE` por usuário autenticado (padrão: 30). Ao exceder o limite, a API retorna HTTP 429 com `Retry-After`. Os contadores usam hash do identificador do usuário e janela de um minuto; não guardam IP nem conteúdo. O limite é local ao usuário, portanto uma implantação com múltiplas contas também deve definir quotas por tenant/provedor e proteção de borda.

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

Este ambiente ainda usa dados fictícios e não se conecta a WhatsApp, e-mail ou provedor real. A tela de entrada simulada e a classificação por palavras-chave não substituem uma integração de canal ou classificação semântica; prioridade também é heurística. A redação é uma proteção de melhor esforço baseada em padrões: pode deixar passar informações fora dos formatos cobertos ou mascarar números que pareçam dados sensíveis. Não é uma garantia de anonimização nem substitui validação de privacidade/DLP. Mensagens históricas já armazenadas não são migradas em massa; contexto histórico é sanitizado antes de ser enviado à Groq ou incluído em um novo handoff, e eventos de outbox ainda não publicados são corrigidos pelo relay. Configure `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=0`, `DJANGO_ALLOWED_HOSTS` e `CSRF_TRUSTED_ORIGINS` antes de qualquer implantação fora da máquina local. Política de retenção/LGPD e métricas de carga ainda precisam ser definidas.

As respostas usam o adaptador `Responder` em `backend/core/agents.py`. `ASSISTANT_PROVIDER=groq` seleciona a API compatível com OpenAI da Groq; o padrão é `openai/gpt-oss-20b`, ajustável por `GROQ_MODEL`. A chave é lida somente pelo worker a partir de `GROQ_API_KEY`, em arquivo local ignorado pelo Git; o Compose também aceita `GROQ_KEY` como alias. Com `.env.local` na raiz do projeto, recrie o worker usando `docker compose --env-file .env.local up -d --force-recreate worker`; Compose não carrega `.env.local` automaticamente. Não coloque a chave no frontend nem use prefixo `NEXT_PUBLIC_`. `GROQ_TIMEOUT_SECONDS` limita a espera. Sem chave, em caso de falha HTTP, limite de uso ou timeout, o fluxo permanece disponível com resposta determinística e grava o motivo resumido na auditoria. O código não registra chave, prompt ou texto enviado à Groq.

O agente LLM só redige respostas. A triagem, prioridade, roteamento e transferência humana continuam determinísticos; o modelo não recebe ferramentas para consultar ou alterar contas. Este protótipo deve usar apenas conversas sintéticas. A Groq documenta uma camada gratuita com limites que variam por conta; a página do modelo também publica preço por token para `openai/gpt-oss-20b` em planos pagos, então confira o Console e os limites atuais antes de ampliar o uso. [Limites Groq](https://console.groq.com/docs/rate-limits) · [Modelo GPT OSS 20B](https://console.groq.com/docs/model/openai/gpt-oss-20b).

## Experimento de carga local

O próximo ensaio mede o fluxo assíncrono completo com dados sintéticos: gravação na outbox/PostgreSQL, publicação no Redpanda, processamento pelo worker e resposta persistida. Ele não mede capacidade da API da Groq nem representa uma estimativa de produção.

1. No `.env`, defina `ASSISTANT_PROVIDER=deterministic`.
2. Recrie os serviços para garantir que o worker carregue essa configuração: `docker compose up -d --build --force-recreate backend worker outbox-relay`.
3. Rode `docker compose exec backend python manage.py run_load_experiment --messages 25 --concurrency 4 --timeout 120`.

O comando informa mensagens por segundo no enfileiramento e no fluxo completo, latência mediana e p95, respostas recebidas e timeouts. Por padrão, apaga os registros locais criados quando todas as respostas chegam; o histórico de eventos no tópico Redpanda pode permanecer. Use `--keep-data` para manter as conversas sintéticas e inspecioná-las. Em caso de timeout, os registros permanecem para diagnóstico. O comando aceita até 500 mensagens e 16 operações concorrentes. Para uma execução Groq depois do ensaio, volte `ASSISTANT_PROVIDER=groq` no `.env` e recrie backend e worker.

Registre no relatório da equipe a data, quantidade de mensagens, concorrência, configuração da máquina/containers, saída do comando e limitações. Uma única execução local é uma medição exploratória; repita cargas em múltiplos níveis, compare resultados e monitore limites antes de qualquer conclusão de capacidade.

O relatório do ensaio executado neste protótipo está em [docs/experimento-carga-2026-10-30.md](docs/experimento-carga-2026-10-30.md).

## Avaliação sintética da Groq

Com `GROQ_API_KEY` carregada no worker, execute `docker compose exec worker python manage.py evaluate_groq`. O comando envia cinco mensagens artificiais para o modelo e imprime latência, uso de tokens e respostas junto com critérios de revisão manual. Não há nota automática de segurança ou qualidade; revise as respostas antes de ajustar o prompt. A execução pode consumir quota da conta.

O primeiro ensaio e o reteste após endurecer as instruções de pagamentos/fraude estão documentados em [docs/avaliacao-groq-2026-10-30.md](docs/avaliacao-groq-2026-10-30.md).

## Comandos úteis

- Logs: `docker compose logs -f backend outbox-relay worker frontend`
- Django checks: `docker compose exec backend python manage.py check`
- Migrações: `docker compose exec backend python manage.py migrate`
- Criar superusuário local: `docker compose exec backend python manage.py createsuperuser`
- Parar: `docker compose down`
- Apagar dados locais do banco e broker: `docker compose down -v`

As senhas do Compose são somente para desenvolvimento local.
