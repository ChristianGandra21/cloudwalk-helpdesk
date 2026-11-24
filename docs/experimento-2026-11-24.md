# Experimento técnico — escala, robustez e handoff (24/11/2026)

## 1. Pergunta

A plataforma consegue receber mensagens pelos canais, levá-las ao atendente de IA pelo caminho
**webhook → broker → Kafka → agente → broker → API** e aplicar a decisão (responder ou escalar) para todas
as mensagens, sem perdas nem duplicatas, no volume de referência da operação, inclusive com falhas e
reentregas? E a decisão de escalar chega ao analista com o contexto necessário?

## 2. Volume de referência

O TAPI fala em “milhares de atendimentos novos por dia, com picos sazonais”. Premissa usada:

| Item | Valor |
|---|---|
| Atendimentos novos por dia | 10.000 |
| Mensagens do cliente por atendimento | 3 |
| Mensagens por dia | 30.000 |
| Concentração | 80% em 12 h → ≈0,56 msg/s em média nesse período |
| Pico sazonal × rajada intra-hora | 10 × 3 |
| **Pico de referência** | **≈17 msg/s** |

Os níveis testados (5, 20, 50 e 100 msg/s) cobrem de ~0,3× a ~6× esse pico. Para 50.000 atendimentos/dia o
pico seria ≈85 msg/s, acima do que o ambiente de teste sustentou (seção 6).

## 3. Hipóteses

| Id | Hipótese | Critério de aceitação |
|---|---|---|
| H1 | Até 50 msg/s (~3× o pico) todas as mensagens têm desfecho com latência baixa | 0 sem desfecho; p95 < 1 s |
| H2 | Com 20% de falhas em cada fronteira, não há perdas nem duplicatas | 0 sem desfecho; 0 desfechos/respostas extras |
| H3 | Uma queda de 15 s do broker não perde mensagens e o backlog é drenado | 0 sem desfecho; 0 duplicatas; nenhum webhook `failed` |
| H4 | Todo handoff do agente chega completo, e a decisão de escalar generaliza para paráfrases | 100% com motivo, resumo e contexto; recall do holdout ≥ 0,8 |

## 4. Método

**Gerador.** `python manage.py run_experiment` (em `backend/core/management/commands/`). Envia cada mensagem
por `POST /api/channels/<canal>/inbound` (HTTP real, token de canal), com canal, marca e cliente sintéticos e
distintos. A chegada é em **malha aberta**: a mensagem *i* sai no instante *i/taxa*, com 32 threads de
envio, sem esperar a resposta das anteriores. Isso reproduz clientes reais, que não esperam o sistema; em
malha fechada um sistema lento “desacelera” o gerador e esconde a saturação.

**Medidas** (lidas do PostgreSQL e de `GET /health` do broker):

- *desfecho*: a auditoria `assistant.replied` ou `assistant.escalated` com o `source_message_id` da mensagem;
- *duplicatas*: desfechos além do primeiro e respostas (`Message.in_reply_to`) além da primeira;
- *latência ponta a ponta*: da gravação da mensagem até a gravação do desfecho (p50, p95, p99, máximo);
- *vazão concluída*: desfechos ÷ tempo do início do envio até o último desfecho;
- *webhooks*: eventos com retentativa, tentativas máximas, eventos `failed`;
- *handoff*: completude (motivo, resumo e contexto preenchidos) e matriz de confusão da decisão de escalar
  contra o rótulo.

**Conjunto de dados** (`backend/core/experiment_dataset.py`). 15 frases de *design* (usadas para escrever as
regras) e 10 paráfrases de *holdout*, escritas à parte e **não usadas para ajustar as regras**. 20% das
mensagens vêm do holdout. Cada frase tem desfecho esperado (`reply`/`escalate`) e categoria esperada.
600 mensagens por execução, 3 repetições por nível, sementes fixas: a repetição *k* usa o mesmo conjunto em
todos os níveis, o que deixa a comparação entre níveis pareada.

**Cenários**

| Cenário | Configuração |
|---|---|
| `baseline` | sem falhas; 5, 20, 50 e 100 msg/s |
| `falhas20` | `FAULT_WEBHOOK_503_RATE`, `FAULT_PUBLISH_DUPLICATE_RATE`, `FAULT_ACTION_DUPLICATE_RATE` e `FAULT_AGENT_CRASH_RATE` = 0,2; 5, 20 e 50 msg/s |
| `falhas20-v1` | igual ao anterior, com a versão do dispatcher anterior à correção descrita na seção 6.2 |
| `queda-broker-15s` | 20 msg/s; o webhook do broker responde 503 para tudo de t = 5 s a t = 20 s |

