import { backendRequest, unavailable } from "@/lib/backend";
export async function GET(request: Request) { try { return await backendRequest("/api/auth/csrf", request); } catch { return unavailable(); } }
