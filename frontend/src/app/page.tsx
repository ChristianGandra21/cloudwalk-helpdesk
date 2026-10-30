"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";

type Message = { id: string; direction: "incoming" | "outgoing"; content: string; created_at: string };
type Conversation = {
  id: string;
  customer_name: string;
  channel: string;
  status: string;
  updated_at: string;
  last_message?: string;
  messages?: Message[];
  audit?: { action: string; created_at: string }[];
};

type ConversationResponse = { conversation: Conversation };

const channelName: Record<string, string> = { whatsapp: "WhatsApp", email: "E-mail", web: "Web" };
const time = (value: string) => new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit" }).format(new Date(value));

export default function Home() {
  const [items, setItems] = useState<Conversation[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Conversation | null>(null);
  const [customer, setCustomer] = useState("Marina Costa");
  const [channel, setChannel] = useState("whatsapp");
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    try {
      const response = await fetch("/api/conversations", { cache: "no-store" });
      if (!response.ok) throw new Error("Não foi possível carregar as conversas.");
      const data = (await response.json()) as { items: Conversation[] };
      setItems(data.items);
      setSelected((current) => current ?? data.items[0]?.id ?? null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Falha de conexão com a API.");
    } finally {
      setLoading(false);
    }
  }, []);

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
      const path = selected ? `/api/conversations/${selected}/messages` : "/api/conversations";
      const body = selected ? { content } : { content, customer_name: customer, channel };
      const response = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify(body),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Não foi possível enviar a mensagem.");
      if (data.conversation?.id) setSelected(data.conversation.id);
      setContent("");
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Falha ao enviar a mensagem.");
    } finally {
      setSending(false);
    }
  }

  return (
    <main className="desk-shell">
      <header className="topbar">
        <a className="brand" href="#inbox" aria-label="CloudWalk Help Desk">
          <span className="brand-mark">cw</span><span>cloudwalk<span className="brand-light"> / help desk</span></span>
        </a>
        <div className="environment"><span className="live-dot" /> SIMULAÇÃO LOCAL <span className="top-divider" /> API + Redpanda</div>
        <div className="operator"><span className="operator-avatar">CG</span><span>Operação<span className="operator-sub">Analista</span></span></div>
      </header>

      <div className={`workspace ${selected || items.length === 0 ? "mobile-open" : ""}`} id="inbox">
        <aside className="rail" aria-label="Navegação"><div className="rail-active" title="Caixa de entrada">▤</div><div className="rail-icon" title="Filas">⇄</div><div className="rail-icon" title="Auditoria">◷</div><div className="rail-bottom">?</div></aside>
        <section className="inbox-panel">
          <div className="inbox-heading"><div><p className="overline">ATENDIMENTO · DEMO</p><h1>Caixa de entrada</h1></div><span className="count-badge">{items.length.toString().padStart(2, "0")}</span></div>
          <div className="inbox-tools"><span>Conversas recentes</span><button className="filter-button" aria-label="Filtros">☷</button></div>
          <div className="conversation-list">
            {loading && <div className="empty-state">Conectando à operação…</div>}
            {!loading && items.length === 0 && <div className="empty-state">Nenhuma conversa ainda.<br />Envie uma mensagem de demonstração.</div>}
            {items.map((item) => <button className={`conversation-row ${selected === item.id ? "selected" : ""}`} key={item.id} onClick={() => setSelected(item.id)}>
              <span className={`customer-avatar avatar-${item.channel}`}>{item.customer_name.split(" ").map((part) => part[0]).slice(0, 2).join("")}</span>
              <span className="row-copy"><span className="row-title">{item.customer_name}<time>{time(item.updated_at)}</time></span><span className="row-preview">{item.last_message}</span><span className="row-tags"><span className="channel-tag">{channelName[item.channel] ?? item.channel}</span><span className="queue-tag">Agente simulado</span></span></span>
            </button>)}
          </div>
          <div className="inbox-footer"><span className="live-dot" /> Sincronizando a cada 2,5 s</div>
        </section>

        <section className="conversation-panel" aria-label="Conversa selecionada">
          {detail ? <>
            <div className="conversation-header"><button className="mobile-back" onClick={() => setSelected(null)} aria-label="Voltar às conversas">←</button><div className="profile-line"><span className={`customer-avatar large avatar-${detail.channel}`}>{detail.customer_name.split(" ").map((part) => part[0]).slice(0, 2).join("")}</span><div><h2>{detail.customer_name}</h2><p>{channelName[detail.channel] ?? detail.channel} <span className="separator">·</span> Cliente de demonstração</p></div></div><div className="header-actions"><span className="status-pill"><i /> Aberta</span><button className="more-button" aria-label="Mais opções">•••</button></div></div>
            <div className="conversation-meta"><span>CONVERSA <b>#{detail.id.slice(0, 8).toUpperCase()}</b></span><span>CRIADA {new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(detail.updated_at)).toUpperCase()}</span></div>
            <div className="timeline">
              <div className="day-divider"><span /> HOJE <span /></div>
              {detail.messages?.map((message) => <article className={`message-row ${message.direction}`} key={message.id}>
                {message.direction === "outgoing" && <span className="agent-avatar">AI</span>}
                <div className="message-stack"><div className="message-author">{message.direction === "incoming" ? detail.customer_name : "Agente Clara · simulado"}<time>{time(message.created_at)}</time></div><div className="bubble">{message.content}</div></div>
                {message.direction === "incoming" && <span className="customer-avatar message-avatar">{detail.customer_name.split(" ").map((part) => part[0]).slice(0, 2).join("")}</span>}
              </article>)}
              <div className="automation-note"><span>✳</span> As respostas são determinísticas nesta primeira versão. Nenhuma IA generativa ou canal real está conectado.</div>
            </div>
            <form className="composer" onSubmit={submit}><div className="composer-tools"><span className="reply-label">↩ &nbsp;Responder como operação simulada</span><span className="composer-hint">Enter para enviar</span></div><textarea aria-label="Mensagem" placeholder="Escreva uma mensagem para simular um novo contato…" value={content} onChange={(event) => setContent(event.target.value)} maxLength={4000} rows={2} /><div className="composer-bottom"><span>{content.length}/4000</span><button className="send-button" disabled={sending || !content.trim()}>{sending ? "Enviando…" : "Enviar mensagem"}<span>↗</span></button></div></form>
          </> : <div className="no-selection"><span className="inbox-symbol">▤</span><h2>Comece uma conversa</h2><p>Simule um contato chegando pelo canal de sua escolha. O agente determinístico responderá após o processamento pelo Redpanda.</p><form className="new-conversation" onSubmit={submit}><label>Nome de demonstração<input value={customer} onChange={(event) => setCustomer(event.target.value)} maxLength={120} /></label><label>Canal simulado<select value={channel} onChange={(event) => setChannel(event.target.value)}><option value="whatsapp">WhatsApp</option><option value="email">E-mail</option><option value="web">Web</option></select></label><label>Primeira mensagem<textarea value={content} onChange={(event) => setContent(event.target.value)} placeholder="Ex.: Preciso consultar meu saldo" maxLength={4000} rows={3} /></label><button className="send-button" disabled={sending || !content.trim()}>{sending ? "Enviando…" : "Criar conversa"}<span>↗</span></button></form></div>}
          {error && <div className="toast" role="status">{error}<button onClick={() => setError("")} aria-label="Fechar">×</button></div>}
        </section>
        <aside className="details-panel"><p className="overline">VISÃO GERAL</p><div className="detail-card"><span className="detail-icon green">◉</span><div><small>STATUS</small><strong>Em atendimento</strong></div></div><div className="detail-card"><span className="detail-icon blue">◷</span><div><small>CANAL</small><strong>{detail ? channelName[detail.channel] : "—"}</strong></div></div><div className="detail-card"><span className="detail-icon amber">✳</span><div><small>ATENDENTE</small><strong>Agente Clara</strong><em>Modo determinístico</em></div></div><div className="audit-card"><div className="audit-heading"><span>Trilha de eventos</span><span className="audit-count">{detail?.audit?.length ?? 0}</span></div><p>Mensagens e respostas registradas no PostgreSQL com publicação assíncrona via outbox.</p><div className="audit-list">{detail?.audit?.slice(-4).reverse().map((entry, index) => <div className="audit-entry" key={`${entry.action}-${entry.created_at}-${index}`}><span className="audit-dot" /><span>{entry.action === "message.received" ? "Mensagem recebida" : "Resposta gerada"}<time>{time(entry.created_at)}</time></span></div>)}</div></div><div className="stack-note"><span className="live-dot" /> <b>Fluxo conectado</b><small>Django · PostgreSQL · Redpanda</small></div></aside>
      </div>
      <footer className="page-footer"><span>CLOUDWALK HELP DESK <span className="footer-separator">/</span> PROTÓTIPO FUNCIONAL</span><span>Dados fictícios · Ambiente local</span></footer>
    </main>
  );
}
