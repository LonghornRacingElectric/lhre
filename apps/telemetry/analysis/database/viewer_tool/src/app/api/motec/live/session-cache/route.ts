export const runtime = "nodejs";
export const dynamic = "force-dynamic";

import { NextRequest, NextResponse } from "next/server";
import { clearSessionCache, readSessionCache, writeSessionCache } from "@/lib/trackside/sessionCache";
import { withPermission } from "@/lib/withPermission";

// Native replacement for the reference backend's /api/live/session-cache. Persists
// the most recent live session so a reload can resume in-progress laps. Each
// write also goes to mirror tabs through ./stream.
export async function GET() {
  const saved = await readSessionCache();
  if (!saved) return NextResponse.json({ detail: "No saved live session." }, { status: 404 });
  return NextResponse.json(saved);
}

export const POST = withPermission("driveday.edit", async function POST(req: NextRequest) {
  let payload: Record<string, unknown>;
  try {
    payload = await req.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON body." }, { status: 400 });
  }
  const savedAt = await writeSessionCache(payload);
  return NextResponse.json({ ok: true, savedAt });
});

export const DELETE = withPermission("driveday.edit", async function DELETE() {
  await clearSessionCache();
  return NextResponse.json({ ok: true });
});
