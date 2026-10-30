"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useAuth } from "../auth-provider";
import { apiFetch } from "@/lib/api-client";

type Queue = {
  id: string; name: string; brand: string; team: string; category: string;
  min_priority: number; max_priority: number; routing_order: number; active: boolean; conversation_count: number;
};
type Draft = Omit<Queue, "id" | "conversation_count">;
const emptyDraft: Draft = { name: "", brand: "", team: "", category: "", min_priority: 1, max_priority: 5, routing_order: 50, active: true };
const categoryLabel: Record<string, string> = { payments: "Pagamentos", account: "Conta e acesso", transfers: "Transferências", device: "Dispositivo", other: "Outros" };

export default function QueuesPage() {
  const { user } = useAuth();
  const [queues, setQueues] = useState<Queue[]>([]);
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const refresh = useCallback(async () => {
    const response = await fetch("/api/queues", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error ?? "Não foi possível carregar as filas.");
    setQueues(data.items);
  }, []);
  useEffect(() => { void refresh().catch((cause) => setError(cause.message)); }, [refresh]);

  function edit(queue: Queue) {
    setEditing(queue.id);
    setDraft({ name: queue.name, brand: queue.brand, team: queue.team, category: queue.category, min_priority: queue.min_priority, max_priority: queue.max_priority, routing_order: queue.routing_order, active: queue.active });
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setSaving(true); setError("");
    try {
      const response = await apiFetch(editing ? `/api/queues/${editing}` : "/api/queues", {
        method: editing ? "PATCH" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Não foi possível salvar a fila.");
      setDraft(emptyDraft); setEditing(null); await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Falha ao salvar a fila."); }
    finally { setSaving(false); }
  }

  async function toggle(queue: Queue) {
    try {
      const response = await apiFetch(`/api/queues/${queue.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ active: !queue.active }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Não foi possível atualizar a fila.");
      await refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Falha ao atualizar a fila."); }
  }

  return <main className="ops-page">
    <header className="ops-topbar"><a className="brand" href="/"><span className="brand-mark">cw</span><span>cloudwalk<span className="brand-light"> / help desk</span></span></a><nav className="ops-links"><a href="/">Caixa de entrada</a><a className="current" href="/queues">Filas</a><a href="/analyst">Escalas humanas</a></nav><span className="demo-chip">{user.role === "admin" ? "CONFIGURAÇÃO DE DEMONSTRAÇÃO" : "FILAS ATRIBUÍDAS"}</span></header>
    <div className="ops-content"><div className="ops-title"><div><p className="overline">OPERAÇÃO · ROTEAMENTO</p><h1>Filas de atendimento</h1><p>As regras ativas são avaliadas por ordem; a primeira combinação de marca, categoria e prioridade recebe a conversa.</p></div><span className="count-badge">{queues.filter((queue) => queue.active).length} ATIVAS</span></div>
      {error && <div className="ops-error" role="status">{error}<button onClick={() => setError("")}>Fechar</button></div>}
      <div className="queue-layout"><section className="queue-list-card"><div className="queue-list-heading"><div><b>Regras configuradas</b><small>Menor número de ordem tem precedência</small></div><span className="mono-label">{queues.length.toString().padStart(2, "0")} REGRAS</span></div>
        {queues.map((queue) => <article className={`queue-card ${!queue.active ? "inactive" : ""}`} key={queue.id}><div className="queue-card-top"><span className="queue-icon">⇄</span><div className="queue-card-name"><h2>{queue.name}</h2><span>{queue.team}</span></div><span className={`queue-state ${queue.active ? "" : "off"}`}>{queue.active ? "ATIVA" : "PAUSADA"}</span></div><div className="queue-rule-grid"><div><small>MARCA</small><b>{queue.brand || "Qualquer marca"}</b></div><div><small>CATEGORIA</small><b>{(categoryLabel[queue.category] ?? queue.category) || "Qualquer categoria"}</b></div><div><small>PRIORIDADE</small><b>{queue.min_priority}–{queue.max_priority} / 5</b></div><div><small>ORDEM</small><b>{queue.routing_order}</b></div></div><div className="queue-card-footer"><span>{queue.conversation_count} conversas abertas</span>{user.role === "admin" && <div><button className="quiet-button" onClick={() => void toggle(queue)}>{queue.active ? "Pausar" : "Ativar"}</button><button className="quiet-button edit-button" onClick={() => edit(queue)}>Editar regra</button></div>}</div></article>)}
        {queues.length === 0 && <div className="ops-empty">Nenhuma regra ainda. Crie uma fila ou conecte a API.</div>}
      </section>
      {user.role === "admin" && <section className="queue-form-card"><p className="overline">{editing ? "EDITAR REGRA" : "NOVA REGRA"}</p><h2>{editing ? "Ajustar roteamento" : "Criar uma fila"}</h2><p className="form-explainer">Use campos vazios como coringas. Uma fila de prioridade alta pode receber casos urgentes de qualquer categoria.</p><form onSubmit={submit} className="ops-form">
        <label>Nome da fila<input required maxLength={120} value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} placeholder="Ex.: CloudWalk · Pagamentos" /></label>
        <label>Equipe responsável<input required maxLength={120} value={draft.team} onChange={(event) => setDraft({ ...draft, team: event.target.value })} placeholder="Ex.: Operações financeiras" /></label>
        <div className="form-two"><label>Marca<input maxLength={100} value={draft.brand} onChange={(event) => setDraft({ ...draft, brand: event.target.value })} placeholder="Vazio = qualquer marca" /></label><label>Categoria<select value={draft.category} onChange={(event) => setDraft({ ...draft, category: event.target.value })}><option value="">Qualquer categoria</option><option value="payments">Pagamentos</option><option value="account">Conta e acesso</option><option value="transfers">Transferências</option><option value="device">Dispositivo</option><option value="other">Outros</option></select></label></div>
        <div className="form-two"><label>Prioridade mínima<input type="number" min={1} max={5} value={draft.min_priority} onChange={(event) => setDraft({ ...draft, min_priority: Number(event.target.value) })} /></label><label>Prioridade máxima<input type="number" min={1} max={5} value={draft.max_priority} onChange={(event) => setDraft({ ...draft, max_priority: Number(event.target.value) })} /></label></div>
        <label>Ordem de roteamento<input type="number" min={0} max={10000} value={draft.routing_order} onChange={(event) => setDraft({ ...draft, routing_order: Number(event.target.value) })} /><small>Regras com menor ordem têm precedência.</small></label>
        <label className="checkbox-line"><input type="checkbox" checked={draft.active} onChange={(event) => setDraft({ ...draft, active: event.target.checked })} /> Regra ativa</label>
        <div className="form-actions"><button type="submit" className="send-button" disabled={saving}>{saving ? "Salvando…" : editing ? "Salvar alterações" : "Criar fila"}</button>{editing && <button type="button" className="quiet-button" onClick={() => { setEditing(null); setDraft(emptyDraft); }}>Cancelar</button>}</div>
      </form><div className="routing-legend"><span>PRIORIDADE</span><div><b>5</b> urgente <b>4</b> alta <b>3</b> normal <b>2</b> baixa <b>1</b> mínima</div></div></section>}</div>
      <div className="ops-footnote">Classificação de mensagem e prioridade são heurísticas determinísticas. Use apenas dados sintéticos.</div>
    </div>
  </main>;
}
