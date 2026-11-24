"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useAuth } from "../auth-provider";
import { apiFetch } from "@/lib/api-client";

type Message = { id: string; direction: string; author: string; content: string; created_at: string };
type HandoffItem = {
  handoff: { id: string; status: string; summary: string; reason: string; requested_by: string; claimed_by: string; requested_at: string };
  conversation: { id: string; customer_name: string; brand: string; channel: string; category: string; priority: number; queue: { name: string; team: string } | null; status: string; messages: Message[]; customer_history?: { conversation_id: string; category: string; status: string; had_handoff: boolean; created_at: string }[] };
};
const requester = (value: string) => value.startsWith("assistant:") ? "Agente de IA" : value.startsWith("operator:") ? `Operador ${value.slice(9)}` : value;
const clock = (value: string) => new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }).format(new Date(value));

export default function AnalystPage() {
  const { user } = useAuth();
  const [items, setItems] = useState<HandoffItem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [reply, setReply] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const current = items.find((item) => item.handoff.id === selected) ?? items[0] ?? null;

  const refresh = useCallback(async () => {
    const response = await fetch("/api/handoffs", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error ?? "Não foi possível carregar as escalas.");
    setItems(data.items);
    setSelected((value) => value ?? data.items[0]?.handoff.id ?? null);
  }, []);

  useEffect(() => {
    void refresh().catch((cause) => setError(cause.message));
    const interval = window.setInterval(() => void refresh().catch(() => undefined), 3000);
    return () => window.clearInterval(interval);
  }, [refresh]);

  async function act(url: string, body: object = {}) {
    setBusy(true); setError("");
    try {
      const response = await apiFetch(url, { method: "POST", headers: { "Content-Type": "application/json", ...(url.endsWith("/replies") ? { "Idempotency-Key": crypto.randomUUID() } : {}) }, body: JSON.stringify(body) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "A operação falhou.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "A operação falhou."); }
    finally { setBusy(false); }
  }

  async function claimNext() {
    setBusy(true); setError("");
    try {
      const response = await apiFetch("/api/handoffs/next", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Não foi possível pegar a próxima escala.");
      if (!data.handoff) setError(data.message ?? "Nenhuma escala pendente.");
      else setSelected(data.handoff.id);
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "A operação falhou."); }
    finally { setBusy(false); }
  }

  async function submitReply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!current || !reply.trim()) return;
    await act(`/api/conversations/${current.conversation.id}/replies`, { content: reply, analyst: "Analista de demonstração" });
    setReply("");
  }

  return <main className="ops-page">
    <header className="ops-topbar"><a className="brand" href="/"><span className="brand-mark">cw</span><span>cloudwalk<span className="brand-light"> / help desk</span></span></a><nav className="ops-links"><a href="/">Caixa de entrada</a><a href="/queues">Filas</a><a className="current" href="/analyst">Escalas humanas</a></nav><span className="demo-chip">{user.name} · {user.role === "admin" ? "ADMIN" : user.role === "agent" ? "AGENTE" : "ANALISTA"}</span></header>
    <div className="ops-content"><div className="ops-title"><div><p className="overline">ATENDIMENTO · HUMANO</p><h1>Escalas para análise</h1><p>Assuma a conversa para responder; o histórico e o contexto da IA ficam anexados ao handoff.</p></div><div className="ops-title-actions">{user.role !== "agent" && <button className="send-button" disabled={busy} onClick={() => void claimNext()}>Pegar próxima</button>}<span className="count-badge">{items.length.toString().padStart(2, "0")} ABERTAS</span></div></div>
      {error && <div className="ops-error" role="status">{error}<button onClick={() => setError("")}>Fechar</button></div>}
      <div className="analyst-layout"><aside className="handoff-list">{items.map((item) => <button key={item.handoff.id} className={`handoff-list-item ${current?.handoff.id === item.handoff.id ? "selected" : ""}`} onClick={() => setSelected(item.handoff.id)}><span className="customer-avatar">{item.conversation.customer_name.split(" ").map((part) => part[0]).slice(0, 2).join("")}</span><span><b>{item.conversation.customer_name}</b><small>{item.conversation.queue?.name ?? "Sem fila"} · prioridade {item.conversation.priority}/5</small><small>{item.handoff.status === "pending" ? "Aguardando analista" : `Assumida por ${item.handoff.claimed_by}`} · {requester(item.handoff.requested_by)}</small></span></button>)}{items.length === 0 && <div className="ops-empty">Nenhuma escala pendente. As conversas transferidas pela caixa de entrada aparecerão aqui.</div>}</aside>
        {current ? <section className="analyst-case"><div className="analyst-case-head"><div><p className="overline">{current.conversation.brand} · {current.conversation.category} · PRIORIDADE {current.conversation.priority}/5</p><h2>{current.conversation.customer_name}</h2><p>{current.conversation.queue?.team ?? "Equipe não atribuída"} <span>·</span> {current.handoff.status === "pending" ? "Escala pendente" : `Assumida por ${current.handoff.claimed_by}`}</p></div>{current.handoff.status === "pending" && user.role !== "agent" && <button className="send-button" disabled={busy} onClick={() => void act(`/api/handoffs/${current.handoff.id}/claim`)}>Assumir conversa</button>}{current.handoff.status === "accepted" && user.role !== "agent" && (user.role === "admin" || current.handoff.claimed_by === user.username) && <button className="quiet-button" disabled={busy} onClick={() => void act(`/api/conversations/${current.conversation.id}/resolve`)}>Concluir atendimento</button>}</div>
          <div className="summary-panel"><span className="overline">RESUMO DA ESCALA · SOLICITADA POR {requester(current.handoff.requested_by).toUpperCase()}</span><p style={{ whiteSpace: "pre-line" }}>{current.handoff.summary}</p>{(current.conversation.customer_history?.length ?? 0) > 0 && <p><b>Memória do cliente:</b> {current.conversation.customer_history!.map((item) => `${item.category} (${item.status}${item.had_handoff ? ", teve escala" : ""})`).join(" · ")}</p>}</div>
          <div className="context-panel"><div className="context-heading"><b>Histórico preservado</b><span>{current.conversation.messages.length} mensagens</span></div><div className="context-messages">{current.conversation.messages.map((message) => <article key={message.id} className={`context-message ${message.author}`}><span>{message.author === "customer" ? current.conversation.customer_name : message.author === "assistant" ? "Agente de IA (mock)" : message.author === "analyst" ? "Analista" : "Sistema"}<time>{clock(message.created_at)}</time></span><p>{message.content}</p></article>)}</div></div>
          {current.handoff.status === "accepted" && user.role !== "agent" && (user.role === "admin" || current.handoff.claimed_by === user.username) && <form className="analyst-reply" onSubmit={submitReply}><label htmlFor="analyst-reply">Resposta para o cliente</label><textarea id="analyst-reply" value={reply} onChange={(event) => setReply(event.target.value)} maxLength={4000} rows={3} placeholder="Escreva uma resposta simulada…" /><div><span>Resposta fictícia · sem envio para canal real</span><button className="send-button" disabled={busy || !reply.trim()}>Enviar resposta</button></div></form>}
        </section> : <section className="analyst-case analyst-empty"><span className="inbox-symbol">◷</span><h2>A fila humana está vazia</h2><p>As escalas feitas por agentes ou analistas vão aparecer nesta área com o resumo e o histórico da conversa.</p></section>}
      </div><div className="ops-footnote">Analista e canais são simulados. Esta tela não substitui autenticação, controle de acesso ou uma integração de mensageria real.</div>
    </div>
  </main>;
}
