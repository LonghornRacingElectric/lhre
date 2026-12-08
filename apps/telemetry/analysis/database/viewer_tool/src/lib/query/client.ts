import { gatewayUrl, missingTokenMessage, rejectedTokenMessage, unreachableMessage } from "./setup";

// Server-side consumers share the gateway and never expose its token.
export async function gatewayJSON<T>(path: string, body?: unknown): Promise<T> {
  const token = process.env.QUERY_API_TOKEN;
  if (!token) throw new Error(missingTokenMessage());
  let result: Response;
  try {
    result = await fetch(`${gatewayUrl()}${path}`, {
      method: body === undefined ? "GET" : "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(35000), cache: "no-store",
    });
  } catch (error) {
    // A timeout is a slow gateway, not a missing one. Keep its own error.
    if (error instanceof Error && error.name === "TimeoutError") throw error;
    throw new Error(unreachableMessage(), { cause: error });
  }
  if (result.status === 401) throw new Error(rejectedTokenMessage());
  if (!result.ok) throw new Error(`Gateway HTTP ${result.status}: ${(await result.text()).slice(0, 1000)}`);
  return result.json() as Promise<T>;
}

export type GatewayRow = { ts: string; sample_time_ns: string; session_start_ms: string; signal: string; value: unknown };
export type GatewaySignal = { signal: string; group: string; value_type: string; repeated: boolean; unit: string | null; rate_hz: number | null; aggregates: string[] };
export type GatewayCatalog = { schema_version: string; signals: GatewaySignal[] };
export type GatewayLiveStatus = { ready: boolean; kafka_lag_messages: number | null; latest_sample_ms: number | null; observed_at_ms: number | null };
export async function gatewayRows(body: Record<string, unknown>): Promise<GatewayRow[]> {
  const rows: GatewayRow[] = [];
  let token: string | null = null;
  do {
    const page = await gatewayJSON<{ data: GatewayRow[]; next_page_token: string | null }>("/v1/query", { car: "artemis", page_size: 10000, ...body, page_token: token });
    rows.push(...page.data);
    if (rows.length > 1_000_000) throw new Error("Gateway result exceeds viewer limit; narrow the range");
    token = page.next_page_token;
  } while (token);
  return rows;
}
export async function gatewaySessions() {
  const result = await gatewayJSON<{ sessions: Array<{ start_time: number; end_time: number; session_start_ms: string }> }>("/v1/sessions");
  return result.sessions.map(s => ({ start_ms: String(s.start_time), end_ms: String(s.end_time) }));
}
