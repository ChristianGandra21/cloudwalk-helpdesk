# Vocabulário do domínio

- **Conversa**: atendimento contínuo ligado a uma pessoa e a um canal. Pode receber várias mensagens até ser resolvido.
- **Mensagem recebida**: conteúdo enviado pela pessoa atendida e incorporado à conversa.
- **Mensagem enviada**: resposta emitida pelo atendimento; neste protótipo, o emissor é um agente determinístico simulado.
- **Canal**: origem ou destino do contato. WhatsApp e e-mail são rótulos de simulação neste ambiente; não representam integrações ativas.
- **Evento de auditoria**: registro imutável da ocorrência relevante no atendimento, como recebimento ou resposta.
- **Atendimento simulado**: fluxo local com dados fictícios, sem consulta a contas ou envio por provedores externos.
- **Fila**: regra editável pela operação que combina marca, equipe, categoria, faixa de prioridade e precedência de roteamento.
- **Escala humana (handoff)**: transferência da conversa do agente para uma pessoa da equipe, com resumo e histórico anexados.
- **Prioridade**: nível heurístico entre 1 e 5, atribuído pela triagem determinística nesta versão.
