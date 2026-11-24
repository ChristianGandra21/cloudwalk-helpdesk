# Vocabulário do domínio

- **Cliente (lojista)**: pessoa atendida, de uma marca (CloudWalk, InfinitePay, JIM). É identificada por um hash do identificador do canal (telefone, e-mail ou id do app); o valor bruto não é gravado.
- **Conversa**: atendimento contínuo ligado a um cliente e a um canal. Mensagens novas do mesmo cliente, no mesmo canal, entram na conversa aberta.
- **Canal**: origem do contato — chat no app (`web`), WhatsApp ou e-mail. Todos são simulados e chegam por um webhook de entrada autenticado por token.
- **Triagem**: classificação determinística por palavras-chave em categoria (`payments`, `account`, `transfers`, `device`, `other`) e prioridade de 1 a 5.
- **Fila**: regra editável pela operação que combina marca, equipe, categoria, faixa de prioridade e ordem de precedência. A primeira fila ativa compatível recebe a conversa.
- **Atendente de IA (agente mock)**: serviço separado que recebe as mensagens pelo broker, consulta ferramentas simuladas e decide responder, encerrar ou escalar. Atua na plataforma como usuário de serviço (`agente-ia`).
- **Webhook**: POST assinado (HMAC-SHA256) que o help desk envia ao broker para cada evento da outbox.
- **Broker**: serviço que recebe webhooks e publica no Kafka/Redpanda; no caminho inverso, consome as ações do agente e chama a API do help desk.
- **Ação do agente**: decisão (`reply` ou `escalate`) com `action_id` idempotente, regra disparada, intenção, ferramentas usadas e modo (determinístico ou LLM).
- **Escala humana (handoff)**: transferência da conversa para a fila humana com motivo, resumo, até 30 mensagens de contexto e a memória do cliente. Pode ser pedida pelo agente ou por um operador.
- **Memória do cliente**: resumo das últimas conversas do mesmo cliente (categoria, status, se houve escala), enviado ao agente e anexado ao handoff.
- **Evento de auditoria**: registro imutável de cada fato relevante (recebimento, roteamento, webhook, decisão do agente, escala, resposta humana).
- **Outbox**: tabela onde o fato e a intenção de publicá-lo são gravados na mesma transação; garante que nada se perca entre o banco e o broker.
