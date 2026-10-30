import { backendRequest, unavailable } from "@/lib/backend";
export async function POST(request: Request) { try { return await backendRequest("/api/auth/logout", request); } catch { return unavailable(); } }
