import { backendRequest, unavailable } from "@/lib/backend";
export async function GET(request: Request) { try { return await backendRequest("/api/auth/me", request); } catch { return unavailable(); } }
