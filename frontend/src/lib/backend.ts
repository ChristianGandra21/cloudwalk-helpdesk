import { NextResponse } from "next/server";

const backend = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

export async function backendRequest(path: string, request: Request, method = request.method) {
  const headers = new Headers();
  for (const name of ["cookie", "origin", "x-csrftoken", "content-type", "idempotency-key"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const response = await fetch(`${backend}${path}`, {
    method,
    headers,
    ...(method === "GET" || method === "HEAD" ? {} : { body: await request.text() }),
    cache: "no-store",
  });
  const result = new NextResponse(await response.text(), {
    status: response.status,
    headers: { "Content-Type": response.headers.get("content-type") ?? "application/json" },
  });
  for (const cookie of response.headers.getSetCookie()) result.headers.append("Set-Cookie", cookie);
  return result;
}

export function unavailable() {
  return NextResponse.json({ error: "API indisponível." }, { status: 503 });
}
