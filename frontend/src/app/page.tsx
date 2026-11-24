"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useAuth } from "./auth-provider";
import { apiFetch } from "@/lib/api-client";

type Message = { id: string; direction: "incoming" | "outgoing" | "system"; author: "customer" | "assistant" | "analyst" | "system"; content: string; created_at: string };
type Conversation = {
  id: string;
  customer_name: string;
  brand: string;
  channel: string;
  status: string;
  category: string;
  priority: number;
  assigned_to: "assistant" | "human";
  queue: { id: string; name: string; team: string } | null;
  handoff: { id: string; status: string; summary: string; claimed_by: string } | null;
  updated_at: string;
  last_message?: string;
  messages?: Message[];
  audit?: { action: string; created_at: string; details?: Record<string, unknown> }[];
};

type ConversationResponse = { conversation: Conversation };

const channelName: Record<string, string> = { whatsapp: "WhatsApp", email: "E-mail", web: "Chat no app" };
const assistantMode = (conversation: Conversation | null) => {
  const last = [...(conversation?.audit ?? [])].reverse().find((entry) => entry.action === "assistant.replied" || entry.action === "assistant.escalated");
  if (!last?.details) return "Aguardando primeira ação";
  const mode = String(last.details.mode ?? "deterministic");
  const rule = last.details.rule ? ` · regra ${String(last.details.rule)}` : "";
  return (mode === "groq" ? `LLM ${String(last.details.model ?? "")}` : mode === "deterministic_fallback" ? "Fallback determinístico" : "Modo determinístico") + rule;
};
const time = (value: string) => new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit" }).format(new Date(value));

