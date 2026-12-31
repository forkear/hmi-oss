import assert from "node:assert/strict";
import type { AddressInfo } from "node:net";
import { after, before, test } from "node:test";
import { app } from "../src/app.ts";
import { db, migrate } from "../src/db.ts";

let base = "";
const server = app.listen(0, "127.0.0.1");

before(async () => {
  await migrate();
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
after(async () => { server.close(); await db.end(); });

test("responde y llega a la base de datos", async () => {
  const r = await fetch(`${base}/api/health`);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true });
});