**Ambiente.** VM Linux com 2 vCPU e 8 GB, PostgreSQL 16, Django 6.1 + gunicorn (3 workers × 8 threads),
`deliver_webhooks` (1 processo), broker + agente via `helpdesk_integration.local_stack` (2 consumidores de
agente, 2 relays de ações, 6 partições) e o gerador, **tudo na mesma VM**. O Kafka foi substituído pelo
barramento em memória porque o ambiente não tinha acesso a registries de imagens Docker (ver limitações).
Agente em modo determinístico (sem Groq), para medir a plataforma e não a latência do provedor de LLM.

**Reprodução**

```bash
# com Docker (Redpanda real)
docker compose up -d --build
docker compose exec backend python manage.py run_experiment --base-url http://backend:8000 \
  --broker-url http://broker:8090 --rates 5,20,50,100 --messages 600 --repetitions 3 --label baseline
# falhas: FAULT_*_RATE=0.2 no .env → docker compose up -d --force-recreate broker agent → --label falhas20
# queda:  BROKER_ADMIN_ENABLED=1 no broker → --rates 20 --outage-start 5 --outage-seconds 15 --label queda-broker-15s
python experiments/analyze.py experiments/results/*.json --out docs/img
```

## 5. Resultados

Totais por cenário e taxa (3 execuções × 600 mensagens = 1.800 mensagens por linha; p95 = média das
execuções, com mínimo e máximo entre colchetes):