export default function Home() {
  const { user, logout } = useAuth();
  const [items, setItems] = useState<Conversation[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [detail, setDetail] = useState<Conversation | null>(null);
  const [customer, setCustomer] = useState("Marina Costa");
  const [brand, setBrand] = useState("CloudWalk");
  const [channel, setChannel] = useState("whatsapp");
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [actionBusy, setActionBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch("/api/conversations", { cache: "no-store" });
      if (!response.ok) throw new Error("Não foi possível carregar as conversas.");
      const data = (await response.json()) as { items: Conversation[] };
      setItems(data.items);
      if (!creating) setSelected((current) => current ?? data.items[0]?.id ?? null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Falha de conexão com a API.");
    } finally {
      setLoading(false);
    }
  }, [creating]);

  useEffect(() => {
    void refresh();
    const interval = window.setInterval(refresh, 2500);
    return () => window.clearInterval(interval);
  }, [refresh]);

  useEffect(() => {
    if (!selected) { setDetail(null); return; }
    let active = true;
    const load = async () => {
      try {
        const response = await fetch(`/api/conversations/${selected}`, { cache: "no-store" });
        if (!response.ok) throw new Error("Conversa indisponível.");
        const data = (await response.json()) as ConversationResponse;
        if (active) setDetail(data.conversation);
      } catch (cause) {
        if (active) setError(cause instanceof Error ? cause.message : "Falha ao atualizar a conversa.");
      }
    };
    void load();
    const interval = window.setInterval(load, 1500);
    return () => { active = false; window.clearInterval(interval); };
  }, [selected]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!content.trim()) return;
    setSending(true);
    setError("");
    try {
      const humanReply = Boolean(selected && detail?.assigned_to === "human" && detail.status === "human_active");
      const path = selected
        ? humanReply ? `/api/conversations/${selected}/replies` : `/api/conversations/${selected}/messages`
        : "/api/conversations";
      const body = selected ? { content } : { content, customer_name: customer, brand, channel };
      const response = await apiFetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify(body),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Não foi possível enviar a mensagem.");
      if (data.conversation?.id) setSelected(data.conversation.id);
      setCreating(false);
      setContent("");
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Falha ao enviar a mensagem.");
    } finally {
      setSending(false);
    }
  }

  async function handoff() {
    if (!selected) return;
    const reason = window.prompt("Por que este atendimento precisa de uma pessoa da equipe?", "Precisa de análise humana");
    if (reason === null) return;
    setActionBusy(true);
    try {
      const response = await apiFetch(`/api/conversations/${selected}/handoff`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Não foi possível transferir o atendimento.");
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Falha ao transferir o atendimento.");
    } finally { setActionBusy(false); }
  }

  async function claimHandoff() {
    if (!detail?.handoff) return;
    setActionBusy(true);
    try {
      const response = await apiFetch(`/api/handoffs/${detail.handoff.id}/claim`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ analyst: "Analista de demonstração" }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Não foi possível assumir a escala.");
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Falha ao assumir a escala.");
    } finally { setActionBusy(false); }
  }

  async function resolveConversation() {
    if (!selected) return;
    setActionBusy(true);
    try {
      const response = await apiFetch(`/api/conversations/${selected}/resolve`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ analyst: "Analista de demonstração" }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Não foi possível concluir o atendimento.");
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Falha ao concluir o atendimento.");
    } finally { setActionBusy(false); }
  }

  return (
    <main className="desk-shell">
      <header className="topbar">
        <a className="brand" href="#inbox" aria-label="CloudWalk Help Desk">
          <span className="brand-mark">cw</span><span>cloudwalk<span className="brand-light"> / help desk</span></span>
        </a>
        <div className="environment"><span className="live-dot" /> SIMULAÇÃO LOCAL <span className="top-divider" /> API + Redpanda</div>
        <div className="operator"><span className="operator-avatar">{user.name.split(" ").map((part) => part[0]).slice(0, 2).join("")}</span><span>{user.name}<span className="operator-sub">{user.role === "admin" ? "Administrador" : user.role === "agent" ? "Agente" : "Analista"}</span></span><button className="filter-button" onClick={() => void logout()} aria-label="Sair">↪</button></div>
      </header>

      <div className={`workspace ${selected || creating || items.length === 0 ? "mobile-open" : ""}`} id="inbox">
        <aside className="rail" aria-label="Navegação"><a className="rail-active" href="/" title="Caixa de entrada">▤</a><a className="rail-icon" href="/queues" title="Configuração de filas">⇄</a><a className="rail-icon" href="/analyst" title="Escalas humanas">◷</a><div className="rail-bottom">?</div></aside>
        <section className="inbox-panel">
          <div className="inbox-heading"><div><p className="overline">ATENDIMENTO · DEMO</p><h1>Caixa de entrada</h1></div><div className="inbox-head-actions">{user.role === "admin" && <button className="new-chat-button" onClick={() => { setCreating(true); setSelected(null); setContent(""); }} aria-label="Criar conversa">+</button>}<span className="count-badge">{items.length.toString().padStart(2, "0")}</span></div></div>
          <div className="inbox-tools"><span>Conversas recentes</span><button className="filter-button" aria-label="Filtros">☷</button></div>
          <div className="conversation-list">
            {loading && <div className="empty-state">Conectando à operação…</div>}
            {!loading && items.length === 0 && <div className="empty-state">Nenhuma conversa ainda.<br />Envie uma mensagem de demonstração.</div>}
            {items.map((item) => <button className={`conversation-row ${selected === item.id ? "selected" : ""}`} key={item.id} onClick={() => { setCreating(false); setSelected(item.id); }}>
              <span className={`customer-avatar avatar-${item.channel}`}>{item.customer_name.split(" ").map((part) => part[0]).slice(0, 2).join("")}</span>
              <span className="row-copy"><span className="row-title">{item.customer_name}<time>{time(item.updated_at)}</time></span><span className="row-preview">{item.last_message}</span><span className="row-tags"><span className="channel-tag">{channelName[item.channel] ?? item.channel}</span><span className="queue-tag">{item.assigned_to === "human" ? "Analista" : "Agente de IA"} · P{item.priority}</span></span></span>
            </button>)}
          </div>
          <div className="inbox-footer"><span className="live-dot" /> Sincronizando a cada 2,5 s</div>
        </section>

        <section className="conversation-panel" aria-label="Conversa selecionada">
          {detail ? <>
            <div className="conversation-header"><button className="mobile-back" onClick={() => setSelected(null)} aria-label="Voltar às conversas">←</button><div className="profile-line"><span className={`customer-avatar large avatar-${detail.channel}`}>{detail.customer_name.split(" ").map((part) => part[0]).slice(0, 2).join("")}</span><div><h2>{detail.customer_name}</h2><p>{detail.brand} <span className="separator">·</span> {channelName[detail.channel] ?? detail.channel}</p></div></div><div className="header-actions"><span className={`status-pill ${detail.assigned_to === "human" ? "human-status" : ""}`}><i /> {detail.status === "escalated" ? "Escalada" : detail.status === "human_active" ? "Analista ativo" : detail.status === "resolved" ? "Resolvida" : "Agente ativo"}</span>{user.role !== "agent" && detail.assigned_to === "assistant" && detail.status !== "resolved" && <button className="handoff-button" onClick={handoff} disabled={actionBusy}>Transferir</button>}{user.role !== "agent" && detail.status === "human_active" && <button className="resolve-button" onClick={resolveConversation} disabled={actionBusy}>Concluir</button>}<button className="more-button" aria-label="Mais opções">•••</button></div></div>
            <div className="conversation-meta"><span>CONVERSA <b>#{detail.id.slice(0, 8).toUpperCase()}</b></span><span>CRIADA {new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(detail.updated_at)).toUpperCase()}</span></div>
            <div className="routing-strip"><span>FILA <b>{detail.queue?.name ?? "Sem fila"}</b></span><span>EQUIPE <b>{detail.queue?.team ?? "Não atribuída"}</b></span><span>CATEGORIA <b>{detail.category}</b></span><span>PRIORIDADE <b className={`priority-${detail.priority}`}>{detail.priority}/5</b></span></div>
            {detail.handoff && detail.handoff.status !== "completed" && <div className="handoff-summary"><div><b>Contexto para atendimento humano</b><span>{detail.handoff.status === "pending" ? "Aguardando analista assumir" : `Assumida por ${detail.handoff.claimed_by}`}</span></div><p>{detail.handoff.summary}</p>{user.role !== "agent" && detail.handoff.status === "pending" && <button onClick={claimHandoff} disabled={actionBusy}>Assumir escala</button>}</div>}
            <div className="timeline">
              <div className="day-divider"><span /> HOJE <span /></div>
              {detail.messages?.map((message) => <article className={`message-row ${message.direction} author-${message.author}`} key={message.id}>
                {message.author !== "customer" && <span className={`agent-avatar author-icon-${message.author}`}>{message.author === "assistant" ? "AI" : message.author === "analyst" ? "AN" : "·"}</span>}
                <div className="message-stack"><div className="message-author">{message.author === "customer" ? detail.customer_name : message.author === "assistant" ? "Agente de IA (mock)" : message.author === "analyst" ? "Analista de demonstração" : "Sistema"}<time>{time(message.created_at)}</time></div><div className="bubble">{message.content}</div></div>
                {message.author === "customer" && <span className="customer-avatar message-avatar">{detail.customer_name.split(" ").map((part) => part[0]).slice(0, 2).join("")}</span>}
              </article>)}
              {detail.assigned_to === "assistant" && <div className="automation-note"><span>✳</span> Respostas determinísticas · canal simulado</div>}
            </div>
            {user.role !== "agent" && detail.status === "human_active" && <form className="composer" onSubmit={submit}><div className="composer-tools"><span className="reply-label">↩ &nbsp;Responder como analista</span><span className="composer-hint">Enter para enviar</span></div><textarea aria-label="Resposta do analista" placeholder="Escreva uma resposta para o cliente…" value={content} onChange={(event) => setContent(event.target.value)} maxLength={4000} rows={2} /><div className="composer-bottom"><span>{content.length}/4000</span><button className="send-button" disabled={sending || !content.trim()}>{sending ? "Enviando…" : "Responder"}<span>↗</span></button></div></form>}
            {user.role === "admin" && detail.assigned_to === "assistant" && detail.status !== "resolved" && <form className="composer" onSubmit={submit}><div className="composer-tools"><span className="reply-label">↩ &nbsp;Simular nova mensagem do cliente</span><span className="composer-hint">Enter para enviar</span></div><textarea aria-label="Mensagem do cliente" placeholder="Escreva uma nova mensagem simulada…" value={content} onChange={(event) => setContent(event.target.value)} maxLength={4000} rows={2} /><div className="composer-bottom"><span>{content.length}/4000</span><button className="send-button" disabled={sending || !content.trim()}>{sending ? "Enviando…" : "Enviar mensagem"}<span>↗</span></button></div></form>}
          </> : <div className="no-selection"><span className="inbox-symbol">▤</span><h2>{creating ? "Nova conversa" : items.length ? "Selecione uma conversa" : "Sua fila está vazia"}</h2><p>{user.role === "admin" ? "Simule um contato chegando pelo canal de sua escolha. A plataforma classifica e roteia para uma fila antes do atendimento." : "Selecione uma conversa da sua fila para consultar o histórico e atender o cliente."}</p>{creating && user.role === "admin" && <form className="new-conversation" onSubmit={submit}><label>Nome de demonstração<input value={customer} onChange={(event) => setCustomer(event.target.value)} maxLength={120} /></label><label>Marca<select value={brand} onChange={(event) => setBrand(event.target.value)}><option>CloudWalk</option><option>InfinitePay</option><option>JIM</option></select></label><label>Canal simulado<select value={channel} onChange={(event) => setChannel(event.target.value)}><option value="whatsapp">WhatsApp</option><option value="email">E-mail</option><option value="web">Chat no app</option></select></label><label>Primeira mensagem<textarea value={content} onChange={(event) => setContent(event.target.value)} placeholder="Ex.: Preciso consultar meu saldo" maxLength={4000} rows={3} /></label><button className="send-button" disabled={sending || !content.trim()}>{sending ? "Enviando…" : "Criar conversa"}<span>↗</span></button>{items.length > 0 && <button type="button" className="cancel-create" onClick={() => { setCreating(false); setSelected(items[0].id); }}>Voltar para as conversas</button>}</form>}</div>}
          {error && <div className="toast" role="status">{error}<button onClick={() => setError("")} aria-label="Fechar">×</button></div>}
        </section>
        <aside className="details-panel"><p className="overline">VISÃO GERAL</p><div className="detail-card"><span className="detail-icon green">◉</span><div><small>FILA</small><strong>{detail?.queue?.name ?? "Sem fila"}</strong></div></div><div className="detail-card"><span className="detail-icon blue">◷</span><div><small>CANAL</small><strong>{detail ? channelName[detail.channel] : "—"}</strong></div></div><div className="detail-card"><span className="detail-icon amber">✳</span><div><small>ATENDIMENTO</small><strong>{detail?.assigned_to === "human" ? "Analista humano" : "Agente de IA (mock)"}</strong><em>{detail?.assigned_to === "human" ? "Handoff ativo" : assistantMode(detail)}</em></div></div><div className="audit-card"><div className="audit-heading"><span>Trilha de eventos</span><span className="audit-count">{detail?.audit?.length ?? 0}</span></div><p>Roteamento, mensagens e escalas ficam registradas no histórico da conversa.</p><div className="audit-list">{detail?.audit?.slice(-5).reverse().map((entry, index) => <div className="audit-entry" key={`${entry.action}-${entry.created_at}-${index}`}><span className="audit-dot" /><span>{entry.action.replaceAll(".", " · ")}<time>{time(entry.created_at)}</time></span></div>)}</div></div><div className="stack-note"><span className="live-dot" /> <b>Fluxo conectado</b><small>Django · Webhooks · Broker · Redpanda</small></div></aside>
      </div>
      <footer className="page-footer"><span>CLOUDWALK HELP DESK <span className="footer-separator">/</span> PROTÓTIPO FUNCIONAL</span><span>Dados fictícios · Ambiente local</span></footer>
    </main>
  );
}
