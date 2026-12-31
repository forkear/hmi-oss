import { readdir, readFile } from "node:fs/promises";
import pg from "pg";

try { process.loadEnvFile(); } catch { /* sin .env: la dirección ya viene en el entorno */ }

// Las pruebas usan su propia base: nunca tocan los datos cargados.
const testing = process.env.NODE_ENV === "test";
const url = testing ? process.env.DATABASE_URL_TEST : process.env.DATABASE_URL;
if (!url) throw new Error(`Falta ${testing ? "DATABASE_URL_TEST" : "DATABASE_URL"}`);

export const db = new pg.Pool({ connectionString: url, max: 10 });
db.on("error", (e) => console.error("Postgres:", e.message));

/** Aplica, en orden y una sola vez, los archivos nuevos de migrations/. */
export async function migrate(): Promise<void> {
  const dir = new URL("../migrations/", import.meta.url);
  const files = (await readdir(dir)).filter((f) => f.endsWith(".sql")).sort();
  const c = await db.connect();
  try {
    await c.query("select pg_advisory_lock(4711)");
    await c.query("create table if not exists _migrations (name text primary key, applied_at timestamptz not null default now())");
    const done = new Set((await c.query<{ name: string }>("select name from _migrations")).rows.map((r) => r.name));
    for (const f of files.filter((x) => !done.has(x))) {
      try {
        await c.query("begin");
        await c.query(await readFile(new URL(f, dir), "utf8"));
        await c.query("insert into _migrations (name) values ($1)", [f]);
        await c.query("commit");
      } catch (e) {
        await c.query("rollback");
        throw new Error(`migrations/${f}: ${(e as Error).message}`);
      }
    }
  } finally {
    await c.query("select pg_advisory_unlock(4711)").catch(() => {});
    c.release();
  }
}
