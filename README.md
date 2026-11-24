# CloudWalk Help Desk — plataforma própria, AI first, multi-marca e multi-equipes

Protótipo funcional de uma plataforma de help desk *self-hosted* em que um **atendente de IA** trabalha como
um usuário da plataforma. A integração segue o desenho atual da CloudWalk: o help desk dispara **webhooks**,
um **broker** publica as mensagens em um **tópico Kafka** (Redpanda), o agente responde pelo caminho inverso e
os casos complexos vão para **analistas humanos** com resumo, contexto e histórico.

> Projeto individual · Inteli × CloudWalk · TAPI “Help Desk Integrado a Agentes de IA”.
> Todos os dados são sintéticos. Nenhum sistema, API ou dado real da CloudWalk foi usado (LGPD).

**Sumário:** [1. Problema e recorte](#1-problema-e-recorte-da-solução) · [2. Arquitetura](#2-arquitetura) ·
[3. Instalação e execução](#3-instalação-e-execução) · [4. Modelos e configurações](#4-modelos-e-configurações) ·
[5. Metodologia experimental](#5-metodologia-experimental) · [6. Resultados](#6-resultados) ·
[7. Limitações](#7-limitações) · [8. Possibilidades de evolução](#8-possibilidades-de-evolução) ·
[Mapa de requisitos](#mapa-de-requisitos-do-tapi)

---

## 1. Problema e recorte da solução

**Problema.** A CloudWalk (InfinitePay no Brasil, JIM nos EUA) atende milhões de lojistas por chat no app,
WhatsApp e e-mail. O help desk atual é de terceiros, lento, com defeitos recorrentes e sem prioridade para as
features da CloudWalk, que não consegue adaptá-lo à operação multi-marca e multi-equipes nem ao agente de IA
que já atende os clientes de ponta a ponta.

**Pergunta norteadora.** Como construir um help desk próprio, AI first, que integre agentes de IA como
atendentes, distribua casos em filas configuráveis e escale para o volume da operação com priorização e
handoff humano adequados?

**Recorte implementado.**

| Dentro do escopo | Fora do escopo (conforme o TAPI) |
|---|---|
| Recebimento por 3 canais simulados (chat no app, WhatsApp, e-mail) via webhook de entrada | Integração real com WhatsApp/e-mail e apps móveis |
| Triagem, prioridade (1–5) e **filas editáveis pela operação** (marca, equipe, categoria, prioridade, ordem) | Classificação semântica por modelo treinado |
| Integração **webhook → broker → Kafka → agente → broker → API**, com idempotência ponta a ponta | Desenvolvimento do agente de IA real (aqui ele é um **mock**) |
| Agente mock com **ferramentas simuladas**, decisão explicável e LLM aberto opcional (Groq) | Sistemas internos e dados reais de clientes |
| Painel do analista: fila de escalas por prioridade, “pegar próxima”, resumo, contexto e memória | Métricas de SLA contratuais, WFM e escalas de turno |
| Auditoria de cada mensagem, decisão, webhook e escala | Deploy em produção (há apenas empacotamento Docker) |
| Experimento de carga, falhas e qualidade do handoff | |

**Desenho de operação escolhido:** o atendente de IA é o **primeiro nível**; o analista humano entra por
escalação (pedida pelo agente ou por um operador). A decisão de escalar é **determinística e explicável**
(regras auditáveis); o LLM, quando ligado, só redige o texto da resposta. Essa separação foi escolhida porque
escalar errado em fraude ou contestação tem custo alto, e uma regra explícita pode ser auditada e testada.

## 2. Arquitetura

```mermaid
flowchart LR
  subgraph Canais["Canais simulados"]
    APP["Chat no app"]
    WA["WhatsApp"]
    EM["E-mail"]
  end
  subgraph HD["Help desk (Django + PostgreSQL)"]
    IN["/api/channels/&lt;canal&gt;/inbound<br/>token + idempotência"]
    TRI["Triagem e prioridade<br/>Filas editáveis"]
    OUT[("Outbox transacional<br/>+ auditoria")]
    API["/api/agent/actions<br/>token do agente"]
    HO["Handoff<br/>resumo + contexto + memória"]
    UI["Painéis Next.js<br/>caixa de entrada · filas · escalas"]
  end
  DIS["webhook-dispatcher<br/>HMAC, retry, backoff"]
  subgraph BR["Broker"]
    WH["POST /webhooks/helpdesk"]
    REL["relay de ações<br/>retry · DLQ"]
  end
  K[("Redpanda / Kafka<br/>helpdesk.incoming · agent.actions<br/>helpdesk.outgoing · helpdesk.events · dead-letter")]
  AG["Atendente de IA (mock)<br/>política + ferramentas simuladas<br/>LLM opcional (Groq)"]
  AN["Analista humano"]

  APP & WA & EM --> IN --> TRI --> OUT
  OUT --> DIS -->|webhook assinado| WH -->|produce + ACK| K
  K -->|helpdesk.incoming| AG -->|agent.actions| K
  K --> REL -->|REST como usuário de serviço| API
  API -->|responder| OUT
  API -->|escalar| HO --> UI --> AN
  AN -->|resposta| OUT
```

**Fluxo de uma mensagem**

1. O canal (simulado) chama `POST /api/channels/{web|whatsapp|email}/inbound` com token. O id da mensagem do
   provedor vira chave de idempotência; o identificador do cliente é gravado só como hash (HMAC + sal).
2. Numa única transação PostgreSQL o help desk grava a mensagem, classifica (categoria e prioridade), escolhe a
   fila, registra auditoria e grava um `OutboxEvent` com o payload do webhook — incluindo as últimas 10
   mensagens e a **memória do cliente** (últimas conversas, categoria, status e se houve escala).
3. O `webhook-dispatcher` lê a outbox (`SELECT … FOR UPDATE SKIP LOCKED`), envia um `POST` assinado
   (`X-Helpdesk-Signature: t=…,v1=HMAC-SHA256`) ao broker e só marca como entregue após 2xx. Falhas recebem
   backoff exponencial com jitter (0,5 s → 60 s); após 12 tentativas o evento fica `failed` e é auditado.
   Eventos da mesma conversa não passam um à frente do outro.
4. O **broker** valida assinatura e janela de tempo, publica no tópico (chave = conversa, para manter a ordem
   por partição) e só responde 202 após o ACK do Kafka. Sem ACK, responde 503 e o help desk tenta de novo.
5. O **atendente de IA** consome `helpdesk.incoming`, aplica a política (seção 4), consulta ferramentas
   simuladas e publica uma ação em `agent.actions`. O `action_id` é um UUIDv5 do `event_id`: reprocessar o
   mesmo evento gera a mesma ação. O offset só é confirmado depois da publicação.
6. O broker consome `agent.actions` e chama `POST /api/agent/actions` com o token do usuário de serviço
   `agente-ia`. 2xx confirma o offset; 5xx/429/rede reprocessam com backoff; 4xx vai para a dead-letter.
7. O help desk aplica a ação **uma única vez** (`ProcessedEvent`): grava a resposta (e um evento
   `message.sent` para o adaptador de canal) ou abre o **handoff** com motivo, resumo do agente, até 30
   mensagens e a memória do cliente. Ações que chegam depois de um humano assumir são descartadas e auditadas.
8. O analista vê as escalas ordenadas por **prioridade e antiguidade**, usa “Pegar próxima” (distribuição por
   puxada, com `SKIP LOCKED` para dois analistas não pegarem o mesmo caso), responde e conclui.

**Componentes**

| Serviço (Compose) | Pasta | Papel |
|---|---|---|
| `backend` | `backend/` | Django 6 + gunicorn: API, triagem, filas, handoff, auditoria, admin |
| `webhook-dispatcher` | `backend/core/management/commands/deliver_webhooks.py` | Entrega a outbox ao broker (at-least-once) |
| `broker` | `integration/helpdesk_integration/broker.py` | Webhook → Kafka e Kafka → API, com retry e DLQ |
| `agent` | `integration/helpdesk_integration/agent/` | Atendente de IA simulado (política, ferramentas, LLM opcional) |
| `redpanda` + `broker-init` | — | Kafka compatível; 5 tópicos com 6 partições |
| `db` | — | PostgreSQL 18 (atendimentos, filas, mensagens, outbox, auditoria) |
| `frontend` | `frontend/` | Next.js: caixa de entrada, filas, escalas humanas |
| `redpanda-console` | — | Inspeção visual dos tópicos em http://localhost:8080 |

**Justificativa das escolhas.** Python/Django no lugar de Ruby/Rails porque o TAPI deixa a stack livre e o
admin, as migrações e o ORM do Django aceleram um protótipo individual; a coerência com a arquitetura de
referência está nas fronteiras (webhook, broker, Kafka, API), não na linguagem. A **outbox transacional**
substitui o Sidekiq/Celery: evita o problema de “gravei no banco mas não publiquei” sem acrescentar outra
fila. **Redpanda** fala o protocolo Kafka com um único binário, mais leve para rodar localmente. A
**idempotência fica nas pontas** (chave do canal, `event_id`, `action_id`), então o broker pode ser
at-least-once e simples.

## 3. Instalação e execução

Requisitos: Docker Engine com Compose v2 e Git. Portas livres: 3000, 5432, 8000, 8080, 8090, 19092.

```bash
cp .env.example .env            # opcional: troque segredos e configurações
docker compose up --build -d
docker compose exec backend python manage.py createsuperuser
```

Abra http://localhost:3000 e entre com o superusuário. O primeiro start cria os tópicos e aplica as
migrações, que já trazem filas de exemplo para CloudWalk, InfinitePay e JIM.

> Se você já tinha rodado uma versão anterior, recrie os volumes (`docker compose down -v`) para que os
> tópicos sejam criados com 6 partições.

**Simular um cliente chegando por um canal**

```bash
curl -X POST http://localhost:8000/api/channels/whatsapp/inbound \
  -H "Authorization: Bearer local-channel-token-change-me" -H "Content-Type: application/json" \
  -d '{"from": "+5511900000000", "name": "Loja Exemplo", "brand": "InfinitePay", "text": "Quando cai meu repasse?", "message_id": "wamid.1"}'
# e-mail: {"from": "...", "subject": "...", "body": "..."} · chat no app: {"customer_id": "...", "text": "..."}
```

A interface também cria conversas fictícias (perfil administrador). Para ver uma escala, envie
“Quero falar com um atendente” e abra **Escalas humanas**.

**Usuários e permissões.** Crie usuários em http://localhost:8000/admin e edite **Core → Perfis de usuário**:
*Administrador* (tudo, inclusive filas), *Analista* (marcas e filas atribuídas; assume, responde e conclui
escalas) e *Agente de serviço* (somente leitura). Preencha `brands` como lista JSON, ex.: `["InfinitePay"]`.

**Testes**

```bash
# Dentro do container (o teste ponta a ponta é pulado; veja a nota)
docker compose exec backend python manage.py test core
# Suíte completa sem Docker: PostgreSQL local + Python 3.12
cd backend && pip install -r requirements.txt -r ../integration/requirements-dev.txt
PYTHONPATH=../integration python manage.py test core
cd ../integration && python -m pytest -q tests
```

A imagem do backend não inclui a pasta `integration/`, então dentro do container o teste ponta a ponta é
pulado; ele roda no CI (`.github/workflows/validate.yml`) e localmente com `PYTHONPATH`. São **35 testes do
help desk** e **27 do broker/agente**.

**Rodar sem Docker / sem Kafka.** `python -m helpdesk_integration.local_stack` sobe broker e agente num
único processo com um barramento em memória (partições, offsets, reentrega). As fronteiras HTTP continuam
reais. Foi assim que o experimento da seção 6 foi executado.

**Comandos úteis**

| Ação | Comando |
|---|---|
| Logs | `docker compose logs -f backend webhook-dispatcher broker agent` |
| Indicadores operacionais (admin) | `GET http://localhost:8000/api/metrics` |
| Estado e estatísticas do broker | `curl http://localhost:8090/health` |
| Avaliar o redator LLM | `docker compose exec agent python -m helpdesk_integration.agent.evaluate` |
| Parar / apagar dados | `docker compose down` / `docker compose down -v` |

## 4. Modelos e configurações

**Modelo de dados (PostgreSQL).** `Customer` (hash do identificador, marca) → `Conversation` (canal, marca,
categoria, prioridade, status, fila, responsável IA/humano) → `Message` (autor, `in_reply_to`,
`idempotency_key`). `Queue` (regra editável), `Handoff` (motivo, solicitante, resumo, contexto, status),
`AuditEntry` (trilha imutável), `OutboxEvent` (webhook pendente, tentativas, backoff, falha) e
`ProcessedEvent` (idempotência das ações).

**Filas.** A primeira fila **ativa** cuja marca, categoria e faixa de prioridade combinam, na ordem de
roteamento, recebe a conversa (campos em branco são coringas). Editáveis em `/queues` sem deploy. Iniciais:
Urgências (P4–P5), Pagamentos e Conta por marca (CloudWalk, InfinitePay, JIM), Dispositivos, Pix e
transferências, Triagem geral.

**Triagem (`backend/core/routing.py`, `keyword_triage_v2`).** Palavras-chave sem acento → categoria
(`payments`, `account`, `transfers`, `device`, `other`) e prioridade: 5 para fraude/golpe/roubo/maquininha
parada, 4 para urgência/bloqueio/Procon, 3 nos demais. A prioridade nunca diminui dentro de uma conversa.

**Atendente de IA (mock) — `integration/helpdesk_integration/agent/` (`mock-agent/2.0`).**

| Ordem | Regra | Ação |
|---|---|---|
| R1 | Pedido de humano (“atendente”, “humano”…) | escalar |
| R2 | Segurança: fraude, golpe, roubo, “não reconheço”, invasão | escalar (mensagem de segurança) |
| R3 | Operação que o agente não executa: contestação, estorno, chargeback, limite | escalar |
| R4 | Reclamação formal (Procon, Reclame Aqui, advogado) | escalar |
| R5 | Prioridade 5 na triagem | escalar |
| R6 | 4 ou mais mensagens do cliente sem resolução | escalar |
| R7 | Memória: o cliente já precisou de analista para a mesma categoria | escalar |
| C1 | Agradecimento curto (“obrigado, resolvido”) | responder e encerrar |
| R8 | Intenção não identificada mesmo depois de pedir detalhes | escalar |
| A0 | Intenção não identificada | pedir detalhes |
| A1 | Intenção conhecida → ferramenta simulada | responder com o resultado |

Ferramentas simuladas: `consultar_repasse`, `consultar_transacao`, `consultar_taxas`, `status_dispositivo`,
`consultar_saldo`. Retornos sintéticos e determinísticos por cliente (mesmo cliente, mesma resposta).

**LLM opcional.** Com `ASSISTANT_PROVIDER=groq` e `GROQ_API_KEY`, o texto das respostas A1/A0 é reescrito
por `openai/gpt-oss-20b` (Groq, compatível com OpenAI), `temperature=0.3`, `max_completion_tokens=300`,
timeout 20 s, prompt em `agent/llm.py`. O modelo recebe só o rascunho, os resultados das ferramentas e o
histórico já sanitizado; não decide escalar nem executa ações. Sem chave, em erro ou timeout, usa o rascunho e
registra `fallback_reason`. Modelo, modo, tokens e latência ficam na auditoria de cada ação.
Avaliação manual anterior do prompt: [docs/avaliacao-groq-2026-10-30.md](docs/avaliacao-groq-2026-10-30.md).

**Variáveis de ambiente** (todas em [.env.example](.env.example)):

| Variável | Padrão | Uso |
|---|---|---|
| `WEBHOOK_SIGNING_SECRET` | `local-webhook-secret-change-me` | HMAC dos webhooks help desk → broker |
| `AGENT_API_TOKEN` | `local-agent-token-change-me` | Token do broker para `/api/agent/actions` |
| `CHANNEL_INBOUND_TOKEN` | `local-channel-token-change-me` | Token dos canais simulados |
| `CUSTOMER_REF_SALT` | `local-customer-salt-change-me` | Sal do hash do identificador do cliente |
| `INBOUND_MESSAGES_PER_CUSTOMER_PER_MINUTE` | 30 | Limite por cliente nos canais (HTTP 429) |
| `INCOMING_MESSAGES_PER_MINUTE` | 30 | Limite por usuário logado na interface |
| `WEBHOOK_MAX_ATTEMPTS` / `WEBHOOK_TIMEOUT_SECONDS` | 12 / 5 | Política de retentativa dos webhooks |
| `ASSISTANT_PROVIDER` | `deterministic` | `deterministic` ou `groq` |
| `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_TIMEOUT_SECONDS` | —, `openai/gpt-oss-20b`, 20 | Redator LLM |
| `AGENT_WORKERS`, `BROKER_ACTION_WORKERS` | 2, 2 | Consumidores paralelos por processo |
| `FAULT_*_RATE`, `BROKER_ADMIN_ENABLED` | 0, 0 | Injeção de falhas do experimento (desligada) |

**Privacidade.** Mensagens, nomes, respostas, contexto do handoff e payloads passam por redação
determinística (CPF/CNPJ válidos, cartões com Luhn, e-mail, telefone, credenciais e tokens) antes de serem
gravados ou enviados; a auditoria guarda só as categorias detectadas. Os identificadores dos canais são
pseudonimizados.

## 5. Metodologia experimental

O experimento avalia as três propriedades que a rubrica destaca: **escalabilidade frente ao volume de
referência**, **robustez da integração diante de falhas, reentregas e picos** e **qualidade do handoff**.
Relatório completo: [docs/experimento-2026-11-24.md](docs/experimento-2026-11-24.md).

**Volume de referência (premissa explícita).** “Milhares de atendimentos por dia, com picos”:
10.000 atendimentos/dia × 3 mensagens do cliente = 30.000 mensagens/dia. Com 80% concentrado em 12 horas,
a média é ≈0,56 msg/s; aplicando pico sazonal de 10× e rajada intra-hora de 3×, o **pico de referência é
≈17 msg/s**. Testamos de 5 a 100 msg/s (até ~6× o pico).

**Hipóteses**

- **H1 (escala):** até 50 msg/s (~3× o pico de referência), 100% das mensagens têm desfecho e o p95 da
  latência ponta a ponta fica abaixo de 1 s.
- **H2 (robustez):** com 20% de falhas em cada etapa (broker recusa o webhook, Kafka recebe o evento em
  dobro, o agente cai antes de confirmar o offset, a API recebe a ação em dobro), **nenhuma mensagem fica sem
  desfecho e nenhuma recebe resposta ou escala duplicada**.
- **H3 (disponibilidade):** com o broker fora do ar por 15 s durante o envio, nenhuma mensagem é perdida e o
  backlog é drenado depois que o broker volta.
- **H4 (handoff):** todo handoff aberto pelo agente tem motivo, resumo e contexto; a decisão de escalar
  generaliza para frases fora do conjunto usado para escrever as regras.

**Método.** O comando `python manage.py run_experiment` envia mensagens rotuladas pelos webhooks de canal
(HTTP real) em **malha aberta**: a taxa de chegada é fixa e não espera o sistema, como acontece com clientes
reais. A latência é medida no banco, da gravação da mensagem até a ação do agente aplicada (resposta ou
escala). Cada nível tem **600 mensagens × 3 repetições** com sementes fixas (o mesmo conjunto por repetição
em todos os níveis). O conjunto tem 15 frases de **design** e 10 paráfrases de **validação (holdout)**,
escritas à parte e **não** usadas para ajustar as regras (20% das mensagens), com o desfecho esperado
(responder/escalar). Falhas são injetadas por variáveis `FAULT_*`; a queda do broker usa
`--outage-start/--outage-seconds`. As estatísticas do broker vêm de `GET /health`.

```bash
docker compose exec backend python manage.py run_experiment --rates 5,20,50,100 --messages 600 --repetitions 3 --label baseline
# falhas: defina FAULT_*_RATE=0.2 no .env, recrie broker e agent, e rode com --label falhas20
python experiments/analyze.py experiments/results/*.json --out docs/img
```

**Por que esses métodos.** A malha aberta evita o erro comum de medir só a velocidade do gerador. A injeção
de falhas em cada fronteira testa a propriedade que importa numa integração at-least-once, ou seja, a
deduplicação, e não só o caminho feliz. O holdout separa “o sistema funciona” de “as regras acertam frases
que não vimos”.

## 6. Resultados

Ambiente: execução em 24/11/2026 numa VM de **2 vCPU / 8 GB**, com PostgreSQL 16, gunicorn (3 workers × 8
threads), dispatcher, broker + agente (`local_stack`, barramento em memória) e o próprio gerador de carga
**todos na mesma máquina**. Dados brutos em [experiments/results/](experiments/results/).

Cada linha = 3 execuções × 600 mensagens. Latência = da gravação da mensagem até a ação do agente aplicada.

| Cenário | Taxa alvo (msg/s) | Sem desfecho | Duplicatas | Vazão concluída (msg/s) | p50 (ms) | p95 (ms) | Máx. (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| baseline | 5 | 0 | 0 | 5,0 | 46 | 70 | 112 |
| baseline | 20 | 0 | 0 | 19,6 | 51 | 72 | 87 |
| baseline | 50 | 0 | 0 | 47,6 | 71 | 177 | 684 |
| baseline | 100 | 0 | 0 | 52,4 | 5.017 | 5.593 | 6.243 |
| falhas 20% | 5 | 0 | 0 | 4,9 | 54 | 960 | 15.777 |
| falhas 20% | 20 | 0 | 0 | 19,1 | 60 | 674 | 14.516 |
| falhas 20% | 50 | 0 | 0 | 36,8 | 180 | 962 | 16.234 |
| broker fora do ar 15 s | 20 | 0 | 0 | 16,4 | 488 | 16.771 | 32.768 |

| Decisão de escalar (baseline) | Precisão | Recall | Acurácia |
|---|---:|---:|---:|
| Frases de design (5.732 mensagens) | 1,00 | 1,00 | 1,00 |
| Paráfrases holdout (1.468 mensagens) | 1,00 | **0,18** | 0,51 |

![Latência e vazão por taxa de chegada](docs/img/latencia_vazao.png)

**Leitura dos resultados**

- **Escala (H1 aceita):** até 50 msg/s (~3× o pico de referência), 100% das mensagens tiveram desfecho com
  p95 ≤ 177 ms. A saturação aparece entre 50 e 100 msg/s: o conjunto, em 2 vCPU, conclui ~52 msg/s, e acima
  disso forma fila (p95 ~5,6 s), mas sem perder mensagens.
- **Robustez (H2 aceita):** com 20% de falhas em cada fronteira (3.301 webhooks recusados, 2.560 eventos
  duplicados no Kafka, 1.620 ações duplicadas na API, quedas do agente antes do commit), as 5.400 mensagens
  tiveram **exatamente um** desfecho. O custo aparece na cauda (máx. ~16 s por backoff) e em ~25% menos
  vazão a 50 msg/s.
- **Queda do broker (H3 aceita):** com 15 s de indisponibilidade a entrada pelos canais continuou, nenhum
  evento se perdeu e o backlog foi drenado em ~15–19 s depois que o broker voltou.
- **Handoff (H4 parcial):** 100% dos 7.656 handoffs do agente tinham motivo, resumo e contexto, e não houve
  escala indevida. Mas a decisão **não generaliza**: em paráfrases nunca vistas, 82% dos casos que deveriam
  ir a um humano (ex.: “Alguém usou meu cartão sem eu saber”, “Meu acesso foi invadido”) foram respondidos
  pelo agente. É a principal fraqueza encontrada.
- **O experimento mudou o código:** na primeira rodada com falhas a *mediana* subiu para 0,5–1,3 s porque o
  dispatcher pausava a fila inteira 1 s depois de qualquer falha. Removida a pausa, a mediana voltou a
  ~55 ms (dados das duas versões em `experiments/results/`).

## 7. Limitações

- **Kafka real não entrou nas medições.** No ambiente do experimento não havia acesso a registries de imagens,
  então o Redpanda foi substituído pelo barramento em memória (mesma semântica de partição, offset, commit e
  reentrega; sem disco, rede nem replicação). O código Kafka (`KafkaBus`) é o mesmo usado no Compose, mas os
  números de latência e vazão **não incluem** o custo do Redpanda. Repetir o experimento com
  `docker compose` é o próximo passo (comandos na seção 5).
- **Hardware pequeno e compartilhado.** Banco, API, dispatcher, broker, agente e gerador dividiram 2 vCPU. O
  limite de ~50 msg/s é desse conjunto, não de um componente isolado; não extrapole para produção.
- **Agente mock.** A política é por palavras-chave; o holdout mostra que ela erra paráfrases (recall de
  escalação baixo fora do conjunto de design). Um agente real com LLM teria outro perfil de erro, custo e
  latência (o experimento usou o modo determinístico para não misturar a latência da Groq).
- **Uma mensagem por conversa na carga.** As regras de memória (R6, R7) e a continuidade de conversa são
  cobertas por testes automatizados, não pelo experimento de carga.
- **Webhooks em série.** O dispatcher envia um lote em sequência para preservar a ordem por conversa. Várias
  réplicas funcionam (`SKIP LOCKED`), mas a ordem entre réplicas não é garantida.
- **Canais e respostas simulados.** O evento `message.sent` é publicado em `helpdesk.outgoing`, mas nenhum
  adaptador entrega a resposta a um canal real. Respostas para a JIM saem em português.
- **Segurança de protótipo.** Tokens estáticos por variável de ambiente, sem rotação, mTLS ou gestão de
  segredos; redação de dados sensíveis por padrões (não é DLP); sem política de retenção definida.

## 8. Possibilidades de evolução

1. **Repetir o experimento com Redpanda real** e várias réplicas de agente e broker, medindo o lag por
   partição e o efeito de `AGENT_WORKERS`/partições na vazão.
2. **Agente real via MCP/tools**: trocar o mock por um agente com LLM que chame as ferramentas pelo
   protocolo MCP, mantendo as regras de escalação como trilho de segurança e medindo concordância.
3. **Classificador de intenção e triagem** treinado com dados rotulados (substituindo palavras-chave) e
   avaliação contínua com holdout.
4. **SLA e distribuição**: metas por fila, alerta de escala parada, roteamento por habilidade e carga do
   analista, modo copiloto (sugestão de resposta ao analista).
5. **Multi-tenancy por marca** com isolamento de dados (schema ou *row-level security*), seguindo as
   estratégias de isolamento de SaaS.
6. **Adaptadores de canal reais** consumindo `helpdesk.outgoing` (WhatsApp Business API, SMTP) com
   deduplicação por `event_id`.
7. **Operação**: deploy com Kamal, métricas Prometheus/OpenTelemetry, rotação de segredos, retenção LGPD.

---

## Mapa de requisitos do TAPI

| Requisito (seção 6 do TAPI) | Onde está |
|---|---|
| Múltiplos canais (chat, WhatsApp, e-mail simulados) | `POST /api/channels/<canal>/inbound` · `core/views.py` |
| Filas múltiplas, configuráveis e editáveis pela operação | `/queues` (UI) · `Queue` · `core/routing.py` |
| Interface de conversa cliente ↔ atendente | `frontend/src/app/page.tsx` |
| Painel do analista com fila de escalas, contexto e histórico | `frontend/src/app/analyst/page.tsx` · `/api/handoffs`, `/api/handoffs/next` |
| Integração por webhooks e broker, estrutura semelhante à atual | `deliver_webhooks.py` · `integration/helpdesk_integration/broker.py` · Redpanda |
| Triagem, priorização e distribuição IA ↔ humanos | triagem + filas · política do agente · “pegar próxima” |
| Handoff com resumo e contexto, preservando o histórico | `request_handoff` em `core/services.py` |
| Rastreabilidade e auditoria de decisões e escalas | `AuditEntry` (regra, ferramentas, modelo, solicitante) · `/api/metrics` |
| Memória e contexto entre interações | `customer_memory` · contexto no webhook · regra R7 |
| Atendente simulado (mock) | `integration/helpdesk_integration/agent/` |
| Experimento técnico com hipótese, método e limitações | Seções 5–7 · `docs/experimento-2026-11-24.md` |
| Testes automatizados | `backend/core/tests/` · `integration/tests/` · CI |
| Docker / self-hosted | `compose.yaml` |

Histórico: o ensaio exploratório anterior (25 mensagens, worker interno) está em
[docs/experimento-carga-2026-10-30.md](docs/experimento-carga-2026-10-30.md) e foi substituído por este
experimento.
