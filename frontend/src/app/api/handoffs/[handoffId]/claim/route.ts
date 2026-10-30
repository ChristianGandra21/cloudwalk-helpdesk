import { backendRequest, unavailable } from "@/lib/backend";
type Context = { params: Promise<{ handoffId: string }> };
export async function POST(request: Request, context: Context) { try { const { handoffId } = await context.params; return await backendRequest(`/api/handoffs/${handoffId}/claim`, request); } catch { return unavailable(); } }
