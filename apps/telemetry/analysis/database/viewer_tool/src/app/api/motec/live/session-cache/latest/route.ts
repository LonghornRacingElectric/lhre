export const runtime = "nodejs";
export const dynamic = "force-dynamic";

import { NextResponse } from "next/server";
import { readSessionCache } from "@/lib/trackside/sessionCache";

// GET the most recently cached live session (reference: /api/live/session-cache/latest).
export async function GET() {
  const saved = await readSessionCache();
  if (!saved) return NextResponse.json({ detail: "No saved live session." }, { status: 404 });
  return NextResponse.json(saved);
}
