import assert from "node:assert/strict";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, test } from "node:test";
import { AIError, ask, askJson, available, speak, transcribe } from "../src/ai.ts";

// Un modelo de mentira: contesta lo que diga `reply` y guarda lo último que le pidieron.
let reply = "hola", last = { path: "", body: "" };
const server = createServer(async (req, res) => {
  let body = "";
  for await (const x of req) body += x;
  last = { path: req.url ?? "", body };
  if (req.url?.endsWith("speech")) return res.setHeader("content-type", "audio/wav").end("RIFF");
  res.setHeader("content-type", "application/json");
  res.end(JSON.stringify(req.url?.endsWith("models") ? { data: [{ id: "texto" }] } : req.url?.endsWith("transcriptions") ? { text: "comprar pan" } : { choices: [{ message: { content: reply } }] }));
});
before(async () => {
  await new Promise<void>((ok) => server.listen(0, "127.0.0.1", ok));
  process.env.AI_BASE_URL_TEST = `http://127.0.0.1:${(server.address() as AddressInfo).port}/v1`;
});
after(() => { server.close(); });

test("texto, y una foto con datos", async () => {
  assert.equal(await ask("saludá"), "hola");
  reply = '{"total": 1250.5}';
  const d = await askJson<{ total: number }>("¿cuánto es?", { type: "object" }, { photos: [{ data: Buffer.from("foto"), type: "image/jpeg" }] });
  assert.equal(d.total, 1250.5);
  assert.match(last.body, /data:image\/jpeg;base64,Zm90bw==/);
});
test("voz en los dos sentidos, y qué hay", async () => {
  assert.equal(await transcribe(Buffer.from("audio"), "nota.webm"), "comprar pan");
  assert.equal((await speak("listo")).type, "audio/wav");
  assert.deepEqual(await available(), { text: true, vision: false, transcribe: false, speak: false });
});
test("sin inteligencia artificial, avisa", async () => {
  const url = process.env.AI_BASE_URL_TEST;
  delete process.env.AI_BASE_URL_TEST;
  await assert.rejects(ask("hola"), (e) => e instanceof AIError && e.code === "apagada");
  assert.equal((await available()).text, false);
  process.env.AI_BASE_URL_TEST = url;
});
