# Experimento de carga sintética — 2026-10-30

> **Histórico.** Ensaio exploratório da versão anterior (worker interno publicando direto no Redpanda). Substituído por [experimento-2026-11-24.md](experimento-2026-11-24.md); os comandos citados aqui (`run_load_experiment`) não existem mais.

## Pergunta e hipótese

O pipeline local consegue persistir e processar 25 mensagens sintéticas com concorrência 4, sem perder respostas nem atingir o timeout de 120 segundos?

Hipótese: as 25 mensagens serão respondidas pelo worker determinístico antes do timeout. Este é um ensaio exploratório, não um critério de capacidade de produção.

## Método

- Comando: `python manage.py run_load_experiment --messages 25 --concurrency 4 --timeout 120`.
- O gerador cria conversas e mensagens artificiais via `enqueue_incoming_message`, com gravação de outbox no PostgreSQL.
- O relay publica no Redpanda e o worker consome `helpdesk.incoming`, gera resposta determinística e grava a resposta/auditoria no PostgreSQL.
- O comando mede vazão de enfileiramento, vazão total até a resposta persistida e latência entre a mensagem recebida e a resposta.
- O ensaio verifica na auditoria que o worker usou `deterministic`; se outro modo foi usado, rejeita a medição.
- Nenhuma chamada à Groq foi feita. As conversas e registros do aplicativo criados na execução concluída foram apagados; eventos artificiais podem permanecer no histórico do tópico Redpanda.

## Ambiente

- Execução local em Docker Compose, em 30/10/2026.
- Django 6.1.2, PostgreSQL 18.6 e Redpanda 26.2.6, conforme a configuração do projeto.
- Um processo de worker, concorrência 4 no gerador, 25 mensagens, sem limites explícitos de CPU/memória nos serviços.
- CPU e memória do host não foram registrados. O gerador chama o serviço de domínio diretamente; não mede HTTP, autenticação, frontend ou taxa de envio da API.

## Resultado observado

| Medida | Resultado |
| --- | ---: |
| Mensagens submetidas | 25 |
| Respostas persistidas | 25 |
| Timeouts | 0 |
| Tempo de enfileiramento | 0,133 s |
| Vazão de enfileiramento | 187,57 mensagens/s |
| Tempo total até a última resposta | 0,658 s |
| Vazão completa do pipeline | 38,02 mensagens/s |
| Latência mediana | 460,12 ms |
| Latência p95 | 468,10 ms |
| Maior latência | 471,21 ms |

Resultado: a hipótese deste ensaio passou para a configuração local medida. As medidas de vazão do enfileiramento e do fluxo completo têm escopos diferentes; a segunda inclui espera pelo relay, broker e worker.

## Limitações e próximo ensaio

É uma única execução pequena, com dados artificiais e um worker determinístico. O ambiente local não representa latência de rede, disponibilidade, limites de requisição/token da Groq, concorrência entre vários workers, autenticação/HTTP, carga de frontend, persistência sob falhas ou condições de produção. Não extrapole os valores para usuários por segundo ou capacidade produtiva.

Para comparar capacidade, repita 25, 100 e 500 mensagens, registre recursos do host e dos containers, e execute cada cenário mais de uma vez. Meça separadamente HTTP e o adaptador Groq em um ensaio controlado de mensagens sintéticas, respeitando os limites da conta. Registre alterações de configuração junto aos resultados.
