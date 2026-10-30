import { backendRequest, unavailable } from "@/lib/backend";
type Context = { params: Promise<{ queueId: string }> };
export async function GET(request: Request, context: Context) { try { const { queueId } = await context.params; return await backendRequest(`/api/queues/${queueId}`, request); } catch { return unavailable(); } }
export async function PATCH(request: Request, context: Context) { try { const { queueId } = await context.params; return await backendRequest(`/api/queues/${queueId}`, request); } catch { return unavailable(); } }
