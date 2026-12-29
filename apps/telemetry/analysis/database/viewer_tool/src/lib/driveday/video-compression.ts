import type { ClipSyncJob, SyncTelemetry } from "./video-sync";

export interface CompressionProgress { stage: "connecting" | "preparing" | "compressing" | "syncing" | "loading"; percent: number | null }
export interface CompressionOptions {
  /** The run's GPS track. With it, the helper also matches the clip's own GPS and gyro to the run, from the same upload. */
  telemetry?: SyncTelemetry;
  /** Called when the sync starts and whenever its state changes. A sync that cannot run is reported here, not thrown. */
  onSync?: (job: ClipSyncJob) => void;
}
const HELPER = "http://127.0.0.1:43129";

export const playbackCopyName = (name: string) => name.replace(/\.[^.]+$/, "") + "-playback.mp4";

let previousConversion: Promise<unknown> = Promise.resolve();
export function compressVideo(file: File, signal: AbortSignal, progress: (value: CompressionProgress) => void, options: CompressionOptions = {}): Promise<Blob> {
  const previous = previousConversion;
  const next = (async () => {
    await previous.catch(() => {});
    if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
    return compressVideoNow(file, signal, progress, options);
  })();
  previousConversion = next.catch(() => {});
  return next;
}

async function compressVideoNow(file: File, signal: AbortSignal, progress: (value: CompressionProgress) => void, options: CompressionOptions): Promise<Blob> {
  progress({ stage: "connecting", percent: null });
  let health: { token: string; maxBytes: number; sync?: boolean };
  try {
    const response = await fetch(HELPER + "/health", { signal: AbortSignal.timeout(3000) });
    if (!response.ok) throw new Error();
    health = await response.json();
    if (!health.token || !health.maxBytes) throw new Error();
  } catch {
    if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
    throw new Error("Start the local video helper to compress this recording. If the browser asks for local-network access, allow it for LAPDOG.");
  }
  if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
  if (!file.size || file.size > health.maxBytes) throw new Error("Automatic conversion supports nonempty videos up to 8 GB.");
  const headers = { Authorization: "Bearer " + health.token };
  // Finish learning the job ID even if selection changes, so cancellation can delete it.
  const create = await fetch(HELPER + "/jobs", { method: "POST", headers, signal: AbortSignal.timeout(5000) });
  const created = await create.json();
  if (!create.ok) throw new Error(created.error || "Could not start local compression.");
  const path = HELPER + "/jobs/" + encodeURIComponent(created.id);
  try {
    if (signal.aborted) throw new DOMException("Cancelled", "AbortError");
    // The telemetry goes first, so that the helper starts the sync as soon as the video has arrived.
    let syncing = false;
    if (options.telemetry && !health.sync) options.onSync?.({ state: "error", error: "Restart the video helper (npm run video-helper) to sync the video automatically." });
    else if (options.telemetry) {
      const sent = await fetch(path + "/telemetry", { method: "PUT", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(options.telemetry), signal });
      if (sent.ok) { syncing = true; options.onSync?.({ state: "running" }); }
      else options.onSync?.({ state: "error", error: ((await sent.json().catch(() => ({}))) as { error?: string }).error || "The video helper did not take the GPS track for the sync." });
    }
    progress({ stage: "preparing", percent: 0 });
    await new Promise<void>((resolve, reject) => {
      const request = new XMLHttpRequest();
      const abort = () => request.abort();
      signal.addEventListener("abort", abort, { once: true });
      const finish = (error?: Error) => { signal.removeEventListener("abort", abort); if (error) reject(error); else resolve(); };
      request.open("PUT", path + "/source");
      request.setRequestHeader("Authorization", headers.Authorization);
      request.setRequestHeader("Content-Type", "application/octet-stream");
      request.upload.onprogress = event => progress({ stage: "preparing", percent: event.lengthComputable ? event.loaded / event.total * 100 : null });
      request.onerror = () => finish(new Error("The local video helper disconnected."));
      request.onabort = () => finish(new DOMException("Cancelled", "AbortError"));
      request.onload = () => { if (request.status === 202) finish(); else { let message = "Could not prepare this video locally."; try { message = JSON.parse(request.responseText).error || message; } catch {} finish(new Error(message)); } };
      if (signal.aborted) { finish(new DOMException("Cancelled", "AbortError")); return; }
      request.send(file);
    });
    let reported = "";
    for (;;) {
      const response = await fetch(path, { headers, signal });
      const job = await response.json();
      if (!response.ok || job.state === "error") throw new Error(job.error || "Video compression failed.");
      const sync: ClipSyncJob | null = syncing ? job.sync : null;
      if (sync && JSON.stringify(sync) !== reported) { reported = JSON.stringify(sync); options.onSync?.(sync); }
      // The helper keeps the original until the sync has read it, and deleting the job stops the sync, so wait for both.
      if (syncing && job.state === "ready" && !sync) options.onSync?.({ state: "error", error: "The video helper did not report a sync result." });
      if (job.state === "ready" && (!syncing || !sync || sync.state !== "running")) break;
      progress(job.state === "ready" ? { stage: "syncing", percent: null } : { stage: "compressing", percent: job.progress });
      await new Promise<void>((resolve, reject) => {
        const abort = () => { clearTimeout(timer); reject(new DOMException("Cancelled", "AbortError")); };
        const timer = setTimeout(() => { signal.removeEventListener("abort", abort); resolve(); }, 500);
        signal.addEventListener("abort", abort, { once: true });
        if (signal.aborted) abort();
      });
    }
    progress({ stage: "loading", percent: 100 });
    const response = await fetch(path + "/output", { headers, signal });
    if (!response.ok) throw new Error("Could not load the compressed playback copy.");
    return await response.blob();
  } finally {
    await fetch(path, { method: "DELETE", headers, signal: AbortSignal.timeout(5000) }).catch(() => {});
  }
}