| Cenário | Taxa alvo (msg/s) | Mensagens | Sem desfecho | Duplicatas | Vazão concluída (msg/s) | p50 (ms) | p95 (ms) [mín–máx] | p99 (ms) | Máx. (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | 5 | 1800 | 0 | 0 | 5,0 | 46 | 70 [69–70] | 74 | 112 |
| baseline | 20 | 1800 | 0 | 0 | 19,6 | 51 | 72 [72–73] | 78 | 87 |
| baseline | 50 | 1800 | 0 | 0 | 47,6 | 71 | 177 [97–322] | 279 | 684 |
| baseline | 100 | 1800 | 0 | 0 | 52,4 | 5.017 | 5.593 [5.180–5.957] | 5.703 | 6.243 |
| falhas20 | 5 | 1800 | 0 | 0 | 4,9 | 54 | 960 [663–1.542] | 2.925 | 15.777 |
| falhas20 | 20 | 1800 | 0 | 0 | 19,1 | 60 | 674 [661–686] | 2.252 | 14.516 |
| falhas20 | 50 | 1800 | 0 | 0 | 36,8 | 180 | 962 [907–996] | 2.393 | 16.234 |
| falhas20-v1 | 5 | 1800 | 0 | 0 | 5,0 | 455 | 2.098 [1.911–2.221] | 4.170 | 18.395 |
| falhas20-v1 | 20 | 1800 | 0 | 0 | 17,8 | 611 | 2.042 [1.710–2.230] | 3.148 | 10.320 |
| falhas20-v1 | 50 | 1800 | 0 | 0 | 30,0 | 1.279 | 2.693 [2.260–3.229] | 3.731 | 18.100 |
| queda-broker-15s | 20 | 1800 | 0 | 0 | 16,4 | 488 | 16.771 [16.685–16.826] | 17.714 | 32.768 |

![Latência e vazão por taxa de chegada](img/latencia_vazao.png)

Falhas efetivamente injetadas no cenário `falhas20` (soma das 9 execuções): 3.301 webhooks recusados com 503,
2.560 eventos publicados em dobro no Kafka, 1.620 ações entregues em dobro à API, além das quedas simuladas
do agente antes do commit. Na queda de 15 s, 3.722 tentativas de webhook foram recusadas, cerca de metade dos
eventos de cada execução precisou de retentativa (até 6 tentativas por evento) e nenhum ficou `failed`.

**Handoff.** Os 7.656 handoffs abertos pelo agente em todos os cenários tinham motivo, resumo e contexto
(100%). Decisão de escalar no `baseline` (todas as taxas):

| Conjunto | n | Escaladas corretas | Escalas indevidas | Escalas perdidas | Precisão | Recall | Acurácia |
|---|---:|---:|---:|---:|---:|---:|---:|
| Design | 5.732 | 2.628 | 0 | 0 | 1,00 | 1,00 | 1,00 |
| Holdout | 1.468 | 156 | 0 | 712 | 1,00 | 0,18 | 0,51 |

Paráfrases do holdout que não escalaram (deveriam): “Alguém usou meu cartão sem eu saber”, “Me passa pra
alguém da equipe, por favor”, “Meu acesso foi invadido”, “Quero cancelar uma cobrança que saiu duplicada” e
“Já é a terceira vez que reclamo disso e ninguém resolve”.

## 6. Análise

### 6.1 Hipóteses

- **H1 — aceita.** Até 50 msg/s nenhuma mensagem ficou sem desfecho e o p95 ficou entre 70 e 177 ms (pior
  execução: 322 ms). No pico de referência (~17 msg/s) o p95 é ~72 ms. A **saturação** aparece entre 50 e
  100 msg/s: a 100 msg/s a vazão concluída para em ~52 msg/s, a fila cresce durante o envio e a latência vai
  a ~5 s. Mesmo assim, todas as mensagens tiveram desfecho depois que a carga parou. Nesse ambiente a
  capacidade sustentada é de ~3× o pico de referência.
- **H2 — aceita para perdas e duplicatas.** Com 20% de falhas em cada fronteira, as 5.400 mensagens tiveram
  exatamente um desfecho e uma resposta. A deduplicação funcionou nas três camadas: chave do canal,
  `action_id` determinístico (UUIDv5 do evento) e `ProcessedEvent` no help desk. O custo aparece na cauda:
  o p95 sobe para 0,7–1,0 s e o máximo para ~16 s, por causa do backoff exponencial de quem cai várias vezes
  seguidas no 503 (0,2ⁿ). A 50 msg/s a vazão concluída caiu para ~37 msg/s: o trabalho extra das duplicatas
  e retentativas reduz a capacidade em ~25%.
- **H3 — aceita.** Com o broker fora do ar por 15 s, nenhuma mensagem foi perdida ou duplicada e nenhum
  webhook esgotou as tentativas. A ingestão pelos canais **não parou** (a outbox desacopla a entrada da
  entrega). O backlog foi drenado ~15–19 s depois que o broker voltou. O máximo de ~33 s vem do backoff
  acumulado (o intervalo já estava em ~8–16 s quando o broker voltou).
- **H4 — parcialmente aceita.** A completude do handoff foi de 100%, e não houve nenhuma escala indevida
  (precisão 1,0). A generalização, porém, **foi refutada**: no holdout o recall foi 0,18, ou seja, 82% dos
  casos que deveriam ir a um humano foram respondidos pelo agente. Para fraude e invasão esse é o erro mais
  caro. As regras por palavra-chave acertam o que foi escrito para elas e pouco além disso.

### 6.2 Iteração: o que o experimento mudou no código

Na primeira rodada com falhas (`falhas20-v1`) a **mediana** subiu de ~50 ms para 455–1.279 ms, embora só 20%
dos webhooks falhassem. A causa estava no dispatcher: depois de um lote com falha ele dormia 1 s, travando
também as mensagens novas, que não tinham falhado. Como os eventos com falha já ficam agendados em
`next_attempt_at`, a pausa era desnecessária. Depois da correção (pausa só quando não há nada a entregar), a
mediana voltou a ~54–60 ms e o p95 caiu ~2–3× (`falhas20`). O baseline e a queda foram medidos já com a
versão corrigida.

### 6.3 Limitações do experimento

- **Sem Redpanda real nas medições.** O barramento em memória reproduz partições, offsets, commit e
  reentrega, mas não tem disco, rede, replicação nem rebalanceamento. A latência real será maior, embora o
  Kafka costume somar poucos milissegundos por salto em rede local. Os testes de unidade cobrem o `KafkaBus`
  só indiretamente.
- **Recursos compartilhados.** Gerador, banco, API, dispatcher, broker e agente dividiram 2 vCPU. O gargalo
  observado é do conjunto, e o gerador consome CPU da própria plataforma. Não foi medido o uso por processo.
- **Uma mensagem por conversa.** O padrão realista (várias mensagens por conversa, com locks na mesma
  conversa) não foi exercitado sob carga. A continuidade e a memória são cobertas pelos testes
  automatizados.
- **Rótulos do mesmo autor.** As frases e os rótulos do holdout foram escritos pelo autor das regras, sem
  anotadores independentes. O holdout tem só 10 frases, o que deixa o recall muito sensível a cada frase.
- **Agente determinístico.** Com um LLM real a latência do agente seria de centenas de milissegundos a
  segundos por mensagem (0,5–1,5 s na avaliação Groq anterior), o que muda a capacidade e exige mais
  consumidores.
- **Faixa de falhas fixa.** Só foram testados 20% de falhas e uma queda de 15 s. Não foram testadas a queda
  do banco, a do próprio agente por longos períodos nem partições de rede.

## 7. Próximos passos

1. Rodar os mesmos cenários com `docker compose` (Redpanda real), variando `AGENT_WORKERS` e o número de
   partições, e com o gerador em outra máquina.
2. Limitar o backoff máximo do dispatcher (ou usar um circuit breaker com sondagem) para encurtar a cauda
   depois de quedas longas.
3. Melhorar a decisão de escalar: sinônimos e intenções de segurança (“usou meu cartão”, “invadido”), um
   contador de recorrência por reclamação, ou um classificador com LLM usando as regras atuais como trilho
   de segurança. Remedir com um holdout maior e anotado por outra pessoa.
