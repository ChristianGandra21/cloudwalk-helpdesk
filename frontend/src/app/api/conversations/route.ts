import { backendRequest, unavailable } from "@/lib/backend";
export async function GET(request: Request) { try { return await backendRequest("/api/conversations", request); } catch { return unavailable(); } }
export async function POST(request: Request) { try { return await backendRequest("/api/conversations", request); } catch { return unavailable(); } }
