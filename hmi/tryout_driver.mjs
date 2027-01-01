// El navegador de la prueba de uso (tryout.py). Corre en el contenedor de trabajo: recibe una orden por renglón y contesta lo que se ve.
import { spawn } from "node:child_process";
import { mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { createInterface } from "node:readline";

const DIR = "/tmp/prueba", nap = (ms) => new Promise((ok) => setTimeout(ok, ms));
const say = (x) => process.stdout.write(JSON.stringify(x) + "\n");
await mkdir(DIR, { recursive: true });

let speech = 0, heard = 0;                     // cuánto dura la frase, y cuántas veces la aplicación abrió el micrófono
// Lo que la página le pide al servidor y lo que le contesta: dice en qué paso se rompe un dato
let asked = new Map(), traffic = [], reading = [];
const short = (s, n) => { s = String(s ?? "").replace(/"[^"]{300,}"/g, '"(largo)"').replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n) + "…" : s; };
function answered(q, body) {
  const line = `${q.method} ${q.path}${q.sent ? ` ${short(q.sent, 300)}` : ""} → ${q.status}${body ? ` ${short(body, 400)}` : ""}`;
  traffic.push(line);
  if (q.status >= 400) events.push(`El servidor contestó con un error: ${line}`);
}
let proc, ws, id = 0, calls = new Map(), events = [], chooser = null, session;
function send(method, params = {}, s = session) {
  return new Promise((ok, no) => {
    const n = ++id, t = setTimeout(() => { calls.delete(n); no(new Error(`${method}: no contestó`)); }, 20000);
    calls.set(n, (m) => { clearTimeout(t); m.error ? no(new Error(m.error.message)) : ok(m.result); });
    ws.send(JSON.stringify({ id: n, method, params, ...(s ? { sessionId: s } : {}) }));
  });
}
function got(m) {
  if (m.id) { calls.get(m.id)?.(m); calls.delete(m.id); return; }
  const p = m.params ?? {};
  if (m.method === "Page.javascriptDialogOpening") { events.push(`Apareció un aviso: «${p.message}» (se aceptó)`); send("Page.handleJavaScriptDialog", { accept: true, promptText: p.defaultPrompt ?? "" }).catch(() => {}); }
  if (m.method === "Network.requestWillBeSent" && (/^(Fetch|XHR)$/.test(p.type) || p.request.method !== "GET")) {
    const u = new URL(p.request.url), kind = p.request.headers["Content-Type"] ?? "";
    asked.set(p.requestId, { method: p.request.method, path: u.pathname + u.search, sent: /multipart|octet|image|audio/.test(kind) ? `(${kind.split(";")[0]})` : p.request.postData, status: 0 });
  }
  if (m.method === "Network.responseReceived" && asked.has(p.requestId)) asked.get(p.requestId).status = p.response.status;
  if (m.method === "Network.loadingFinished" && asked.has(p.requestId)) {
    const q = asked.get(p.requestId); asked.delete(p.requestId);
    reading.push(send("Network.getResponseBody", { requestId: p.requestId }).then((r) => answered(q, r.base64Encoded ? "(archivo)" : r.body), () => answered(q, "")));
  }
  if (m.method === "Network.loadingFailed" && asked.has(p.requestId)) { const q = asked.get(p.requestId); asked.delete(p.requestId); if (!p.canceled) { q.status = `no llegó (${p.errorText})`; answered(q, ""); } }
  if (m.method === "Page.fileChooserOpened") { chooser = p.backendNodeId; events.push("Se abrió el selector de archivos: usá la acción archivo, sin número"); }
  if (m.method === "Runtime.exceptionThrown") events.push(`Error de la página: ${(p.exceptionDetails?.exception?.description ?? p.exceptionDetails?.text ?? "").split("\n")[0].slice(0, 200)}`);
}
async function close() { try { ws?.close(); } catch { /* ya estaba */ } if (proc) { proc.kill("SIGKILL"); await nap(300); } session = undefined; }
async function open(url, mic) {
  await close();
  await rm(`${DIR}/perfil`, { recursive: true, force: true });
  proc = spawn("chromium", ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--no-first-run", `--user-data-dir=${DIR}/perfil`, "--proxy-bypass-list=127.0.0.1",
    "--autoplay-policy=no-user-gesture-required", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", ...(mic ? [`--use-file-for-fake-audio-capture=${DIR}/${mic}%noloop`] : []),
    "--remote-debugging-port=0", "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
  const at = await new Promise((ok, no) => {
    let b = ""; const t = setTimeout(() => no(new Error("el navegador no arrancó")), 30000);
    proc.stderr.on("data", (d) => { b = (b + d).slice(-4000); const m = b.match(/ws:\/\/\S+/); if (m) { clearTimeout(t); ok(m[0]); } });
  });
  ws = new WebSocket(at); ws.onmessage = (e) => got(JSON.parse(e.data));
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = () => no(new Error("el navegador no contesta")); });
  const { targetInfos } = await send("Target.getTargets", {}, null);
  ({ sessionId: session } = await send("Target.attachToTarget", { targetId: targetInfos.find((t) => t.type === "page").targetId, flatten: true }, null));
  await Promise.all([send("Page.enable"), send("Runtime.enable"), send("DOM.enable"), send("Network.enable")]);
  await send("Page.setInterceptFileChooserDialog", { enabled: true });
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => { const m = navigator.mediaDevices; if (!m) return; window.__hmiMic = 0; const real = m.getUserMedia.bind(m); m.getUserMedia = async (c) => { const s = await real(c); if (c?.audio) window.__hmiMic++; return s; }; })()` });
  events = []; chooser = null; heard = 0; asked = new Map(); traffic = []; reading = [];
  await send("Page.navigate", { url });
  await nap(1200);
}
async function js(expression) {
  const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description?.split("\n")[0] ?? "error");
  return r.result.value;
}

// La pantalla en texto, en el orden en que se lee, con un número en cada cosa que se puede usar
const LOOK = `(() => {
  const out = [], all = []; let n = 0;
  const seen = (e) => { const s = getComputedStyle(e), r = e.getBoundingClientRect(); return s.visibility !== "hidden" && s.display !== "none" && +s.opacity > 0.05 && (r.width > 1 && r.height > 1 || s.display === "contents" || e.children.length > 0); };
  const name = (e) => (e.getAttribute("aria-label") || (e.labels && [...e.labels].map((l) => l.innerText).join(" ")) || e.placeholder || e.title || e.innerText || e.alt || e.name || "").replace(/\\s+/g, " ").trim().slice(0, 90);
  const walk = (node, inside) => {
    for (const e of node.childNodes) {
      if (e.nodeType === 3) { const t = e.data.replace(/\\s+/g, " ").trim(); if (t && !inside) out.push(t); continue; }
      if (e.nodeType !== 1 || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(e.tagName)) continue;
      const g = e.tagName, file = g === "INPUT" && e.type === "file";
      if (!seen(e) && !file) continue;
      const field = /^(INPUT|TEXTAREA|SELECT)$/.test(g) || e.isContentEditable, press = /^(BUTTON|A|SUMMARY)$/.test(g) || e.getAttribute("role") === "button" || e.onclick || (!inside && getComputedStyle(e).cursor === "pointer" && g !== "LABEL" && e.innerText?.length < 120);
      if (field && e.type !== "hidden") {
        all[++n] = e; const box = e.type === "checkbox" || e.type === "radio";
        const val = box ? (e.checked ? "marcado" : "sin marcar") : g === "SELECT" ? "elegido «" + (e.selectedOptions[0]?.text ?? "") + "» de: " + [...e.options].slice(0, 20).map((o) => o.text.trim()).join(" | ") : file ? "para subir un archivo" : "tiene «" + (e.value ?? e.innerText ?? "").slice(0, 200) + "»";
        out.push("[" + n + " campo " + (g === "INPUT" ? e.type : g.toLowerCase()) + " «" + name(e) + "» " + val + (e.disabled ? ", apagado" : "") + "]");
        continue;
      }
      if (press && !inside) { all[++n] = e; out.push("[" + n + " botón «" + name(e) + "»" + (e.disabled ? ", apagado" : "") + (/\\b(activ[ao]?|active|selected|elegid[ao])\\b/i.test(e.className) || e.getAttribute("aria-pressed") === "true" || e.getAttribute("aria-selected") === "true" ? ", elegido" : "") + "]"); walk(e, true); continue; }
      if (g === "IMG") { if (e.alt) out.push("(imagen: " + e.alt + ")"); continue; }
      if (g === "CANVAS") { out.push("(dibujo que no se puede leer)"); continue; }
      if (e.shadowRoot) walk(e.shadowRoot, inside);
      walk(e, inside);
    }
  };
  walk(document.body, false); window.__hmi = all;
  return out.join("\\n").slice(0, 7000);
})()`;
async function look() {
  for (let i = 0; ; i++) { try { return await js(LOOK); } catch (e) { if (i > 4) throw e; await nap(500); } }        // justo estaba cambiando de página
}
async function settle(most, before) {           // hasta que la pantalla cambie y quede quieta
  let last = before ?? await look(), changed = false, calm = 0;
  for (const end = Date.now() + most; Date.now() < end;) {
    await nap(400);
    const now = await look();
    if (now !== last) { last = now; changed = true; calm = 0; } else if (++calm >= 3 && (changed || before === undefined)) break;
  }
  return last;
}
async function press(n) {
  const p = await js(`(() => { const e = window.__hmi?.[${Number(n)}]; if (!e || !e.isConnected) return null; e.scrollIntoView({ block: "center", behavior: "instant" }); const r = e.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
  if (!p) throw new Error(`no hay nada con el número ${n}: mirá la pantalla de nuevo`);
  for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: p.x, y: p.y, button: "left", clickCount: 1 });
}
async function listen() {                       // si abrió el micrófono, se le dice la frase entera antes de seguir
  if (!speech) return;
  await nap(300);
  const now = await js("window.__hmiMic || 0").catch(() => 0);
  if (now > heard) { await nap(speech); events.push("La aplicación abrió el micrófono y se dijo la frase entera. Si hay que avisarle que terminaste, tocá ese botón ahora"); }
  heard = now;
}
const KEEP = /^(date|time|datetime-local|month|week|color|range)$/;
async function act(o) {
  const n = Number(o.n);
  if (o.accion === "tocar") {
    if (await js(`(() => { const e = window.__hmi?.[${n}]; return !!e && (e.tagName === "SELECT" || (e.tagName === "INPUT" && ${KEEP}.test(e.type))); })()`)) throw new Error(`el ${n} es un campo: no se toca, se le pone el valor con la acción escribir`);
    await press(n);
  }
  else if (o.accion === "escribir") {
    const kind = await js(`(() => { const e = window.__hmi?.[${n}]; return e ? (e.tagName === "SELECT" ? "select" : e.type || "text") : null; })()`);
    if (!kind) throw new Error(`no hay un campo con el número ${n}`);
    const text = JSON.stringify(String(o.texto ?? ""));
    if (kind === "select") {
      if (!await js(`(() => { const e = window.__hmi[${n}], o = [...e.options].find((x) => x.text.trim() === ${text}.trim()) ?? [...e.options].find((x) => x.text.toLowerCase().includes(${text}.trim().toLowerCase())); if (!o) return false; e.value = o.value; for (const t of ["input", "change"]) e.dispatchEvent(new Event(t, { bubbles: true })); return true; })()`)) throw new Error("esa opción no está en la lista");
    } else if (KEEP.test(kind)) {
      const value = JSON.stringify(kind === "time" ? String(o.texto ?? "").replace(/^(\d):/, "0$1:") : String(o.texto ?? ""));
      if (!await js(`(() => { const e = window.__hmi[${n}]; Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(e, ${value}); for (const t of ["input", "change"]) e.dispatchEvent(new Event(t, { bubbles: true })); return !!e.value || !${value}; })()`)) throw new Error(`ese campo no acepta «${o.texto}»: ${kind === "time" ? "va HH:MM" : kind === "date" ? "va AAAA-MM-DD" : "va de otra forma"}`);
    } else {
      await press(n);
      await js(`(() => { const e = window.__hmi[${n}]; e.focus(); e.select ? e.select() : document.execCommand("selectAll"); })()`);
      await send("Input.insertText", { text: String(o.texto ?? "") });
    }
  } else if (o.accion === "enter") { for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, ...(type === "keyDown" ? { text: "\r" } : {}) }); }
  else if (o.accion === "archivo") {
    const files = [`${DIR}/${o.nombre}`];
    if (chooser) { await send("DOM.setFileInputFiles", { files, backendNodeId: chooser }); chooser = null; }
    else {
      const r = await send("Runtime.evaluate", { expression: `window.__hmi?.[${n}]` });
      if (!r.result.objectId) throw new Error("primero tocá el botón que abre el selector de archivos, o decí el número del campo");
      await send("DOM.setFileInputFiles", { files, objectId: r.result.objectId });
    }
  } else if (o.accion !== "esperar") throw new Error("esa acción no existe");
}

