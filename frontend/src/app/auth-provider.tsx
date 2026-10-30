"use client";

import { createContext, FormEvent, useContext, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api-client";

type User = { username: string; name: string; role: "admin" | "analyst" | "agent"; brands: string[]; queue_ids: string[]; queue_names: string[] };
type AuthContextValue = { user: User; logout: () => Promise<void> };
const AuthContext = createContext<AuthContextValue | null>(null);

export function useAuth() {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth deve ser usado dentro de AuthProvider.");
  return value;
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    void (async () => {
      try {
        await fetch("/api/auth/csrf", { credentials: "same-origin" });
        const response = await fetch("/api/auth/me", { cache: "no-store", credentials: "same-origin" });
        if (response.ok) setUser((await response.json()).user as User);
      } catch { setError("Não foi possível conectar à API."); }
      finally { setLoading(false); }
    })();
  }, []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError("");
    try {
      const response = await apiFetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username, password }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? "Falha ao entrar.");
      setUser(data.user as User); setPassword("");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Falha ao entrar."); }
  }
  async function logout() {
    const response = await apiFetch("/api/auth/logout", { method: "POST" });
    if (response.ok) setUser(null);
  }
  if (loading) return <main className="auth-screen"><p>Conectando ao help desk…</p></main>;
  if (!user) return <main className="auth-screen"><form className="auth-card" onSubmit={submit}><span className="brand-mark">cw</span><p className="overline">CLOUDWALK · HELP DESK</p><h1>Entrar na operação</h1><p>Acesse com sua conta de atendimento.</p><label>Usuário<input autoComplete="username" value={username} onChange={(event) => setUsername(event.target.value)} required /></label><label>Senha<input type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} required /></label>{error && <p className="auth-error" role="alert">{error}</p>}<button className="send-button">Entrar <span>↗</span></button></form></main>;
  return <AuthContext.Provider value={{ user, logout }}>{children}</AuthContext.Provider>;
}
