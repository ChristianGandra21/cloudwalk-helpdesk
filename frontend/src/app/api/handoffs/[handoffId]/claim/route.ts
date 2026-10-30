import { NextResponse } from "next/server";

const backend = process.env.API_INTERNAL_URL ?? "http://localhost:8000";
type Context = { params: Promise<{ handoffId: string }> };

export async function POST(request: Request, context: Context) {
  try {
    const { handoffId } = await context.params;
    const response = await fetch(`${backend}/api/handoffs/${handoffId}/claim`, { method: "POST", headers: { "Content-Type": "application/json" }, body: await request.text() });
    return new NextResponse(await response.text(), { status: response.status, headers: { "Content-Type": "application/json" } });
  } catch {
    return NextResponse.json({ error: "API indisponível." }, { status: 503 });
  }
}
