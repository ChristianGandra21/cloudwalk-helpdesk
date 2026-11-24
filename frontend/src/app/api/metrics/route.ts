import { backendRequest, unavailable } from "@/lib/backend";
export async function GET(request: Request) { try { return await backendRequest("/api/metrics", request); } catch { return unavailable(); } }
