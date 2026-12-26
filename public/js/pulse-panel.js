// Lo que comparten las tres formas de ver "Estado" (pulse.js: las dos animaciones; pulse-dash.js: el tablero): cómo se
// llama cada estado, los chips de arriba, la actividad y la ficha de lo que se toca. Sin Three.js.

import { T, LOCALE } from "./i18n.js";
import { mainName } from "./names.js";
import { tokens } from "./usage.js";

export const MAIN_COLORS = { idle: "#00f0ff", listening: "#39ff88", thinking: "#fcee0a", working: "#ff9b3d", speaking: "#b48cff", sleeping: "#4b5873" };
export const MAIN_LABELS = { idle: T("en espera"), listening: T("escuchando"), thinking: T("pensando"), working: T("usando herramientas"), speaking: T("hablando"), sleeping: T("durmiendo") };
export const STATE = {           // estado del agente → [color fijo o null (usa su tono), brillo, parpadeo Hz, texto]
  libre: [null, 0.35, 0, T("libre")],
  arrancando: [null, 0.75, 0.6, T("arrancando")],
  trabajando: [null, 1, 0.9, T("trabajando")],
  quieto: ["#ffb020", 0.8, 0.35, T("quieto")],
  esperando: ["#4d8dff", 0.6, 0.3, T("espera lugar")],
  trabado: ["#ff2a6d", 1, 1.2, T("sin señales")],
  bucle: ["#ff2a6d", 1.1, 3, T("en bucle")],
  bloqueado: ["#ff5050", 0.55, 0, T("bloqueado")],
};
export const TASK_COLORS = { running: null, claimed: null, ready: "#4d8dff", todo: "#4d8dff", triage: "#ff2a6d", scheduled: "#4d8dff",
  blocked: "#ff2a6d", review: "#fcee0a", done: "#39ff88" };
export const TASK_LABELS = { running: T("trabajando"), claimed: T("tomada"), ready: T("lista"), todo: T("en cola"), triage: T("por definir (se trabó dos veces)"),
  scheduled: T("programada"), blocked: T("bloqueada"), review: T("a revisar"), done: T("terminada") };
export const PULSE_TEXT = { ok: T("avanza"), quieto: T("quieto"), espera: T("espera lugar"), trabado: T("sin señales"), bucle: T("en bucle") };
export const TOOL_VERBS = {       // herramienta de Hermes → qué está haciendo, en criollo
  terminal: T("terminal"), read_file: T("lee"), write_file: T("escribe"), patch: T("edita"), search_files: T("busca"),
  execute_code: T("ejecuta código"), browser_exec: T("navegador"), web_search: T("busca en la web"), web_extract: T("lee una página"),
  skill_view: T("consulta una habilidad"), kanban_show: T("mira la tarea"), kanban_list: T("mira el tablero"),
  kanban_create: T("crea una tarea"), kanban_complete: T("termina la tarea"), kanban_block: T("pide ayuda"),
  kanban_unblock: T("desbloquea"), kanban_comment: T("comenta"), kanban_heartbeat: T("avisa que sigue"),
  lancedb_recall: T("recuerda"), lancedb_remember: T("guarda un recuerdo"), lancedb_forget: T("olvida algo"), delegate_task: T("delega"),
};
export const verb = (tool) => TOOL_VERBS[tool] || (tool || "").replace(/_/g, " ");
export const WORKING = ["trabajando", "arrancando", "quieto", "trabado", "bucle"];

export function hue(id) {         // el mismo tono por agente que en el Equipo
  let x = 0;
  for (const ch of id || "") x = (x * 31 + ch.charCodeAt(0)) % 360;
  return 60 + (x % 240);
}
export function ago(sec) {
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return `${sec} s`;
  if (sec < 3600) return `${Math.floor(sec / 60)} min`;
  return `${Math.floor(sec / 3600)} h ${Math.floor((sec % 3600) / 60)} min`;
}
export function clock(ts) {
  return new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}
