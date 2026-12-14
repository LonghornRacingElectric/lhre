// Port of db.py — read-only Postgres access for the MoTeC exporter.
// Enforces the safety contract: SELECT/CTE only, read-only transaction, statement timeout.

import { readFileSync } from "fs";
import { Pool, type PoolClient } from "pg";
import type { Settings } from "./config";

const SELECT_RE = /^\s*(select|with)\b/i;
const FORBIDDEN_RE = /\b(insert|update|delete|merge|alter|drop|create|truncate|grant|revoke|vacuum|copy\s+[^()]*\s+from)\b/i;

// Pools keyed by connection identity so we don't reconnect per query.
const pools = new Map<string, Pool>();

// Each sslmode except "disable" checks the certificate. Without the check, any host on the path can pose as the
// database and read the password. `host` is for a database at an IP address: pg passes only host names to TLS,
// and Node then compares the certificate with "localhost".
function sslFor(settings: Settings) {
  return { host: settings.dbHost, ca: settings.dbSslrootcert ? readFileSync(settings.dbSslrootcert) : undefined };
}

function poolFor(settings: Settings): Pool {
  const key = `${settings.dbHost}:${settings.dbPort}/${settings.dbName}/${settings.dbUser}`;
  let pool = pools.get(key);
  if (!pool) {
    pool = new Pool({
      host: settings.dbHost,
      port: settings.dbPort,
      database: settings.dbName,
      user: settings.dbUser,
      password: settings.dbPassword,
      ssl: settings.dbSslmode && settings.dbSslmode !== "disable" ? sslFor(settings) : undefined,
      connectionTimeoutMillis: settings.dbConnectTimeout * 1000,
      max: 4,
    });
    pools.set(key, pool);
  }
  return pool;
}

function assertReadOnly(sql: string): void {
  if (!SELECT_RE.test(sql)) throw new Error("Only SELECT/CTE queries are allowed.");
  if (FORBIDDEN_RE.test(sql)) throw new Error("Query contains a forbidden mutating keyword.");
}

export class ReadOnlyDatabase {
  constructor(private settings: Settings) {}

  async query<T = Record<string, unknown>>(sql: string, params: unknown[] = []): Promise<T[]> {
    assertReadOnly(sql);
    if (!this.settings.dbPassword) throw new Error(`${(this.settings.car || "orion").toUpperCase()}_DB_PASSWORD is not set.`);
    const pool = poolFor(this.settings);
    const client: PoolClient = await pool.connect();
    try {
      await client.query("BEGIN TRANSACTION READ ONLY");
      await client.query("SET LOCAL statement_timeout = 30000");
      const res = await client.query(sql, params);
      await client.query("COMMIT");
      return res.rows as T[];
    } catch (err) {
      try { await client.query("ROLLBACK"); } catch { /* ignore */ }
      throw err;
    } finally {
      client.release();
    }
  }
}
