import { Pool } from 'pg';

declare global {
  var pool: Pool | undefined;
}

const database = {
  username: "electric",
  password: process.env.ELECTRIC_PWD,
  host: "localhost",
  port: 5432,
  dbName: "telemetry",
}

if (!global.pool) {
  const connectionString =
    process.env.TELEMETRY_DATABASE_URL ??
    `postgresql://${database.username}:${database.password}@${database.host}:${database.port}/${database.dbName}`;

  global.pool = new Pool({
    connectionString,
    // Without this limit, a Postgres that accepts connections and does not answer holds every
    // request with no end. It limits only the wait for a connection from the pool, not a long query.
    connectionTimeoutMillis: 2000,
  });
}

export default global.pool!;
