import { backendRequest, unavailable } from "@/lib/backend";
export async function GET(request: Request) { try { return await backendRequest("/api/handoffs", request); } catch { return unavailable(); } }