/** Lo que viajó desde la última vez y, si el servidor falló por dentro, lo último que escribió. */
async function network() {
  await Promise.allSettled(reading.splice(0));
  const net = traffic.splice(0);
  if (net.some((x) => / → 5\d\d/.test(x))) net.push(`La consola del servidor: ${short((await readFile("/tmp/app.log", "utf8").catch(() => "")).slice(-700), 700)}`);
  return net;
}

say({ ready: true });
for await (const line of createInterface({ input: process.stdin })) {
  const o = JSON.parse(line);
  try {
    if (o.file) { await writeFile(`${DIR}/${o.file}`, Buffer.from(o.data, "base64")); say({ ok: true }); continue; }
    if (o.draw) {                                   // una foto: lo que dice el papel, sobre una mesa y un poco torcida
      await writeFile(`${DIR}/papel.html`, `<meta charset=utf-8><body style="margin:0;height:1200px;background:#7a7066;display:grid;place-items:center"><pre style="background:#faf8f0;color:#2b2b2b;padding:44px;font:26px/1.7 monospace;max-width:760px;white-space:pre-wrap;transform:rotate(-2deg)">${o.lines.join("\n").replace(/&/g, "&amp;").replace(/</g, "&lt;")}</pre>`);
      await open(`file://${DIR}/papel.html`);
      await send("Emulation.setDeviceMetricsOverride", { width: 900, height: 1200, deviceScaleFactor: 1, mobile: false });
      await nap(300);
      await writeFile(`${DIR}/${o.draw}`, Buffer.from((await send("Page.captureScreenshot", { format: "jpeg", quality: 82 })).data, "base64"));
      say({ ok: true }); continue;
    }
    let screen, same = false;
    if (o.open) { speech = o.ms ?? 0; await open(o.open, o.mic); screen = await settle(6000); }
    else {
      const before = await look(); events = [];
      // varias seguidas (llenar un formulario): con los números de la pantalla que se vio, sin volver a mirarla en el medio
      const all = o.varias ?? [o], last = all.at(-1);
      for (const [i, x] of all.entries()) {
        try { await act(x); } catch (e) { throw new Error(all.length > 1 ? `acción ${i + 1} de ${all.length}: ${e.message}` : e.message); }
        if (i < all.length - 1) await nap(120);
      }
      await listen();
      screen = await settle(last.accion === "esperar" ? 90000 : 2500, before);
      const still = () => last.accion === "tocar" && screen === before && !chooser && !traffic.length && !reading.length && !asked.size;
      if (still()) {                                // el toque pudo caer al costado: de otra forma, antes de culpar a la aplicación
        await js(`window.__hmi?.[${Number(last.n)}]?.click()`).catch(() => {});
        screen = await settle(2500, before);
        same = still();
      }
    }
    const net = await network();
    if (same) events.push("No cambió nada en la pantalla");
    say({ ok: true, screen, net, same, events: events.splice(0) });
  } catch (e) { say({ ok: false, error: String(e.message ?? e).slice(0, 300), screen: await look().catch(() => ""), events: events.splice(0) }); }
}
await close();
