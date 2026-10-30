import { NextResponse } from "next/server";

const backend = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

export async function GET() {
  try {
    const response = await fetch(`${backend}/api/conversations`, { cache: "no-store" });
    return new NextResponse(await response.text(), { status: response.status, headers: { "Content-Type": "application/json" } });
  } catch {
    return NextResponse.json({ error: "API indisponível." }, { status: 503 });
  }
}

export async function POST(request: Request) {
  try {
    const response = await fetch(`${backend}/api/conversations`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": request.headers.get("Idempotency-Key") ?? "" },
      body: await request.text(),
      cache: "no-store",
    });
    return new NextResponse(await response.text(), { status: response.status, headers: { "Content-Type": "application/json" } });
  } catch {
    return NextResponse.json({ error: "API indisponível." }, { status: 503 });
  }
}
