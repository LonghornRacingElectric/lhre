"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Video } from "lucide-react";

const URL_KEY = "trackside-stream-url";
const DEFAULT_URL = "http://localhost:8888/live/gopro/index.m3u8";

type Status = "idle" | "connecting" | "live" | "offline" | "error";
const LABEL: Record<Status, string> = { idle: "Not connected", connecting: "Connecting…", live: "Live", offline: "Waiting for the camera…", error: "Can't play this stream" };

const readUrl = () => { try { return localStorage.getItem(URL_KEY) || DEFAULT_URL; } catch { return DEFAULT_URL; } };

/** Live video from an HLS URL, e.g. a GoPro pushing RTMP (Quik) into MediaMTX. See stack/livestream/README.md. */
export function LiveStreamPanel() {
  const video = useRef<HTMLVideoElement>(null);
  const hlsRef = useRef<{ destroy: () => void } | null>(null);
  const retry = useRef<number | null>(null);
  const [url, setUrl] = useState(DEFAULT_URL);
  const [active, setActive] = useState(false);
  const [status, setStatus] = useState<Status>("idle");
  const [help, setHelp] = useState(false);
  useEffect(() => { setUrl(readUrl()); }, []);

  const stop = useCallback(() => {
    if (retry.current != null) { window.clearTimeout(retry.current); retry.current = null; }
    hlsRef.current?.destroy();
    hlsRef.current = null;
    const v = video.current;
    if (v) { v.pause(); v.removeAttribute("src"); v.load(); }
  }, []);

  useEffect(() => {
    if (!active) { stop(); setStatus("idle"); return; }
    let cancelled = false;
    const v = video.current;
    if (!v) return;
    setStatus("connecting");
    const again = () => {
      if (cancelled) return;
      setStatus("offline");
      stop();
      retry.current = window.setTimeout(() => { if (!cancelled) start(); }, 3000);
    };
    const start = async () => {
      if (cancelled) return;
      setStatus("connecting");
      if (v.canPlayType("application/vnd.apple.mpegurl")) { // Safari plays HLS itself
        v.src = url;
        void v.play().catch(() => {});
        return;
      }
      const { default: Hls } = await import("hls.js");
      if (cancelled) return;
      if (!Hls.isSupported()) { setStatus("error"); return; }
      const hls = new Hls({ lowLatencyMode: true, liveSyncDurationCount: 3, liveMaxLatencyDurationCount: 8, manifestLoadingMaxRetry: 0, levelLoadingMaxRetry: 0 });
      hlsRef.current = hls;
      hls.on(Hls.Events.MANIFEST_PARSED, () => { void v.play().catch(() => {}); });
      hls.on(Hls.Events.ERROR, (_e, data) => {
        if (!data.fatal) return;
        if (data.type === Hls.ErrorTypes.MEDIA_ERROR) { hls.recoverMediaError(); return; }
        again(); // network / manifest 404: the camera isn't publishing yet, try again
      });
      hls.loadSource(url);
      hls.attachMedia(v);
    };
    const onPlaying = () => { if (!cancelled) setStatus("live"); };
    v.addEventListener("playing", onPlaying);
    void start();
    return () => { cancelled = true; v.removeEventListener("playing", onPlaying); stop(); };
  }, [active, url, stop]);

  const save = (next: string) => { setUrl(next); try { localStorage.setItem(URL_KEY, next); } catch { /* storage blocked */ } };
  const mixed = typeof window !== "undefined" && window.location.protocol === "https:" && url.startsWith("http:");

  return (
    <section className="panel liveStream">
      <div className="panelTitle">
        <Video size={14} /><h2>Live video</h2>
        <span className="panelTitleRight"><span className={"streamStatus " + status}>{LABEL[status]}</span></span>
      </div>
      <div className="streamView">
        <video ref={video} muted playsInline controls={status === "live"} />
        {status !== "live" ? <div className="streamOverlay">{active ? LABEL[status] : "Enter the stream URL and press Connect"}</div> : null}
      </div>
      <div className="streamBar">
        <input type="url" value={url} onChange={(e) => save(e.target.value)} aria-label="HLS stream URL" spellCheck={false} disabled={active} />
        <button type="button" onClick={() => setActive((a) => !a)}>{active ? "Disconnect" : "Connect"}</button>
        <button type="button" onClick={() => setHelp((h) => !h)} aria-expanded={help}>Setup</button>
      </div>
      {mixed ? <p className="streamNote">This page is https, so the browser will block an http stream. Serve the stream over https or open Trackside Live over http.</p> : null}
      {help ? (
        <ol className="streamNote">
          <li>Start the media server (stack/livestream, <code>docker compose up</code>).</li>
          <li>In GoPro Quik, start a live stream to a custom RTMP destination: URL <code>rtmp://&lt;computer-ip&gt;:1935/live</code>, key <code>gopro</code>.</li>
          <li>Use <code>http://&lt;computer-ip&gt;:8888/live/gopro/index.m3u8</code> above and press Connect. Expect a few seconds of delay.</li>
        </ol>
      ) : null}
    </section>
  );
}
