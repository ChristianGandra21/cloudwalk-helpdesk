import { backendRequest, unavailable } from "@/lib/backend";
type Context = { params: Promise<{ conversationId: string }> };
export async function GET(request: Request, context: Context) { try { const { conversationId } = await context.params; return await backendRequest(`/api/conversations/${conversationId}`, request); } catch { return unavailable(); } }