export function mk(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

export function plural(n, word) { return `${n} ${word}${n === 1 ? "" : "s"}`; }

export class PulsePanel {
  /** @param {HTMLElement} root  #pulse (ya existe en index.html)
   *  @param deps  { send, openTask(id, live), stopTask(id, reason), talkTo(id), openSystem() } */
  constructor(root, deps) {
    this.root = root;
    this.d = deps;
    this.card = root.querySelector("#pvCard");
    this.feed = root.querySelector("#pvFeed");
    this.strip = root.querySelector("#pvStrip");
    this.sub = root.querySelector("#pvSub");
    this.open = false;
    this.data = null;
    this.selected = null;
    this.mainAct = "idle";
  }

  /** La ficha se abrió o se cerró: cada vista acomoda lo suyo. */
  _offset() {}

  _index(m) {
    this.byTask = new Map((m.tasks || []).map((t) => [t.id, t]));
    this.byAgent = new Map((m.agents || []).map((a) => [a.id, a]));
  }

  /** Los modelos en uso, sin repetir: {id, label, local, state, note, users}. Guarda cuál usa cada agente. */
  _servers(m) {
    const all = new Map();
    this.brainOf = new Map();
    for (const a of m.agents || []) {
      const e = m.telemetry?.engines?.[a.id];
      if (!e?.model) continue;
      const id = `srv:${e.local ? "casa" : "red"}:${e.server || e.model}`;
      if (!all.has(id)) all.set(id, { id, label: e.server || e.model, local: e.local, ok: false, users: [], models: new Set() });
      const s = all.get(id);
      s.users.push(a.id);
      s.models.add(e.model);
      if (e.state === "bad") s.note = e.note;
      else s.ok = true;
      this.brainOf.set(a.main ? "main" : `agent:${a.id}`, id);
    }
    return this.servers = [...all.values()].sort((a, b) => a.id.localeCompare(b.id));
  }

  _agentState(a) { return STATE[a?.state] || STATE.libre; }

  _sub() {
    const m = this.data;
    const subs = (m.agents || []).filter((a) => !a.main);
    const working = subs.filter((a) => ["trabajando", "arrancando", "quieto", "trabado", "bucle"].includes(a.state)).length;
    this.sub.textContent = T`${subs.length} agentes · ${working} trabajando · ${clock(m.at)}`;
  }

  _strip() {
    const m = this.data;
    const runs = (m.tasks || []).filter((t) => t.run);
    const count = (p) => runs.filter((t) => t.run.pulse === p).length;
    const chips = [];
    const chip = (cls, text, attrs = {}) => {
      const c = mk(attrs.svc || attrs.feed ? "button" : "span", `pv-chip ${cls}`, text);
      if (attrs.svc) { c.type = "button"; c.dataset.svc = attrs.svc; }
      if (attrs.feed) { c.type = "button"; c.dataset.feed = "1"; }
      chips.push(c);
    };
    chip("pv-chip--ok", T`● ${count("ok")} avanzan`);
    if (count("espera")) chip("", T`◷ ${count("espera")} esperando lugar`);
    if (count("quieto")) chip("pv-chip--warn", T`◐ ${count("quieto")} quieto${count("quieto") > 1 ? "s" : ""}`);
    const bad = count("trabado") + count("bucle");
    if (bad) chip("pv-chip--bad", T`▲ ${bad} sin señales`);
    const queued = (m.tasks || []).filter((t) => ["ready", "todo", "scheduled"].includes(t.status) && !t.paused).length;
    if (queued) chip("", T`${queued} en cola`);
    const paused = (m.tasks || []).filter((t) => t.paused).length;
    if (paused) chip("", T`❚❚ ${paused} en pausa`);
    const blocked = (m.tasks || []).filter((t) => t.status === "blocked" || t.status === "triage").length;
    if (blocked) chip("pv-chip--bad", T`${blocked} bloqueada${blocked > 1 ? "s" : ""}`);
    const svc = m.services || [];
    const down = svc.filter((s) => !s.ok);
    chip(down.length ? "pv-chip--bad" : "pv-chip--ok", down.length ? T`${down.length} servicio${down.length > 1 ? "s" : ""} caído${down.length > 1 ? "s" : ""}` : T`servicios ${svc.length}/${svc.length}`);
    const alarms = (m.events || []).filter((e) => e.alarm && m.at - e.at < 3600).length;
    chip(alarms ? "pv-chip--bad" : "", alarms ? T`Actividad · ${alarms} alerta${alarms > 1 ? "s" : ""}` : T("Actividad"), { feed: true });
    this.strip.replaceChildren(...chips);
  }

  _feed() {
    const list = this.feed.querySelector(".pv-feed__list");
    const ev = this.data?.events || [];
    if (!ev.length) { list.replaceChildren(mk("p", "pv-feed__empty", T("Sin movimiento en el tablero todavía."))); return; }
    list.replaceChildren(...ev.map((e) => {
      const r = mk("button", `pv-ev${e.alarm ? " is-alarm" : ""} pv-ev--${e.kind}`);
      r.type = "button";
      r.dataset.task = e.task;
      const who = this.byAgent?.get(e.agent)?.name || e.agent || "";
      r.append(mk("time", "pv-ev__at", clock(e.at)),
        mk("span", "pv-ev__what", `${who ? `${who[0].toUpperCase()}${who.slice(1)} · ` : ""}${e.label}`),
        mk("span", "pv-ev__title", e.title));
      if (e.detail) r.append(mk("span", "pv-ev__detail", e.detail));
      return r;
    }));
  }

  /** Lo último que se escuchó: el paso de alguno que trabaja (se van turnando) o el último movimiento. */
  _radio() {
    const p = mk("p", "pv-deck__radio");
    const on = (this.data.tasks || []).filter((t) => t.run?.tool || t.run?.opencode);
    if (on.length) {
      const t = on[Math.floor(this.data.at / 5) % on.length], who = this.byAgent.get(t.agent)?.name || t.agent || "";
      p.append(mk("b", "", who), ` ${t.run.tool ? `${verb(t.run.tool)}${t.run.tool_args ? ` ${t.run.tool_args}` : ""}` : T("OpenCode programando")}`);
      return p;
    }
    const e = this.data.events?.[0];
    if (e) p.append(mk("b", "", `${clock(e.at)} ${this.byAgent.get(e.agent)?.name || ""}`), ` ${e.label}: ${e.title}`);
    else p.append(T("Sin movimiento en el tablero todavía."));
    return p;
  }

  // ------------------------------------------------------------ ficha
  _card() {
    const id = this.selected;
    if (!id || !this.data) { this.card.hidden = true; this._offset(false); return; }
    const c = this.card;
    const rows = [];
    const row = (k, v, cls = "") => { if (v != null && v !== "") rows.push([k, v, cls]); };
    const actions = [];
    const act = (label, cls, fn) => { const b = mk("button", `pv-btn ${cls}`, label); b.type = "button"; b.addEventListener("click", fn); actions.push(b); };
    let title = "", sub = "", tone = "";
    const now = this.data.at;

    const runRows = (t) => {
      const r = t.run;
      if (!r) return;
      row(T("Pulso"), T`${PULSE_TEXT[r.pulse] || r.pulse} · sin actividad hace ${ago(r.idle)}`, `is-${r.pulse}`);
      if (t.now?.text) row(T("Ahora"), t.now.text);
      if (r.tool) row(T("Último paso"), `${r.tool}${r.tool_args ? ` · ${r.tool_args}` : ""}`);
      if (r.activity) row(T("Hermes dice"), r.activity);
      if (r.tools != null) row(T("Pasos"), T`${plural(r.tools, T("herramienta"))} · ${plural(r.calls, T("llamada"))} al modelo`);
      row(T("Trabajando hace"), r.started ? ago(now - r.started) : "");
      row(T("Proceso"), r.alive === false ? T`no existe (pid ${r.pid}): la tarea quedó huérfana` : r.alive ? T`vivo (pid ${r.pid})` : "", r.alive === false ? "is-trabado" : "");
      if (r.opencode) row("OpenCode", T("programando ahora en la carpeta"));
      if (!r.session) row(T("Sesión"), T("todavía no aparece la sesión del agente"));
    };

    if (id === "main") {
      title = mainName();
      sub = T("Agente principal · coordina al equipo");
      tone = this.mainAct;
      const me = this.byAgent?.get("default");
      row(T("Ahora"), MAIN_LABELS[this.mainAct] || this.mainAct);
      this._engineRows(row, "default", me);
      const subs = (this.data.agents || []).filter((a) => !a.main);
      row(T("Equipo"), subs.map((a) => `${a.name} (${this._agentState(a)[3]})`).join(" · ") || T("sin subagentes"));
    } else if (id.startsWith("agent:")) {
      const a = this.byAgent.get(id.slice(6)) || {};
      title = a.name ? a.name[0].toUpperCase() + a.name.slice(1) : id.slice(6);
      sub = a.description || "";
      tone = a.state;
      row(T("Estado"), this._agentState(a)[3], `is-${a.state}`);
      const t = a.task && this.byTask.get(a.task);
      if (t) { row(T("Tarea"), t.title); runRows(t); }
      row(T("En cola"), a.queued ? String(a.queued) : "");
      row(T("Bloqueadas"), a.blocked ? String(a.blocked) : "", "is-trabado");
      row(T("A revisar"), a.review ? String(a.review) : "");
      this._engineRows(row, a.id, a);
      if (t) {
        act(T("Ver en vivo"), "pv-btn--main", () => this.d.openTask(t.id, true));
        this._stopBtn(act, t.id, title);
      }
      if (a.main) act(T("Hablarle"), "", () => this.d.talkTo(a.id));
    } else if (id.startsWith("task:")) {
      const t = this.byTask.get(id.slice(5)) || {};
      title = t.title || id.slice(5);
      const who = this.byAgent.get(t.agent)?.name || t.agent || T("sin asignar");
      sub = `${who}${t.project ? ` · ${t.project}` : ""} · ${t.id}`;
      tone = t.run?.pulse || t.status;
      row(T("Estado"), t.paused ? T("en pausa (no se ejecuta hasta reanudarla)") : t.now?.kind === "wait" && t.now.text ? t.now.text : TASK_LABELS[t.status] || t.status, t.status === "blocked" || t.status === "triage" ? "is-trabado" : "");
      runRows(t);
      if (t.failures) row(T("Fallos seguidos"), String(t.failures), "is-quieto");
      if (t.block) row(T("Bloqueo"), t.block);
      if (t.status === "done" && t.completed) row(T("Terminó"), T`hace ${ago(now - t.completed)}`);
      else if (!t.run && t.created) row(T("Creada"), T`hace ${ago(now - t.created)}`);
      const parents = (this.data.links || []).filter((l) => l.to === t.id).map((l) => this.byTask.get(l.from)?.title || l.from);
      if (parents.length) row(T("Sigue de"), parents.join(" · "));
      if (t.run) act(T("Ver en vivo"), "pv-btn--main", () => this.d.openTask(t.id, true));
      act(T("Abrir tarea"), t.run ? "" : "pv-btn--main", () => this.d.openTask(t.id, false));
      if (t.paused) act(T("▶ Reanudar"), "pv-btn--main", () => this.d.send({ type: "team_task", id: t.id, action: "resume", text: "" }));
      else if (["todo", "ready", "blocked"].includes(t.status)) act(T("❚❚ Pausar"), "", () => this.d.send({ type: "team_task", id: t.id, action: "pause", text: "" }));
      if (t.run) this._stopBtn(act, t.id, who);
    } else if (id.startsWith("srv:")) {
      const s = this.servers?.find((x) => x.id === id) || {};
      title = s.label || "";
      sub = s.local ? T("Modelo en casa") : T("Modelo en internet");
      tone = s.ok ? "ok" : "bad";
      row(T("Estado"), s.ok ? T("responde") : s.note || T("no responde"), s.ok ? "is-ok" : "is-trabado");
      row(T("Modelo"), [...(s.models || [])].join(" · "));
      const name = (x) => (x === "default" ? mainName() : this.byAgent.get(x)?.name || x);
      row(T("Lo usan"), (s.users || []).map(name).join(" · "));
      row(T("Trabajando ahora"), (s.users || []).filter((x) => x !== "default" && WORKING.includes(this.byAgent.get(x)?.state)).map(name).join(" · ") || T("nadie"));
    } else if (id.startsWith("svc:")) {
      const s = (this.data.services || []).find((x) => x.id === id.slice(4)) || {};
      title = s.label || id.slice(4);
      sub = T("Servicio");
      tone = s.ok ? "ok" : "bad";
      row(T("Estado"), s.ok ? T("responde") : T("no responde"), s.ok ? "is-ok" : "is-trabado");
      row(T("Detalle"), s.detail);
      act(T("Ver sistema"), "", () => this.d.openSystem());
    }
    const head = mk("div", "pv-card__head");
    const tt = mk("div", "pv-card__titles");
    tt.append(mk("h3", "pv-card__title", title));
    if (sub) tt.append(mk("p", "pv-card__sub", sub));
    const x = mk("button", "pv-card__x");
    x.type = "button";
    x.setAttribute("aria-label", T("Cerrar"));
    x.textContent = "✕";
    x.addEventListener("click", () => this.select(null));
    head.append(tt, x);
    const dl = mk("dl", "pv-card__rows");
    for (const [k, v, cls] of rows) dl.append(mk("dt", "", k), mk("dd", cls, v));
    const bar = mk("div", "pv-card__actions");
    bar.append(...actions);
    c.dataset.tone = tone || "";
    c.replaceChildren(head, dl, ...(actions.length ? [bar] : []));
    c.hidden = false;
    this._offset(true);
  }

  _engineRows(row, id, a) {
    const k = this.data.telemetry || {}, e = k.engines?.[id], did = k.by?.[id];
    row(T("Modelo"), e?.model ? `${e.model} · ${e.server || (e.local ? T("en casa") : T("en internet"))}` : a?.model, e?.state === "bad" ? "is-trabado" : e?.state === "sub" ? "is-quieto" : "");
    if (e?.note) row("", e.note);
    if (did) row(T("Últimas 24 h"), [id !== "default" || did.done ? T`${did.done} terminadas` : "", did.tokens ? T`${tokens(did.tokens)} tokens` : ""].filter(Boolean).join(" · "));
  }

  _stopBtn(act, taskId, who) {
    act(T("Detener"), "pv-btn--danger", (e) => {
      const b = e.currentTarget;
      if (!b.classList.contains("is-confirm")) {
        b.classList.add("is-confirm");
        b.textContent = T("¿Detener? Tocá de nuevo");
        setTimeout(() => { b.classList.remove("is-confirm"); b.textContent = T("Detener"); }, 3500);
        return;
      }
      b.disabled = true;
      b.textContent = T("Deteniendo…");
      this.d.stopTask(taskId, T`Detenida desde el panel Estado (${who}).`);
    });
  }
}
