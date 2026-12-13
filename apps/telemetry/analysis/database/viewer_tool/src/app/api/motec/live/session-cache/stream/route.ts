export const runtime = "nodejs";
export const dynamic = "force-dynamic";

import { NextRequest, NextResponse } from "next/server";
import { sessionCacheStream } from "@/lib/trackside/sessionCache";

// SSE for mirror tabs: the saved session now, then each save or clear.
export async function GET(req: NextRequest) {
  return new NextResponse(sessionCacheStream(req.signal), {
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no" },
  });
}
