/* ============================================================
   EQUIPO — pantalla propia (pensada para el celular)
   Inicio · Proyectos · Tareas · Agentes, con detalle a pantalla completa y formularios grandes.
   Navegación por pila: las pestañas son raíces; un detalle o un formulario se apila encima
   (sin barra de pestañas, con la acción principal fija abajo).
   Los datos llegan del servidor por WebSocket ("team", detalles bajo pedido); solo se dibuja
   la pantalla visible, y nunca mientras se está escribiendo.
   ============================================================ */

import { T, LANG, LANGS, LOCALE } from "./i18n.js";
import { renderMarkdown, renderMarkdownDoc, headingSlug } from "./markdown.js";
import { toolName } from "./monitor.js";
import { mainName } from "./names.js";
import { installMeeting, installProjectAuto } from "./meeting.js";
import { installVoices } from "./voices.js";
import { installUsage } from "./usage.js";
import { can, applyNeeds } from "./perms.js";
import { voiceStatus } from "./voicefx.js";

const STATUS = {
  running: [T("Trabajando"), "run"], claimed: [T("Arrancando"), "run"], ready: [T("En cola"), "wait"], todo: [T("En cola"), "wait"],
  triage: [T("Por definir"), "bad"], scheduled: [T("Programada"), "wait"], review: [T("A revisar"), "review"],
  blocked: [T("Bloqueada"), "bad"], paused: [T("Pausada"), "muted"], prep: [T("Preparando"), "run"], done: [T("Hecha"), "ok"], archived: [T("Archivada"), "muted"], failed: [T("Falló"), "bad"],
};
const ACTIVE = new Set(["running", "claimed", "ready", "todo", "triage", "scheduled", "review", "blocked"]);
const WORKING = new Set(["running", "claimed"]);
const REASSIGNABLE = new Set(["todo", "ready", "scheduled", "blocked", "triage"]);
/** Esperan una decisión tuya. "triage" = Hermes la apartó porque se bloqueó dos veces por lo mismo. */
const NEEDS_YOU = new Set(["review", "blocked", "triage"]);
/** Espera una decisión tuya (las que OpenCode está revisando antes de arrancar, no: se liberan solas). */
const needsYou = (t) => NEEDS_YOU.has(t.status) && !t.prep;
/** Qué pastilla lleva una tarea. */
// Tipo de proyecto: el elegido o, si no se tocó, el que nombra el objetivo ("una app en Flask…").
const kindOf = (st) => st.kind || (/\bdjango\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "django"
  : /\bfastapi\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "fastapi"
  : /\bflask\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "flask"
  : /\b(cad|stl|openscad|dxf|impresi[oó]n 3d|impresora 3d|imprimir en 3d|piezas? 3d|3d print\w*)\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "cad"
  : /^\W*(investigar|investigaci[oó]n|informe|documentaci[oó]n|research|report)\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "docs" : "static");
const fileUrl = (slug, path) => `/api/project/${encodeURIComponent(slug)}/file?path=${encodeURIComponent(path)}`;
const pillOf = (t) => (t.paused ? "paused" : t.prep ? "prep" : t.status);
/** Cómo se nombra el rol con que se dio de alta a cada agente. */
const AGENT_ROLE = { lead: T("Líder"), dev: T("Desarrollo"), security: T("Seguridad"), research: T("Investigación"), writer: T("Redacción"), vision: T("Visión"), custom: T("Especial") };
/** Agrupa las tareas en flujos: cada una que espera a otra de la lista va debajo de ella (si espera a varias, debajo
 *  de la que está más abajo en la cadena, para que no se repita). Devuelve [[{t, level, last}], …] en orden. */
function taskChains(list) {
  const byId = new Map(list.map((t) => [t.id, t]));
  const ups = (t) => (t.after || []).filter((id) => id !== t.id && byId.has(id));
  const memo = new Map();
  const depth = (t, seen = new Set()) => {
    if (memo.has(t.id)) return memo.get(t.id);
    if (seen.has(t.id)) return 0;                       // ciclo: lo corta
    seen.add(t.id);
    const ps = ups(t);
    const d = ps.length ? 1 + Math.max(...ps.map((id) => depth(byId.get(id), seen))) : 0;
    memo.set(t.id, d);
    return d;
  };
  const kids = new Map(), roots = [];
  for (const t of list) {
    const ps = ups(t);
    if (!ps.length) { roots.push(t); continue; }
    const up = ps.reduce((a, b) => (depth(byId.get(b)) > depth(byId.get(a)) ? b : a));
    if (!kids.has(up)) kids.set(up, []);
    kids.get(up).push(t);
  }
  const done = new Set(), groups = [];
  const walk = (t, level, last, out) => {
    if (done.has(t.id)) return;
    done.add(t.id);
    out.push({ t, level, last });
    const ks = kids.get(t.id) || [];
    ks.forEach((k, i) => walk(k, level + 1, i === ks.length - 1, out));
  };
  for (const t of [...roots, ...list]) {                 // las de un ciclo (sin raíz) salen sueltas al final
    if (done.has(t.id)) continue;
    const out = [];
    walk(t, 0, true, out);
    groups.push(out);
  }
  return groups;
}

/** Acciones de tarea que se muestran hechas al tocar (Hermes tarda unos segundos en confirmarlas). */
const OPTIMISTIC = {
  unblock: { msg: T("Desbloqueada: vuelve a la cola."), patch: () => ({ status: "ready", error: null }) },
  approve: { msg: T("Tarea aprobada."), patch: (now) => ({ status: "done", completed: now }) },
  changes: { msg: T("Se la devolviste con los cambios pedidos."), patch: () => ({ status: "ready" }) },
  pause: { msg: T("Pausada."), patch: () => ({ paused: true }) },
  resume: { msg: T("Reanudada: vuelve a la cola."), patch: () => ({ paused: false, status: "ready" }) },
  comment: { msg: T("Comentario agregado."), patch: null },
};
// Nombres cortos de lo que hace el agente (en vivo)
const LIVE_TOOLS = { read_file: T("Lee"), write_file: T("Escribe"), patch: T("Edita"), search_files: T("Busca"), terminal: "Terminal",
  execute_code: T("Código"), browser_exec: T("Navegador"), web_extract: "Web", web_search: T("Busca en la web"),
  kanban_show: T("Tablero"), kanban_complete: T("Termina"), kanban_comment: T("Comenta"), kanban_block: T("Se bloquea"), todo_list: T("Tareas") };
const OC_TOOLS = { bash: "Terminal", read: T("Lee"), write: T("Escribe"), edit: T("Edita"), grep: T("Busca"), glob: T("Busca"), list: T("Carpeta"),
  todowrite: "Plan", webfetch: "Web", task: T("Subtarea") };
const ROLE_HINT = {
  dueno: T("todo: ajustes, modelos, agentes y cuentas"),
  lider: T("rumbo de los proyectos, reuniones, aprobar trabajo y asignar tareas"),
  dev: T("hablar con el agente principal, pedir tareas, comentar y ver proyectos"),
  observador: T("solo mirar"),
};
const OC_GROUPS = [["local", T("Local (esta red)")], ["opencode", T("Gratis de OpenCode")]];

const ICON = {
  wave: '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>',
  server: '<rect x="3" y="4" width="18" height="6" rx="1"/><rect x="3" y="14" width="18" height="6" rx="1"/><path d="M7 7h.01M7 17h.01"/>',
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  link: '<path d="M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.7-5.7l-1.2 1.2M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.7 5.7l1.2-1.2"/>',
  home: '<path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z"/>',
  folder: '<path d="M3 6h7l2 2h9v11H3z"/>',
  tasks: '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2"/>',
  people: '<circle cx="9" cy="8" r="3.2"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="17" cy="9" r="2.6"/><path d="M15.5 14.2A5 5 0 0 1 21 19"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  chevron: '<path d="M9 5l7 7-7 7"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  computers: '<rect x="2.5" y="8" width="13" height="9" rx="1"/><path d="M6.5 8V4.5h15v9h-6"/><path d="M9 17v3M6 20.5h6"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  sliders: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  more: '<circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/>',
  chev: '<path d="M9 6l6 6-6 6"/>',
  play: '<path d="M8 5l11 7-11 7z"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  reload: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/>',
  ext: '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v6H4V6h6"/>',
  power: '<path d="M12 3v9"/><path d="M6.3 7.3a8 8 0 1 0 11.4 0"/>',
  upload: '<path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v4h16v-4"/>',
  box: '<path d="M3 7h18v4H3z"/><path d="M5 11v9h14v-9M10 15h4"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1"/>',
  file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/>',
  dir: '<path d="M3 6h7l2 2h9v11H3z"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  sound: '<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M16.5 8.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12"/>',
  mute: '<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M17 9l5 6M22 9l-5 6"/>',
};
const svg = (name, cls = "") => `<svg class="tv-i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICON[name]}</svg>`;

/** Crea un elemento: h("div.clase.otra", {atributos, on: {click}}, hijos…). */
function h(sel, attrs, ...kids) {
  const [tag, ...cls] = sel.split(".");
  const n = document.createElement(tag || "div");
  if (cls.length) n.className = cls.join(" ");
  if (attrs && (typeof attrs !== "object" || attrs instanceof Node || Array.isArray(attrs))) { kids.unshift(attrs); attrs = null; }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) n.addEventListener(ev, fn);
    else if (k === "html") n.innerHTML = v;
    else if (k in n && k !== "list" && k !== "form") n[k] = v;
    else n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) n.append(k instanceof Node ? k : String(k));
  return n;
}

/** Identidad estable de un desplegable entre redibujos: su título sin los números (que cambian) y el de sus padres. */
function foldKey(d) {
  const own = (el) => (el.dataset.fold || el.querySelector(":scope > summary")?.textContent || "").replace(/[\d.,/·]+/g, "#").trim();
  const path = [];
  for (let el = d; el; el = el.parentElement?.closest("details")) path.unshift(own(el));
  return path.join(" › ");
}

/** 65536 → "64K" */
function kib(n) { return n == null ? "–" : n >= 1024 ? `${Math.round(n / 1024)}K` : String(n); }

function ago(ts) {
  if (!ts) return "";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return T("recién");
  if (s < 3600) return T`hace ${Math.round(s / 60)} min`;
  if (s < 86400) return T`hace ${Math.round(s / 3600)} h`;
  if (s < 7 * 86400) return T`hace ${Math.round(s / 86400)} d`;
  return new Date(ts * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "short" });
}
const dur = (s) => s == null ? "" : s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
const when = (t) => WORKING.has(t.status) ? T`desde ${ago(t.started)}` : t.status === "done" ? ago(t.completed) : ago(t.started || t.created);

function hue(id) {
  let x = 0;
  for (const ch of id || "") x = (x * 31 + ch.charCodeAt(0)) % 360;
  return 60 + (x % 240);
}
const creator = (c) => ({ hmi: T("vos"), user: T("vos"), usuario: T("vos"), default: mainName(), principal: mainName(), reunion: T("una reunión (aprobada por vos)"), "reunion-auto": T("una reunión automática") })[c] || c;
const display = (p) => p.main ? (p.name || mainName()) : p.id[0].toUpperCase() + p.id.slice(1);

export class TeamView {
  /** deps: { send, toast, onTalk(agentId), onClose() } */
  constructor(root, deps) {
    this.root = root;
    this.d = deps;
    this.data = null;
    this.oc = null;
    this.powers = new Map();         // agente → {data, error, asked}: poderes (skills y herramientas), bajo pedido
    this.ctx = null;                 // memoria de trabajo por modelo + estadísticas (Ajustes del equipo)
    this.ctxDraft = new Map();       // slider movido y todavía sin soltar
    this.requests = [];
    this.tab = "home";
    this.stack = [];                 // pantallas apiladas sobre la pestaña: {kind, id, …}
    this.tasks = new Map();          // detalle de tareas (bajo pedido)
    this.optim = new Map();          // id → {patch, comment, draft, ok}: cambios mostrados antes de que Hermes los confirme
    this.projects = new Map();       // detalle de proyectos
    this.filter = { status: "active", agent: "" };
    this.projectTab = new Map();     // pestaña elegida en cada proyecto
    this.drafts = new Map();         // texto escrito (sobrevive a los refrescos)
    this.scroll = new Map();
    this.previews = new Map();       // slug → {url, version, at}
    this.trees = new Map();          // `${slug}:${path}` → items
    this.files = new Map();          // `${slug}:${path}@${version}` → file
    this.diffs = new Map();          // `${slug}:${hash}` → diff
    this.codePath = new Map();       // carpeta abierta en el visor de cada proyecto
    this.mdRaw = false;              // archivos .md: ver el texto en vez del formateado
    this.logs = new Map();           // slug → texto de logs de la app
    this.pendingRender = false;
    this.timer = 0;
    this._build();
  }

  get isOpen() { return !this.root.hidden; }

  // ------------------------------------------------------------ armazón
  _build() {
    this.head = h("header.tv-head");
    this.body = h("main.tv-body");
    this.bar = h("div.tv-bar");
    this.tabs = h("nav.tv-tabs", { "aria-label": T("Secciones del equipo") },
      [["home", T("Equipo"), "computers"], ["projects", T("Proyectos"), "folder"], ["tasks", T("Tareas"), "tasks"], ["settings", T("Ajustes"), "sliders"]]
        .map(([id, label, icon]) => h("button.tv-tab", { type: "button", "data-tab": id, html: `${svg(icon)}<span>${label}</span><b class="tv-tab__n" hidden></b>`,
          on: { click: () => this.go(id) } })));
    this.root.append(this.head, this.body, this.bar, this.tabs);
    // Dentro de la app: la barra de navegación general reemplaza a las pestañas propias.
    if (this.d.embedded) this.root.classList.add("tv--embedded");
    this.root.addEventListener("focusout", () => setTimeout(() => { if (this.pendingRender && !this._typing()) this.render(); }, 60));
    this.root.addEventListener("keydown", (e) => { if (e.key === "Escape") this.back(); });
  }

  open(tab) {
    this.root.hidden = false;
    document.body.classList.add("team-open");
    if (tab) { this.tab = tab; this.stack = []; }
    this.d.send({ type: "team" });
    this.d.send({ type: "opencode" });
    if (this.tab === "settings") this.d.send({ type: "team_context" });     // memoria y estadísticas al día
    clearInterval(this.timer);
    this.timer = setInterval(() => this.isOpen && this.d.send({ type: "team" }), 8000);
    this.render();
  }

  close() {
    if (this._watching) { this.d.send({ type: "team_watch", on: false }); this._watching = null; }
    this._saveScroll();
    this._lastKey = null;
    this.root.hidden = true;
    document.body.classList.remove("team-open");
    clearInterval(this.timer);
    this.d.onClose?.();
  }

  go(tab) {
    this._saveScroll();
    if (this.tab === tab && !this.stack.length) { this.body.scrollTo({ top: 0, behavior: "smooth" }); return; }
    this.tab = tab;
    this.stack = [];
    if (tab === "settings") { this.d.send({ type: "opencode" }); this.d.send({ type: "team_context" }); }
    if (tab === "settings" && this.page === "voices") { this._voxAsked = true; this.d.send({ type: "voices" }); }
    this.render(true);
  }

  push(screen) {
    this._saveScroll();
    this.delConfirm = null;
    this.reassign = null;
    this.stack.push(screen);
    if (screen.kind === "task") this.d.send({ type: "team_task_detail", id: screen.id });
    if (screen.kind === "project") this.d.send({ type: "team_project_detail", slug: screen.id });
    if (screen.kind === "preview") this.d.send({ type: "preview_open", slug: screen.id, version: screen.version || "" });
    if (screen.kind === "file") this.d.send({ type: "project_file", slug: screen.id, path: screen.path, version: screen.version || "" });
    if (screen.kind === "diff") this.d.send({ type: "project_diff", slug: screen.id, hash: screen.hash });
    if (screen.kind === "logs") this.d.send({ type: "preview_logs", slug: screen.id });
    this.render(true);
  }

  back() {
    this.delConfirm = null;
    this.reassign = null;
    if (!this.stack.length) return this.d.embedded ? this.d.onRootBack?.() : this.close();
    if (this.screen.kind === "preview") this._frame = null;
    this.stack.pop();
    this.render();
  }

  get screen() { return this.stack[this.stack.length - 1] || { kind: this.tab }; }
  _key() { const s = this.screen; return `${s.kind}:${s.id || ""}`; }
  _saveScroll() { this.scroll.set(this._key(), this.body.scrollTop); }
  _typing() {
    const a = document.activeElement;
    return this.root.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName);
  }

  // ------------------------------------------------------------ datos del servidor
  update(m) {
    this.data = m;
    // si se está mirando una tarea o un proyecto, pedir su detalle actualizado
    const s = this.screen;
    // ya vino el estado real: lo optimista se va (la tarea a la vista, cuando llegue su detalle nuevo)
    for (const [id, o] of this.optim) {
      if (!o.ok || (this.isOpen && s.kind === "task" && s.id === id)) continue;
      this.optim.delete(id);
      this.tasks.delete(id);
    }
    if (this.isOpen && s.kind === "task") this.d.send({ type: "team_task_detail", id: s.id });
    if (this.isOpen && s.kind === "project") this.d.send({ type: "team_project_detail", slug: s.id });
    this._soft();
  }
  setRequests(items) { this.requests = (items || []).filter((r) => r.status === "pending"); this._soft(); }
  setOpenCode(m) { this.oc = m; if (this.screen.kind === "settings") this._soft(); }
  setContext(m) {
    if (m.error) { this.d.toast?.(T`No se pudo: ${m.error}`); this.ctxDraft.clear(); }
    else { this.ctx = m; this.ctxDraft.clear(); if (m.message) this.d.toast?.(m.message); }
    if (this.screen.kind === "settings") this._soft();
  }
  setUsers(m) {
    const st = this.acct, here = this.screen.kind === "account", did = st?.busy;
    if (st) st.busy = false;
    if (m.error) {                                   // lo escrito queda: se corrige y se vuelve a intentar
      if (st && here) { st.error = T`No se pudo: ${m.error}.`; this.render(); this.body.scrollTop = 0; } else this.d.toast?.(T`No se pudo: ${m.error}`);
      return;
    }
    this.accounts = m;
    if (m.message) this.d.toast?.(m.message);
    if (here && did) {
      if (["user_add", "user_remove", "user_password", "me_password"].includes(did)) { this.acct = null; this.stack.pop(); }
      else Object.assign(st, { label: "", revoke: null, error: "" });
      this.render();
      return;
    }
    if (here || this.screen.kind === "settings") this._soft();
  }

  setNodes(m) {
    this.nodesBusy = false;
    if (m.error) { this.d.toast?.(T`No se pudo: ${m.error}`); }
    else {
      this.nodes = m.nodes || [];
      this.nodesCap = m.capacity || this.nodesCap;
      if (m.restart) this.restartPending = true;
      if (m.message) { this.d.toast?.(m.message); this.nodeForm = null; this.nodeEdit = null; }
    }
    if (this.screen.kind === "settings" || this.screen.kind === "agent") this._soft();
  }
  setPowers(m) {
    const st = this.powers.get(m.agent) || {};
    if (m.error) { st.error = m.error; st.pending = null; this.d.toast?.(T`No se pudo: ${m.error}`); }
    else {
      // la primera respuesta llega sin medir las herramientas: no pisar una medición que ya teníamos
      const measured = m.powers.start.tools != null || !st.data;
      if (measured) st.data = m.powers;
      st.error = null; st.pending = null;
      if (m.message) this.d.toast?.(m.message);
    }
    this.powers.set(m.agent, st);
    if (["agent", "powers"].includes(this.screen.kind) && this.screen.id === m.agent) this._soft();
  }
  setTask(id, t) { if (t) this.tasks.set(id, t); if (t && this.optim.get(id)?.ok) this.optim.delete(id); if (this.screen.kind === "task" && this.screen.id === id) this._soft(); }
  setProject(slug, p) { if (p) this.projects.set(slug, p); if (this.screen.kind === "project" && this.screen.id === slug) this._soft(); }

  /** Respuestas de vista previa y visor de código. */
  onProjectMsg(m) {
    if (m.error) this.d.toast(m.error, 6000);
    const p = this.projects.get(m.slug);
    if (m.preview && p) p.preview = m.preview;
    if (m.log != null) this.logs.set(m.slug, m.log);
    if (m.type === "preview_open" && m.url) {
      const ext = this.pendingExternal;
      if (ext && ext.slug === m.slug) {            // "Navegador": el pase va a la pestaña nueva, no al marco
        this.pendingExternal = null;
        if (ext.w && !ext.w.closed) ext.w.location.href = m.url; else window.open(m.url, "_blank", "noopener");
        return;
      }
      this.previews.set(m.slug, { url: m.url, at: Date.now() });
    }
    if (m.type === "preview_start") {
      this.starting = false;
      if (m.url && !m.error) { this.previews.set(m.slug, { url: m.url, at: Date.now() }); this.d.toast(T("La app está prendida.")); }
    }
    if (m.type === "preview_stop") this.d.toast(T("La app se apagó."));
    if (m.type === "project_tree" && m.items) this.trees.set(`${m.slug}:${m.path}`, m.items);
    if (m.type === "project_file" && m.file) this.files.set(`${m.slug}:${m.file.path}@${m.version || ""}`, m.file);
    if (m.type === "project_diff" && m.diff) this.diffs.set(`${m.slug}:${m.diff.hash}`, m.diff);
    this._soft();
  }

  /** Un agente terminó algo en un proyecto: si se está mirando su vista previa, recargarla. */
  onTeamEvent(m) {
    const s = this.screen;
    if (this.isOpen && s.kind === "preview" && s.id === m.project && !s.version && m.commit) {
      this.d.toast(T`Hay cambios nuevos en ${this.projectName(m.project)}: recargo la vista.`, 3500);
      this.d.send({ type: "preview_open", slug: s.id, version: "" });
    }
  }

  ocTested(m) {
    this.ocResult = m;
    this.ocTesting = null;
    if (this.screen.kind === "settings") this._soft();
  }

  /** Resultado de una acción (team_done). Devuelve true si no hace falta avisar (ya se mostró al tocar). */
  done(m) {
    const o = m.action === "team_task" && m.id ? this.optim.get(m.id) : null;
    if (o && !o.ok) {
      if (m.ok) {                                    // se queda hasta que llegue el equipo actualizado
        o.ok = true;
        if (m.message && m.message !== o.msg && /OpenCode/.test(m.message)) this.d.toast?.(m.message);   // p. ej. revisión previa
        return true;
      }
      this.optim.delete(m.id);                       // falló: vuelve como estaba, con el texto escrito
      if (o.draft && !this.drafts.get(`task:${m.id}`)) this.drafts.set(`task:${m.id}`, o.draft);
      this.d.send({ type: "team_task_detail", id: m.id });
      this._soft();
      return false;
    }
    this.busy = false;
    this.engineBusy = false;
    this.roleAsk = null;
    if (m.action === "opencode_account_add") this.accBusy = false;
    if (m.ok) {
      const s = this.screen;
      if (s.kind === "form") {
        this.drafts.delete(`form:${s.form}`);
        this.stack.pop();
      }
      if (s.kind === "task" && m.action === "team_task") this.drafts.delete(`task:${s.id}`);
      if (s.kind === "task" && m.action === "team_task" && this.reassign === s.id) this.d.send({ type: "team_task_detail", id: s.id });
      if (s.kind === "task" && m.action === "team_task" && this.deleting === s.id) {
        this.tasks.delete(s.id);
        if (this.data) this.data.tasks = this.allTasks.filter((t) => t.id !== s.id);
        this.stack.pop();
      }
      if (s.kind === "agent" && m.action === "team_delete") this.stack.pop();
      if (m.action === "team_project_action" && s.kind === "project") {
        this.prjConfirm = null;
        if (m.message.startsWith("Proyecto eliminado")) { this.projects.delete(s.id); this.stack.pop(); }
        else this.d.send({ type: "team_project_detail", slug: s.id });
      }
    }
    if (m.action === "team_project_action") this.prjBusy = null;
    this.deleting = null;
    this.delConfirm = null;
    this.reassign = null;
    this.qDelete = false;
    this.render();
  }

  _soft() { if (!this.isOpen) return; if (this._typing()) { this.pendingRender = true; return; } this.render(); }

  // ------------------------------------------------------------ helpers de datos
  get people() { return this.data?.profiles || []; }
  get subagents() { return this.people.filter((p) => !p.main); }
  get allTasks() {
    const list = this.data?.tasks || [];
    if (!this.optim.size) return list;
    return list.map((t) => { const o = this.optim.get(t.id); return o?.patch ? { ...t, ...o.patch } : t; });
  }
  person(id) { return this.people.find((p) => p.id === id); }
  /** A quiénes se le puede pasar una tarea: subagentes con el mismo motor y, si es de un proyecto, de su equipo. */
  reassignTargets(t) {
    const cur = this.person(t.assignee);
    const inPrj = t.project ? new Set(this.crew(t.project)) : null;
    return this.subagents.filter((a) => a.id !== t.assignee && (!cur || !cur.engine || !a.engine || a.engine === cur.engine)
      && (!inPrj || inPrj.has(a.id)));
  }
  /** Quiénes trabajan en el proyecto (ids), según lo último que se sabe. */
  crew(slug) {
    const p = this.projects.get(slug) || (this.data?.projects || []).find((x) => x.slug === slug);
    return p?.members || this.subagents.map((a) => a.id);
  }
  /** Sumar o sacar a un subagente del proyecto: se ve al instante y el servidor lo confirma. */
  toggleMember(slug, id) {
    const cur = new Set(this.crew(slug));
    const add = !cur.has(id);
    add ? cur.add(id) : cur.delete(id);
    const list = [...cur].sort();
    for (const p of [this.projects.get(slug), (this.data?.projects || []).find((x) => x.slug === slug)]) if (p) p.members = list;
    this.d.send({ type: "team_project_action", slug, action: "members", agent: id, add });
    this.render();
  }
  projectName(slug) { return (this.data?.projects || []).find((p) => p.slug === slug)?.name || slug; }
  /** Lo que espera una decisión: en el Equipo, las solicitudes (altas, bajas, rumbo); en Tareas, las tareas. */
  attention() { return this.requests.length; }
  waiting() { return this.allTasks.filter((t) => needsYou(t)).length; }

  // ------------------------------------------------------------ dibujo
  render(fresh = false) {
    if (!this.isOpen) return;
    this.pendingRender = false;
    const s = this.screen;
    const root = !this.stack.length;
    this.root.dataset.root = root ? "1" : "";
    this.tabs.querySelectorAll(".tv-tab").forEach((b) => b.setAttribute("aria-current", String(b.dataset.tab === this.tab)));
    const nAtt = this.attention(), nAct = this.allTasks.filter((t) => ACTIVE.has(t.status)).length;
    this._badge("home", nAtt);
    this._badge("tasks", nAct);
    this.d.onCounts?.({ attention: nAtt, active: nAct, waiting: this.waiting() });
    if (this.d.embedded && this._shownTab !== this.tab) { this._shownTab = this.tab; this.d.onTab?.(this.tab); }
    if (s.kind !== "file" && this._piece) { this._piece.stop?.(); this._piece = null; }     // el 3D ocupa memoria
    const fn = {
      home: () => this.vHome(), projects: () => this.vProjects(), tasks: () => this.vTasks(), agents: () => this.vHome(),
      project: () => this.vProject(s), task: () => this.vTask(s), preview: () => this.vPreview(s),
      file: () => this.vFile(s), diff: () => this.vDiff(s), logs: () => this.vLogs(s), agent: () => this.vAgent(s), settings: () => this.vSettings(),
      powers: () => this.vPowers(s), doc: () => this.vDoc(s), account: () => this.vAccount(), voice: () => this.vVoice(s),
      form: () => this.vForm(s), live: () => this.vLive(s), meeting: () => this.vMeeting(s),
    }[s.kind];
    const out = fn ? fn() : { title: T("Equipo"), body: [] };
    // misma pantalla redibujada (sondeo cada 8 s, detalle que llega…): quedarse donde estaba el scroll
    const key = this._key(), same = !fresh && key === this._lastKey;
    const keepY = this.body.scrollTop;
    const typed = same ? new Map([...this.body.querySelectorAll("[data-keep]")].map((el) => [el.dataset.keep, el.value])) : null;
    const keepX = same ? [...this.body.querySelectorAll(".tv-code, .tv-md pre, .tv-md table")].map((el) => el.scrollLeft) : [];
    this._lastKey = key;
    this._head(out.title, out.sub, out.action);
    if (!(out.keep && this.body.contains([out.body].flat()[0]))) {
      // lo desplegado sigue desplegado al redibujar (antes, el sondeo de cada 8 s lo cerraba)
      const opened = same ? new Set([...this.body.querySelectorAll("details[open]")].map(foldKey)) : null;
      this.body.replaceChildren(...[out.body].flat().filter(Boolean));
      if (typed?.size) this.body.querySelectorAll("[data-keep]").forEach((el) => { if (typed.has(el.dataset.keep)) el.value = typed.get(el.dataset.keep); });
      if (opened?.size) this.body.querySelectorAll("details").forEach((d) => { if (opened.has(foldKey(d))) d.open = true; });
      this.bar.replaceChildren(...[out.bar || []].flat().filter(Boolean));
    }
    this.root.dataset.bar = out.bar ? "1" : "";
    this.root.dataset.full = out.full === true ? "frame" : out.full || "";
    this.root.querySelectorAll("textarea").forEach((t) => t.value && grow(t));
    // el filtro elegido siempre a la vista (las filas de chips se desplazan de costado)
    this.body.querySelectorAll(".tv-filter, .tv-seg").forEach((row) => {
      const on = row.querySelector('[aria-pressed="true"], [aria-selected="true"]');
      if (on && (on.offsetLeft + on.offsetWidth > row.scrollLeft + row.clientWidth || on.offsetLeft < row.scrollLeft)) row.scrollLeft = on.offsetLeft - 16;
    });
    const liveStick = (s.kind === "live" && this._liveStick) || (s.kind === "meeting" && this._mtStick && this.meetingActive() && this._mt.tab === "log");
    this._mtStick = false;
    if (!same) this._tabKey = "";
    if (same && this._tabKey === key && !liveStick) this._holdTab(keepY);
    else this.body.scrollTop = liveStick ? this.body.scrollHeight : fresh ? 0 : same ? keepY : this.scroll.get(key) || 0;
    this._syncWatch();
    applyNeeds(this.root);
    if (keepX.length) this.body.querySelectorAll(".tv-code, .tv-md pre, .tv-md table").forEach((el, i) => { if (keepX[i]) el.scrollLeft = keepX[i]; });
  }

  /** Cambió la pestaña de adentro de la pantalla: la barra de pestañas queda donde estaba, sin saltar arriba. */
  renderTab(bar = ".tv-seg") {
    this._tabBar = bar;
    this._tabKey = this._key();
    this._tabMoved = true;
    this.render();
  }

  /** Deja el scroll en `y`. Si lo nuevo es más corto (o todavía está cargando), agrega el aire que falta abajo. */
  _holdTab(y) {
    const b = this.body;
    b.querySelector(".tv-hold")?.remove();
    if (this._tabMoved) {                    // con la barra pegada arriba, lo nuevo se ve desde su comienzo
      this._tabMoved = false;
      const bar = b.querySelector(this._tabBar);
      b.scrollTop = 0;
      if (bar) {
        const stuck = (parseFloat(getComputedStyle(bar).top) || 0) + parseFloat(getComputedStyle(b).paddingTop);     // a qué altura se pega
        y = Math.min(y, Math.max(0, Math.ceil(bar.getBoundingClientRect().top - b.getBoundingClientRect().top - stuck)));
      }
    }
    // se mide dónde termina lo escrito: si no llena la pantalla, scrollHeight no lo dice
    const hold = h("div.tv-hold", { "aria-hidden": "true" });
    b.append(hold);
    const end = hold.getBoundingClientRect().top - b.getBoundingClientRect().top + b.scrollTop + parseFloat(getComputedStyle(b).paddingBottom);
    const lack = Math.ceil(y + b.clientHeight - end);
    if (lack > 0) hold.style.height = `${lack}px`; else hold.remove();
    b.scrollTop = y;
  }

  _badge(tab, n) {
    const b = this.tabs.querySelector(`[data-tab="${tab}"] .tv-tab__n`);
    b.hidden = !n;
    b.textContent = n > 9 ? "9+" : String(n);
  }

  _head(title, sub, action) {
    const root = !this.stack.length;
    // En la app, la portada de cada sección no tiene "cerrar": se sale con la barra de navegación.
    // Ajustes del equipo se abre desde Más: ahí sí hay flecha para volver.
    const left = this.d.embedded && root && this.tab !== "settings" ? h("span.tv-icon.tv-icon--ghost")
      : h("button.tv-icon", { type: "button", "aria-label": root && !this.d.embedded ? T("Cerrar el equipo") : T("Volver"),
        html: svg(root && !this.d.embedded ? "close" : "back"), on: { click: () => this.back() } });
    const mid = h("div.tv-head__mid", h("h2.tv-head__title", title), sub ? h("p.tv-head__sub", sub) : null);
    const right = action || h("span.tv-icon.tv-icon--ghost");   // Ajustes vive en la barra de abajo
    this.head.replaceChildren(left, mid, right);
  }

  // ------------------------------------------------------------ piezas
  avatar(p, size = "") {
    const id = p?.id || "?";
    const a = h(`span.tv-av${size ? `.tv-av--${size}` : ""}${p?.main ? ".is-main" : ""}`, { "aria-hidden": "true" },
      p?.main ? "★" : (id[0] || "?").toUpperCase());
    if (!p?.main) a.style.setProperty("--h", hue(id));
    return a;
  }
  pill(status) {
    const [label, tone] = STATUS[status] || [status, "muted"];
    return h(`span.tv-pill.tv-pill--${tone}`, label);
  }
  section(label, ...kids) { return h("section.tv-sec", h("h3.tv-label", label), ...kids); }
  empty(text, action) { return h("div.tv-empty", h("p", text), action || null); }
  /** "Detener" con confirmación de dos toques: bloquea la tarea y termina al agente. */
  stopBtn(taskId, reason = () => "") {
    return this.btn(h("span", { html: T`${svg("stop")} Detener` }), "tv-btn--danger", (e) => {
      const b = e.currentTarget;
      if (!b.classList.contains("is-confirm")) {
        b.classList.add("is-confirm");
        b.textContent = T("¿Detener? Tocá de nuevo");
        setTimeout(() => { if (b.isConnected && !this.busy) this.render(); }, 4000);
        return;
      }
      if (this.busy) return;
      this.busy = true;
      b.disabled = true;
      b.textContent = T("Deteniendo…");
      this.d.send({ type: "team_task", id: taskId, action: "stop", text: reason() });
    }, { disabled: this.busy, needs: "team_task:stop" });
  }

  /** Botón de agregar de la cabecera (arriba a la derecha). */
  addBtn(label, on, needs = "") {
    if (needs && !can(...needs.split(":"))) return null;
    return h("button.tv-hbtn", { type: "button", "aria-label": label, title: label, on: { click: on } },
      h("span", { html: svg("plus") }), h("span.tv-hbtn__txt", label));
  }

  /** Listas largas: muestra de a `step` y agrega "Mostrar más". `key` recuerda cuántas se ven en esa lista. */
  paged(list, key, step, row) {
    this.shown ??= new Map();
    const n = this.shown.get(key) || step;
    const out = [h("div.tv-list", list.slice(0, n).map(row))];
    if (list.length > n) {
      const more = Math.min(step, list.length - n);
      out.push(this.btn(h("span", T`Mostrar ${more} más`, h("small", T`· ${list.length - n} sin mostrar`)), "tv-btn--sm tv-morebtn",
        () => { this.shown.set(key, n + step); this.render(); }));
    }
    return h("div.tv-paged", out);
  }

  /** `attrs.needs`: "tipo" o "tipo:acción" del mensaje que manda; si el rol no lo puede mandar, no hay botón. */
  btn(label, cls, on, { needs, ...attrs } = {}) {
    if (needs && !can(...needs.split(":"))) return null;
    return h(`button.tv-btn${cls ? `.${cls.split(" ").join(".")}` : ""}`, { type: "button", ...attrs, on: { click: on } }, label);
  }

  taskRow(t, { showAgent = true, showProject = true, nested = false } = {}) {
    const p = this.person(t.assignee);
    const deps = nested ? [t.waits > 1 ? T`↑ espera a esta y ${t.waits - 1} más` : T("↑ espera a la de arriba")]
      : [t.waits ? T`⛓ espera ${t.waits === 1 ? T("a otra tarea") : T`a ${t.waits} tareas`}` : null,
        t.needed ? `⛓ ${t.needed === 1 ? T("otra la espera") : T`${t.needed} la esperan`}` : null];
    const meta = [showAgent ? display(p || { id: t.assignee || "?" }) : null, showProject && t.project ? this.projectName(t.project) : null, when(t), ...deps]
      .filter(Boolean).join(" · ");
    return h(`button.tv-row.tv-row--${(STATUS[t.status] || [])[1] || "muted"}`, { type: "button", on: { click: () => this.push({ kind: "task", id: t.id }) } },
      showAgent ? this.avatar(p || { id: t.assignee }, "sm") : null,
      h("span.tv-row__main", h("span.tv-row__title", t.title), h("span.tv-row__meta", meta)),
      this.pill(pillOf(t)));
  }

  /** Un flujo: la tarea de arriba y, debajo y con sangría, las que la esperan (con una línea que las une). */
  chainBlock(group, opts = {}) {
    if (group.length === 1) return this.taskRow(group[0].t, opts);
    return h("div.tv-chain", { role: "group", "aria-label": T`Flujo de ${group.length} tareas` },
      group.map(({ t, level, last }) => h(`div.tv-chain__item${level ? ".is-nested" : ""}${last ? ".is-last" : ""}`,
        { style: `--lvl:${Math.min(level, 3)}` }, this.taskRow(t, { ...opts, nested: level > 0 }))));
  }

  requestCard(r) {
    const card = h(`div.tv-card.tv-req.tv-req--${r.kind}`,
      h("p.tv-req__title", `${mainName()} pide: ${r.label}`),
      r.description ? h("p.tv-req__desc", r.description) : null,
      r.task_title ? h("p.tv-req__desc", T`Primera tarea: «${r.task_title}»`) : null,
      r.kind === "baja" ? h("p.tv-req__desc", T("Antes de borrar se guarda una copia 30 días en la papelera del equipo.")) : null,
      r.kind === "rumbo" ? [h("p.tv-req__desc", T`Porque: ${r.motivo}`),
        ...[["objetivo", T("Objetivo")], ["prioridades", T("Prioridades ahora")], ["fuera", T("Fuera de alcance")], ["terminado", T("Terminado cuando")]]
          .filter(([key]) => ((r.before || {})[key] || "") !== ((r.after || {})[key] || ""))
          .map(([key, label]) => h("div.team-req__diff", h("b", label), r.before?.[key] ? h("p.is-old", r.before[key]) : null, h("p.is-new", r.after?.[key] || T("(vacío)"))))] : null);
    if (!can("team_request")) { card.append(h("p.tv-hint", T("Lo decide un Líder o un Dueño."))); return card; }
    const act = h("div.tv-actions");
    const go = (approve, b) => { act.querySelectorAll("button").forEach((x) => (x.disabled = true)); b.textContent = approve ? T("Aprobando…") : T("Rechazando…"); this.d.send({ type: "team_request", id: r.id, approve }); };
    const yes = this.btn(r.kind === "alta" ? T("Aprobar alta") : r.kind === "rumbo" ? T("Cambiar el rumbo") : T("Aprobar baja"), r.kind === "baja" ? "tv-btn--danger" : "tv-btn--primary", () => go(true, yes));
    const no = this.btn(T("Rechazar"), "", () => go(false, no));
    act.append(yes, no);
    card.append(act);
    return card;
  }

  // ------------------------------------------------------------ Equipo (portada)
  vHome() {
    if (!this.data) return { title: T("Equipo"), body: this.empty(T("Consultando al equipo…")) };
    if (!this.nodes && !this._nodesAsked && can("nodes")) { this._nodesAsked = true; this.d.send({ type: "nodes" }); }
    const att = this.requests.map((r) => this.requestCard(r));
    const queued = (id) => this.allTasks.filter((t) => t.assignee === id && ["ready", "todo", "scheduled"].includes(t.status)).length;
    const trash = this.data.trash || [];
    const working = this.people.filter((p) => p.current).length;
    return {
      title: T("Equipo"),
      sub: `${this.subagents.length} ${this.subagents.length === 1 ? T("agente") : T("agentes")}${working ? T` · ${working} trabajando` : ""}`
        + (this.nodesCap?.total ? T` · hasta ${this.nodesCap.total} a la vez` : ""),
      body: [
        att.length ? this.section(T`Para aprobar · ${att.length}`, h("div.tv-list", att)) : null,
        this.subagents.length && can("meeting_start") ? this.meetingCard() : null,
        (() => {      // los que siguen con Hermes + OpenCode: ofrecer pasarlos todos de una
          const old = this.subagents.filter((p) => p.engine !== "opencode");
          if (!old.length || !can("team_engine")) return null;
          return h("div.tv-card.tv-engcard",
            h("p", h("b", T`${old.length} ${old.length === 1 ? T("agente sigue") : T("agentes siguen")} con Hermes + OpenCode`), ` (${old.map(display).join(", ")}).`),
            h("p.tv-hint", T("Con OpenCode directo programan ellos mismos y la HMI verifica cada tarea con pruebas: más rápido y se traban menos. Nombre, rol, voz y tareas no cambian; se puede volver atrás en la ficha de cada uno.")),
            this.btn(this.engineBusy ? T("Pasando…") : T("Pasar todos a OpenCode directo"), "tv-btn--sm tv-btn--primary", () => {
              this.engineBusy = true; this.d.send({ type: "team_engine", agent: "*", engine: "opencode" }); this.render();
            }, { disabled: !!this.engineBusy }));
        })(),
        h("div.tv-list", this.people.map((p) => this.agentRow(p, queued(p.id)))),
        trash.length ? this.section(T("Papelera del equipo"), h("div.tv-list", trash.map((it) => h("div.tv-row.tv-row--static",
          h("span.tv-row__main", h("span.tv-row__title", it.name), h("span.tv-row__meta", T`dado de baja ${ago(it.ts)}${it.workspace ? T(" · con su carpeta") : ""}`)),
          h("span.tv-actions.tv-actions--row",
            this.btn(T("Restaurar"), "tv-btn--sm", (e) => { e.currentTarget.disabled = true; this.d.send({ type: "team_restore", id: it.id }); }, { needs: "team_restore" }),
            this.btn(T("Eliminar"), "tv-btn--sm tv-btn--danger", (e) => {
              const b = e.currentTarget;
              // dos toques: no tiene vuelta atrás
              if (!b.classList.contains("is-confirm")) { b.classList.add("is-confirm"); b.textContent = T("¿Seguro? Tocá de nuevo"); setTimeout(() => this.render(), 4000); return; }
              b.disabled = true; b.textContent = T("Eliminando…"); this.d.send({ type: "team_purge", id: it.id });
            }, { needs: "team_purge" })))))) : null,
      ],
      // "Nueva tarea" vive en la pestaña Tareas; acá solo sumar agentes
      action: this.addBtn(T("Nuevo agente"), () => this.form("agent"), "team_create"),
    };
  }

  /** Un agente en una fila: quién es, su rol y qué está haciendo. `still`: arriba de su ficha (el nombre ya está en la cabecera). */
  agentRow(p, queued, { still = false } = {}) {
    const role = AGENT_ROLE[p.class] || AGENT_ROLE.custom;
    const inMeeting = this.meetingActive?.() && (this._mt?.data?.people || []).some((x) => x.id === p.id);
    const [state, text] = inMeeting ? ["talk", T("En la reunión")]
      : p.current ? ["work", p.current.title]
        : p.waiting ? ["alert", T`${p.waiting} ${p.waiting === 1 ? T("espera") : T("esperan")} tu decisión`]
          : queued ? ["wait", T`${queued} en cola`]
            : p.main ? ["ready", T("Coordina al equipo")]
              : ["idle", p.last ? T`Libre · terminó ${ago(p.last.at)}` : T("Libre")];
    const kids = [this.avatar(p, still ? "lg" : "md"),
      h("span.ag__main",
        h("span.ag__top", h("b", still ? role : display(p)), still ? null : h("small", role)),
        h("span.ag__state", h("i.ag__dot", { "aria-hidden": "true" }), h("span", state === "work" ? h("em", T("Trabajando · ")) : null, text))),
      still ? null : h("span.tv-chev", { html: svg("chev") }),
      state === "work" ? h("span.ag__scan", { "aria-hidden": "true" }) : null];
    return still ? h(`div.ag.ag--still.is-${state}`, { role: "group", "aria-label": `${display(p)}, ${role}` }, ...kids)
      : h(`button.ag.is-${state}`, { type: "button", on: { click: () => this.push({ kind: "agent", id: p.id }) } }, ...kids);
  }

  /** Un proyecto en una fila: tocar abre la ficha; "Abrir" va directo a la vista previa. */
  projectRow(p) {
    const st = this.projectStats(p.slug);
    const meta = [st.working ? T("trabajando") : null, st.active ? `${st.active} ${st.active === 1 ? T("activa") : T("activas")}` : null, T`cambio ${ago(p.updated)}`]
      .filter(Boolean).join(" · ");
    const row = h(`div.tv-prow${st.working ? ".is-working" : ""}`,
      h("button.tv-prow__main", { type: "button", on: { click: () => this.push({ kind: "project", id: p.slug }) } },
        h("span.tv-prow__name", p.name), h("span.tv-row__meta", meta)),
      p.preview ? h("button.tv-prow__open", { type: "button", "aria-label": T`Abrir ${p.name}`, on: { click: () => this.openPreview(p) } },
        h("span", { html: svg(p.preview === "server" ? "power" : "eye") }), p.preview === "server" ? "App" : T("Abrir")) : null);
    return row;
  }

  /** "Abrir" desde una lista: los estáticos se abren; las apps con servidor van a su ficha (prender/apagar). */
  openPreview(p) {
    if (p.preview === "static") this.push({ kind: "preview", id: p.slug });
    else this.push({ kind: "project", id: p.slug });
  }

  // ------------------------------------------------------------ Proyectos
  projectTasks(slug) {
    const hist = new Set([...((this.projects.get(slug) || {}).history || []), ...(((this.data?.projects || []).find((p) => p.slug === slug) || {}).history || [])]
      .map((c) => c.task).filter(Boolean));
    return this.allTasks.filter((t) => t.project === slug || hist.has(t.id));
  }

  projectStats(slug) {
    const mine = this.projectTasks(slug);
    return { active: mine.filter((t) => ACTIVE.has(t.status)).length, done: mine.filter((t) => t.status === "done").length,
      working: mine.some((t) => WORKING.has(t.status)) };
  }

  vProjects() {
    if (!this.data) return { title: T("Proyectos"), body: this.empty(T("Consultando al equipo…")) };
    const all = this.data?.projects || [];
    const archived = all.filter((p) => p.archived);
    const show = this.projArchived ? archived : all.filter((p) => !p.archived);
    const seg = h("div.tv-seg", { role: "tablist" }, [[false, T`Activos ${all.length - archived.length}`], [true, T`Archivados${archived.length ? ` ${archived.length}` : ""}`]]
      .map(([val, label]) => h("button", { type: "button", role: "tab", "aria-selected": String(!!this.projArchived === val),
        on: { click: () => { this.projArchived = val; this.renderTab(); } } }, label)));
    const row = (p) => {
      const st = this.projectStats(p.slug);
      const meta = [st.active ? `${st.active} ${st.active === 1 ? T("activa") : T("activas")}` : null, `${st.done} ${st.done === 1 ? T("hecha") : T("hechas")}`, ago(p.updated)]
        .filter(Boolean).join(" · ");
      return h(`div.tv-prj${st.working ? ".is-working" : ""}`,
        h("button.tv-prj__tap", { type: "button", on: { click: () => this.push({ kind: "project", id: p.slug }) } },
          h("span.tv-prj__top", h("span.tv-prj__name", p.name), st.working ? h("span.tv-chip.tv-chip--run", T("trabajando"))
            : p.finished ? h("span.tv-chip.tv-chip--done", T("terminado")) : null,
            p.remote ? h("span.tv-prj__git", { title: T("Tiene repositorio remoto"), html: svg("upload") }) : null),
          p.description ? h("span.tv-prj__desc", p.description) : null,
          h("span.tv-prj__meta", meta)),
        p.preview ? h("button.tv-prj__open", { type: "button", title: p.preview === "server" ? T("Abrir la app") : T("Vista previa"), "aria-label": T`Abrir ${p.name}`,
          html: svg(p.preview === "server" ? "power" : "eye"), on: { click: () => this.openPreview(p) } }) : null);
    };
    return {
      title: T("Proyectos"), sub: all.length ? T`${all.length} en ~/equipo/proyectos` : null,
      body: [
        all.length ? seg : null,
        all.length && !this.projArchived ? this.btn(h("span", { html: T`${svg("folder")} Importar uno que ya existe` }), "tv-btn--wide", () => this.openImport(), { needs: "import_clone" }) : null,
        show.length ? h("div.tv-list.tv-prjs", show.map(row))
          : all.length ? this.empty(this.projArchived ? T("No hay proyectos archivados. Se archivan desde Ajustes de cada proyecto.") : T("Todos los proyectos están archivados."))
          : this.empty(T("Todavía no hay proyectos. Un proyecto es una carpeta con git donde trabajan todas sus tareas."),
            h("div.tv-actions",
              this.btn(h("span", { html: T`${svg("plus")} Crear el primero` }), "tv-btn--add", () => this.form("project"), { needs: "team_project" }),
              this.btn(h("span", { html: T`${svg("folder")} Importar uno que ya existe` }), "", () => this.openImport(), { needs: "import_clone" }))),
      ],
      action: all.length ? this.addBtn(T("Nuevo proyecto"), () => this.form("project"), "team_project") : null,
    };
  }

  // ------------------------------------------------------------ Importar un proyecto que ya existe
  openImport() {
    this.imp = { mode: can("import_folder") ? "folder" : "clone" };
    this.d.send({ type: "import_options" });
    if (can("import_folder")) this.d.send({ type: "import_browse", path: "" });
    this.drafts.set("form:import", { name: "", objective: "", members: [], url: "", token: "", env: "", withEnv: true, learn: true });
    this.push({ kind: "form", form: "import" });
  }

  onImport(m) {
    const imp = (this.imp ??= { mode: "clone" });
    if (m.type === "import_options") { imp.root = m.root; imp.cloud = m.cloud || []; if (!m.root && imp.mode === "folder" && !imp.dirs) imp.noRoot = true; }
    if (m.type === "import_browse") { imp.dirs = m; imp.found = null; imp.loading = false; }
    if (m.type === "import_inspect") {
      imp.found = m;
      imp.loading = false;
      const st = this.drafts.get("form:import");
      if (st) st.name = m.name;
    }
    if (m.type === "import_key") { imp.key = m; imp.loading = false; }
    if (m.type === "import_done") {
      imp.loading = false;
      if (!m.ok) {
        if (m.step === "import_browse" && !imp.dirs) imp.noRoot = m.message;      // sin carpeta configurada: lo dice la pantalla
        else this.d.toast(m.message, 7000);
        imp.busy = false;
      } else {
        const r = m.report || {};
        const left = [r.keys?.length ? T`no copié ${r.keys.length === 1 ? T("una clave privada") : T`${r.keys.length} claves privadas`} (${r.keys.slice(0, 3).join(", ")})` : "",
          r.skipped?.length ? T`${r.skipped.length} ${r.skipped.length === 1 ? T("elemento quedó") : T("elementos quedaron")} afuera (${r.skipped.slice(0, 3).join(", ")})` : "",
          r.big?.length ? T`${r.big.length} ${r.big.length === 1 ? T("archivo pesado está") : T("archivos pesados están")} en la copia pero no en git` : "", ...(r.warnings || [])].filter(Boolean);
        this.d.toast(m.message + (left.length ? T` Ojo: ${left.join("; ")}.` : ""), left.length ? 12000 : 7000);
        this.drafts.delete("form:import");
        this.imp = null;
        if (this.screen.kind === "form" && this.screen.form === "import") { this.stack.pop(); this.push({ kind: "project", id: m.slug }); return; }
      }
    }
    if (this.screen.kind === "form" && this.screen.form === "import") this.render();
  }

  vImport(st) {
    const imp = (this.imp ??= { mode: "clone" });
    const redraw = () => { this.drafts.set("form:import", st); this.render(); };
    const field = (label, ctl, hint) => h("label.tv-field", h("span.tv-field__label", label), ctl, hint ? h("p.tv-hint", hint) : null);
    const ask = (msg) => { imp.loading = true; this.d.send(msg); this.render(); };
    const folder = imp.mode === "folder";
    const seg = can("import_folder") ? h("div.tv-seg", { role: "tablist" }, [["folder", T("Carpeta de esta máquina")], ["clone", T("Repositorio Git")]].map(([id, label]) =>
      h("button", { type: "button", role: "tab", "aria-selected": String(imp.mode === id), disabled: !!imp.busy, on: { click: () => { imp.mode = id; this.drafts.set("form:import", st); this.renderTab(); } } }, label))) : null;
    const out = [seg];
    let ready = false;
    if (folder) {
      const d = imp.dirs, f = imp.found;
      if (imp.noRoot || (!d && imp.root === "")) {
        out.push(this.section(T("Falta elegir de dónde"),
          h("p.tv-hint", T("La app corre aislada y no ve tus carpetas. Elegí cuál puede leer (solo leer; los agentes no la ven) corriendo esto una vez en la máquina de la HMI, en su carpeta:")),
          h("pre.tv-code", h("code", "./hmictl importar-desde ~/codigos")),
          h("p.tv-hint", T("Después volvé a esta pantalla. Si el proyecto está en GitHub o similar, también podés usar «Repositorio Git»."))));
      } else if (f) {
        ready = true;
        const facts = [f.tech.join(", ") || T("Tecnología por reconocer"),
          f.git ? T`${f.commits} ${f.commits === 1 ? "commit" : "commits"} · rama ${f.branch || T("suelta")}` : T("Sin git: se le crea a la copia")];
        out.push(this.section(T("Proyecto"), h("div.tv-card.tv-imp",
          h("b", f.name), h("p.tv-mono.tv-imp__path", f.path), h("p.tv-hint", facts.join(" · ")),
          f.pending ? h("p.tv-hint", T`Tenés ${f.pending} ${f.pending === 1 ? T("cambio") : T("cambios")} sin guardar en git: también se ${f.pending === 1 ? T("copia") : T("copian")}, en un commit aparte.`) : null,
          f.preview ? null : h("p.tv-hint", T("La vista previa automática no reconoce este tipo de proyecto. Las tareas funcionan igual.")),
          f.warnings.map((w) => h("p.tv-hint.tv-hint--err", w)),
          h("div.tv-actions", this.btn(T("Elegir otra carpeta"), "", () => { imp.found = null; redraw(); }, { disabled: !!imp.busy })))));
        if (f.env.length) out.push(h("label.tv-check", h("input", { type: "checkbox", checked: st.withEnv, on: { change: (e) => { st.withEnv = e.target.checked; redraw(); } } }),
          T` Copiar ${f.env.join(", ")}`), h("p.tv-hint", T("Los agentes lo necesitan para arrancar la app, y lo pueden leer. Nunca va a git. Que sea el de desarrollo, sin claves de producción.")));
      } else if (d) {
        out.push(this.section(T("Elegí la carpeta"),
          h("p.tv-mono.tv-imp__path", d.path),
          h("div.tv-list", d.parent ? h("button.tv-card.tv-imp__dir", { type: "button", disabled: !!imp.loading, on: { click: () => ask({ type: "import_browse", path: d.parent }) } }, h("span", T("↑ Subir un nivel"))) : null,
            d.dirs.map((x) => h("div.tv-imp__row",
              h("button.tv-card.tv-imp__dir", { type: "button", disabled: !!imp.loading,
                on: { click: () => ask({ type: x.git || x.tech.length ? "import_inspect" : "import_browse", path: x.path }) } },
              h("b", x.name), h("small", [x.tech.join(", "), x.git ? "git" : ""].filter(Boolean).join(" · ") || T("carpeta"))),
              x.git || x.tech.length ? this.btn(T("Abrir"), "tv-btn--sm", () => ask({ type: "import_browse", path: x.path }), { disabled: !!imp.loading, "aria-label": T`Ver qué hay en ${x.name}` }) : null))),
          d.dirs.length ? null : h("p.tv-hint", T("No hay carpetas acá.")),
          d.parent ? this.btn(T("Importar esta carpeta"), "tv-btn--wide", () => ask({ type: "import_inspect", path: d.path }), { disabled: !!imp.loading }) : null));
      } else out.push(this.empty(T("Buscando carpetas…")));
    } else {
      const u = (st.url || "").trim(), ssh = !!u && !/^https:/i.test(u);
      ready = !!u;
      const url = h("input.tv-input", { type: "text", value: st.url, placeholder: "https://github.com/usuario/repo.git · git@…", autocapitalize: "off", autocomplete: "off", spellcheck: "false",
        on: { input: (e) => { st.url = e.target.value; imp.key = null; }, change: redraw } });
      out.push(field(T("Dirección del repositorio"), url));
      if (ssh) {
        const k = imp.key;
        out.push(this.section(T("Acceso"),
          h("p.tv-hint", T("Con una dirección ssh hace falta una clave solo para este proyecto. Se carga en el repositorio (Deploy keys) antes de importar; con permiso de escritura si querés que el equipo suba su rama.")),
          k ? [(() => { const t = h("textarea.tv-input.tv-key", { readonly: true, rows: 3, spellcheck: "false" }); t.value = k.key; return t; })(),
            this.btn(T("Copiar clave"), "", async (e) => { const b = e.currentTarget; try { await navigator.clipboard.writeText(k.key); b.textContent = T("¡Copiada!"); } catch { this.d.toast(T("Seleccionala y copiala a mano.")); } })]
            : this.btn(imp.loading ? T("Generando…") : T("Generar la clave"), "tv-btn--wide", () => ask({ type: "import_key", url: u, name: st.name }), { disabled: !!imp.loading })));
      } else if (u) {
        const tok = h("input.tv-input", { type: "password", value: st.token, placeholder: T("solo si es privado"), autocomplete: "off", spellcheck: "false", on: { input: (e) => { st.token = e.target.value; } } });
        out.push(field(T("Token de acceso (opcional)"), tok, T("Con permiso sobre este repositorio nada más. Queda guardado en el servidor y no se vuelve a mostrar.")));
      }
      const env = h("textarea.tv-input.tv-mono", { rows: 3, value: st.env, spellcheck: "false", placeholder: "SECRET_KEY=…\nDEBUG=1", on: { input: (e) => { st.env = e.target.value; grow(e.target); } } });
      out.push(h("details.tv-more", { open: !!st.env }, h("summary", T("Variables de entorno (.env)")),
        h("p.tv-hint", T("El .env no viene al clonar. Si la app lo necesita, pegá el de desarrollo, sin claves de producción: los agentes lo pueden leer. Nunca va a git.")), env));
    }
    if (ready) {
      const cloud = (st.members || []).filter((a) => (imp.cloud || []).includes(a));
      out.push(
        field(T("Nombre"), h("input.tv-input", { value: st.name, maxLength: 80, placeholder: folder ? "" : T("el del repositorio"), autocomplete: "off", on: { input: (e) => { st.name = e.target.value; imp.key = null; } } })),
        field(T("¿Qué querés lograr con él? (opcional)"), h("textarea.tv-input", { rows: 3, maxLength: 1000, value: st.objective, placeholder: T("Ej.: terminar los pagos en cuotas y ordenar los tests."), on: { input: (e) => { st.objective = e.target.value; grow(e.target); } } }),
          T`Es el rumbo que leen los agentes. Si lo dejás vacío, ${mainName()} te lo pregunta.`),
        h("div.tv-field", h("span.tv-field__label", T("¿Quiénes trabajan en él?")), h("div.tv-crew", this.subagents.map((a) => {
          const on = st.members.includes(a.id);
          return h("button.tv-fchip", { type: "button", "aria-pressed": String(on), on: { click: () => { st.members = on ? st.members.filter((x) => x !== a.id) : [...st.members, a.id]; redraw(); } } }, this.avatar(a, "sm"), display(a));
        })), cloud.length ? h("p.tv-hint.tv-hint--err", T`${cloud.map((a) => display(this.person(a) || { id: a })).join(", ")} ${cloud.length === 1 ? T("programa") : T("programan")} con un modelo de internet: el código que lean sale de tu red.`) : null,
          st.members.length && st.members.every((a) => ["security", "research", "review", "vision"].includes(this.person(a)?.class))
            ? h("p.tv-hint.tv-hint--err", T("Ninguno de los elegidos programa: sumá a alguien que lo haga para el reconocimiento y los cambios.")) : null),
        h("label.tv-check", h("input", { type: "checkbox", checked: st.learn, on: { change: (e) => { st.learn = e.target.checked; } } }), T(" Que un agente lo conozca primero")),
        h("p.tv-hint", T("Recorre el proyecto sin cambiar el código y anota cómo está armado, cómo se prueba y qué convenciones usa, para todo el equipo.")),
        this.section(T("Cómo se trabaja"),
          h("ul.tv-imp__how", h("li", folder ? T("Tu carpeta no se toca: el equipo trabaja en una copia.") : T("Tu repositorio no cambia hasta que vos subas algo.")),
            h("li", T("Trabajan en la rama "), h("b", "hmi"), T(", con un commit por tarea. Tu rama principal queda como está.")),
            h("li", T("Lo de la HMI (notas, guía) no entra a tu git.")))));
    }
    return { title: T("Importar proyecto"), body: out.flat(), action: this.helpBtn("equipo", "20-importar-un-proyecto-que-ya-existe"),
      bar: ready ? this.btn(imp.busy ? T("Importando… (puede tardar unos minutos)") : h("span", { html: T`${svg("folder")} Importar proyecto` }), "tv-btn--add tv-btn--wide", () => {
        if (this.subagents.length && !st.members.length) return this.d.toast(T("Elegí quiénes trabajan en el proyecto."));
        imp.busy = true;
        this.d.send({ type: folder ? "import_folder" : "import_clone", path: imp.found?.path, url: st.url.trim(), name: st.name, objective: st.objective,
          members: st.members, learn: st.learn, ...(folder ? { env: st.withEnv } : { token: /^https:/i.test(st.url.trim()) ? st.token.trim() : "", env: st.env }) });
        this.render();
      }, { disabled: !!imp.busy }) : null };
  }

  /** Ajustes → Código de un importado: de dónde salió, cómo vuelve el trabajo y su .env. */
  importedSection(slug, p, busy, act) {
    const i = p.imported, fromDir = i.from === "carpeta";
    const cmd = fromDir ? (i.git ? `cd "${i.source}" && git pull --no-rebase "${i.path}" ${i.work}` : `git clone -b ${i.work} "${i.path}" "${i.source}-equipo"`) : "";
    const ekey = `env:${slug}`;
    const env = h("textarea.tv-input.tv-mono", { rows: 3, value: this.drafts.get(ekey) || "", spellcheck: "false", placeholder: "SECRET_KEY=…", on: { input: (e) => { this.drafts.set(ekey, e.target.value); grow(e.target); } } });
    return [this.section(T("Proyecto importado"),
      h("p.tv-hint", T`Salió de ${i.source}. El equipo trabaja en la rama ${i.work}; ${i.base} es tuya y no se toca.`),
      h("h4.tv-sublabel", T("Llevarte el trabajo del equipo")),
      cmd ? [h("p.tv-hint", i.git ? T("En la máquina de la HMI, parado en la rama donde lo querés (si tenés cambios sin guardar, guardalos antes en git):") : T("Tu carpeta no usa git. Esto te deja una copia con el trabajo del equipo al lado:")),
        h("pre.tv-code", h("code", cmd))]
        : h("p.tv-hint", T`Con «Subir ahora» se sube la rama ${i.work} a tu repositorio. Ahí la revisás y la integrás con un pull request.`),
      fromDir && !i.git ? null : [h("h4.tv-sublabel", T`Traer lo nuevo de ${i.base}`),
        h("p.tv-hint", T`Suma a la rama del equipo lo que hayas guardado en ${i.base}. Si algo choca, no toca nada y te dice qué archivos.`),
        this.btn(busy === "import_sync" ? T("Trayendo…") : T`Traer lo nuevo de ${i.base}`, "", () => act("import_sync"), { disabled: !!busy })]),
    this.section(T("Variables de entorno"),
      h("p.tv-hint", i.env.length ? T`La copia tiene ${i.env.join(", ")}. No va a git ni se muestra acá.` : T("La copia no tiene .env.")),
      h("details.tv-more", h("summary", i.env.includes(".env") ? T("Reemplazar el .env") : T("Cargar un .env")), env,
        this.btn(busy === "import_env" ? T("Guardando…") : T("Guardar"), "tv-btn--primary", () => { const text = env.value; if (!text.trim()) return this.d.toast(T("Pegá el contenido del .env.")); this.drafts.delete(ekey); act("import_env", { text }); }, { disabled: !!busy })))];
  }

  /** Ajustes de un proyecto: repositorio remoto, archivar y eliminar. */
  projectSettings(slug, p) {
    if (!this.projects.has(slug)) return this.empty(T("Cargando…"));
    const repo = p.repo || {};
    const key = `repo:${slug}`;
    const draft = this.drafts.get(key) ?? { url: repo.url || "", autopush: !!repo.autopush };
    const busy = this.prjBusy;
    const act = (action, extra = {}) => { this.prjBusy = action; this.d.send({ type: "team_project_action", slug, action, ...extra }); this.render(); };
    // Qué tipo de dirección escribió (sin guardar todavía): decide qué acceso hace falta.
    const classify = (u) => {
      u = (u || "").trim().toLowerCase();
      if (!u) return { type: "", service: "" };
      const type = /^(\/|~\/|file:\/\/)/.test(u) ? "local" : u.startsWith("https://") ? "https" : "ssh";
      const service = ["github", "gitlab", "bitbucket", "codeberg"].find((x) => u.includes(x)) || (/gitea|forgejo/.test(u) ? "gitea" : type === "local" ? "local" : "otro");
      return { type, service };
    };
    const typed = classify(draft.url);
    const url = h("input.tv-input.tv-repo-url", { type: "text", value: draft.url, placeholder: "git@github.com:usuario/repo.git · https://… · ~/git/repo.git",
      autocapitalize: "off", autocomplete: "off", spellcheck: "false",
      on: { input: (e) => {
        const before = classify(this.drafts.get(key)?.url ?? draft.url);
        this.drafts.set(key, { ...draft, url: e.target.value });
        const now = classify(e.target.value);
        const savedNow = e.target.value.trim() === (repo.url || "");
        if (now.type !== before.type || now.service !== before.service || savedNow !== this._repoSaved) {
          this._repoSaved = savedNow;
          this.render();
          const i = this.body.querySelector(".tv-repo-url");
          i?.focus(); i?.setSelectionRange(i.value.length, i.value.length);
        }
      } } });
    this._repoSaved = draft.url.trim() === (repo.url || "");
    const auto = h("input", { type: "checkbox", checked: draft.autopush, on: { change: (e) => { this.drafts.set(key, { ...draft, url: url.value, autopush: e.target.checked }); this.render(); } } });
    const changed = draft.url.trim() !== (repo.url || "") || draft.autopush !== !!repo.autopush;
    const where = { github: "GitHub", gitlab: "GitLab", gitea: "Gitea / Forgejo", codeberg: "Codeberg", bitbucket: "Bitbucket", local: T("un repositorio de esta máquina"), otro: T("tu servidor git") };
    const step = (n, title, ...kids) => h("div.tv-step", h("p.tv-step__title", h("b", String(n)), title), ...kids);
    const status = repo.url ? h("p.tv-hint", T`Guardado: se sube a ${where[repo.service] || "ese repositorio"}, rama ${repo.branch}${repo.pushed ? T` · última subida ${ago(repo.pushed)}` : T(" · todavía no se subió")}.`) : null;
    const access = typed.type === "local" ? h("p.tv-hint", T("Es una carpeta de esta máquina: no hace falta clave (si no existe, se crea el repositorio al guardar)."))
      : !typed.type ? h("p.tv-hint", T("Cuando escribas la dirección, acá te dice qué hace falta: con una dirección ssh (git@…) una clave del proyecto; con https, un token."))
      : this.repoAccess(slug, { ...repo, url: draft.url.trim(), service: typed.service, kind: typed.type }, busy, act);
    const repoSec = this.section(T("Repositorio Git"),
      h("p.tv-hint", T("Dónde se sube el código del proyecto: GitHub, GitLab, Gitea u otro servidor, o una carpeta de esta máquina.")),
      step(1, T("Dirección del repositorio"), url, status, repo.push_error ? h("p.tv-hint.tv-hint--err", T`Último intento: ${repo.push_error}`) : null),
      step(2, T`Acceso${typed.service && typed.type !== "local" ? T` en ${where[typed.service]}` : ""}`, access),
      step(3, T("Guardar y probar"),
        h("label.tv-check", auto, T(" Subir solo cuando termina cada tarea")),
        h("div.tv-actions",
          changed ? this.btn(busy === "remote" ? T("Guardando…") : T("Guardar"), "tv-btn--primary", () => { this.drafts.delete(key); act("remote", { url: url.value, autopush: auto.checked }); }, { disabled: !!busy || !draft.url.trim() && !repo.url }) : null,
          repo.url && !changed ? this.btn(busy === "test" ? T("Probando…") : T("Probar conexión"), "", () => act("test"), { disabled: !!busy }) : null,
          repo.url && !changed ? this.btn(h("span", { html: `${svg("upload")} ${busy === "push" ? T("Subiendo…") : T("Subir ahora")}` }), "tv-btn--primary", () => act("push"), { disabled: !!busy }) : null),
        changed && repo.url ? h("p.tv-hint", T("Guardá los cambios para probar o subir.")) : null));
    // Sincronización con el remoto y ramas
    const g = p.git || {};
    const syncSec = repo.url ? this.section(T("Sincronización"),
      h("p.tv-hint", !g.upstream ? T`Rama ${g.branch || "main"}: el remoto todavía no la tiene (se crea al subir).`
        : T`Rama ${g.branch}: ${g.ahead ? T`${g.ahead} cambio${g.ahead === 1 ? "" : "s"} para subir` : T("nada para subir")} · `
          + `${g.behind ? T`${g.behind} para traer` : T("nada para traer")}${g.fetched ? T` (revisado ${ago(g.fetched)})` : ""}.`),
      g.dirty?.length ? h("p.tv-hint", T`Hay ${g.dirty.length} archivo${g.dirty.length === 1 ? "" : "s"} sin guardar (una tarea trabajando o cambios a mano).`) : null,
      h("div.tv-actions",
        this.btn(busy === "fetch" ? T("Revisando…") : T("Revisar el remoto"), "", () => act("fetch"), { disabled: !!busy }),
        this.btn(busy === "pull" ? T("Trayendo…") : T("Traer cambios"), g.behind ? "tv-btn--primary" : "", () => act("pull"), { disabled: !!busy || !g.behind })),
      h("p.tv-hint", T("Si lo de acá y lo del remoto chocan en un mismo archivo, no se toca nada y te dice cuáles."))) : null;
    const bkey = `branch:${slug}`;
    const bname = h("input.tv-input", { type: "text", placeholder: "nombre-de-la-rama", value: this.drafts.get(bkey) || "", autocapitalize: "off", spellcheck: "false",
      on: { input: (e) => this.drafts.set(bkey, e.target.value) } });
    const branchSec = this.section(T("Ramas"),
      h("label.tv-field", h("span.tv-field__label", T("El proyecto trabaja en")),
        h("select.tv-input", { disabled: !!busy, on: { change: (e) => { if (e.target.value !== g.branch) act("switch", { name: e.target.value }); } } },
          (g.branches || [g.branch || "main"]).map((b) => h("option", { value: b, selected: b === g.branch }, b)))),
      h("p.tv-hint", T("Las tareas nuevas trabajan en la rama elegida. Para cambiar, no tiene que haber ninguna tarea trabajando.")),
      h("div.tv-inline", bname, this.btn(busy === "branch" ? T("Creando…") : T("Crear rama"), "", () => {
        const name = bname.value.trim();
        if (!name) return this.d.toast(T("Poné el nombre de la rama."));
        this.drafts.delete(bkey);
        act("branch", { name });
      }, { disabled: !!busy })));
    // Flujo automático: revisar al terminar, corregir lo que pida la revisión, reintentar lo que se trabe.
    const fl = p.flow || {};
    const fkey = `flow:${slug}`;
    const fd = this.drafts.get(fkey) ?? { review: fl.review || "", fix: !!fl.fix, retry: !!fl.retry, rounds: fl.rounds || 2 };
    const setF = (patch) => { this.drafts.set(fkey, { ...fd, ...patch }); this.render(); };
    const reviewer = h("select.tv-input", { on: { change: (e) => setF({ review: e.target.value }) } },
      h("option", { value: "" }, T("Nadie (sin revisión)")),
      ...this.subagents.map((a) => h("option", { value: a.id, selected: fd.review === a.id }, display(a))));
    const fChanged = fd.review !== (fl.review || "") || fd.fix !== !!fl.fix || fd.retry !== !!fl.retry || Number(fd.rounds) !== (fl.rounds || 2);
    const chk = (on, label, patch, disabled = false) => h("label.tv-check", h("input", { type: "checkbox", checked: on, disabled,
      on: { change: (e) => setF(patch(e.target.checked)) } }), ` ${label}`);
    const flowSec = this.section(T("Flujo automático"),
      h("p.tv-hint", T("Que el equipo siga solo: cuando una tarea de este proyecto termina, otro agente la revisa; si pide cambios, ")
        + T("quien la hizo los corrige y se vuelve a revisar. Si una tarea se traba, se reintenta arreglando el error. Te avisa al final.")),
      h("label.tv-field", h("span.tv-field__label", T("Revisa cada tarea terminada")), reviewer),
      chk(fd.fix && !!fd.review, T("Si la revisión pide cambios, corregirlos solo"), (v) => ({ fix: v }), !fd.review),
      chk(fd.retry, T("Si una tarea se traba, reintentarla arreglando el error"), (v) => ({ retry: v })),
      h("label.tv-field", h("span.tv-field__label", T("Máximo de vueltas")),
        h("select.tv-input", { on: { change: (e) => setF({ rounds: Number(e.target.value) }) } },
          ...[1, 2, 3, 4, 5].map((n) => h("option", { value: n, selected: Number(fd.rounds) === n }, n === 1 ? "1 (solo revisar)" : String(n))))),
      fChanged ? h("div.tv-actions", this.btn(busy === "flow" ? T("Guardando…") : T("Guardar flujo"), "tv-btn--primary",
        () => { this.drafts.delete(fkey); act("flow", fd); }, { disabled: !!busy }),
        this.btn(T("Descartar"), "", () => { this.drafts.delete(fkey); this.render(); })) : null);
    const archived = !!p.archived;
    const archSec = this.section(archived ? T("Archivado") : T("Archivar"),
      h("p.tv-hint", archived ? T("Está en Archivados: no aparece entre los activos. Sus archivos siguen intactos.")
        : T("Lo saca de la lista de activos (para proyectos terminados o en pausa). No se borra nada.")),
      this.btn(h("span", { html: `${svg("box")} ${archived ? T("Volver a activos") : T("Archivar proyecto")}` }), "tv-btn--wide", () => act(archived ? "unarchive" : "archive"), { disabled: !!busy }));
    const confirm = this.prjConfirm === slug;
    const delSec = h("section.tv-sec.tv-danger", h("h3.tv-label", T("Zona peligrosa")),
      confirm ? [
        h("p", T`Se borra la carpeta ~/equipo/proyectos/${slug} entera: código, notas e historial de git. Sus tareas se archivan. No se puede deshacer${repo.url ? T(" (lo que ya se subió al repositorio remoto queda allá)") : ""}.`),
        h("div.tv-actions",
          this.btn(busy === "delete" ? T("Eliminando…") : T("Sí, eliminar para siempre"), "tv-btn--danger", () => act("delete"), { disabled: !!busy }),
          this.btn(T("Cancelar"), "", () => { this.prjConfirm = null; this.render(); }))]
        : this.btn(h("span", { html: T`${svg("trash")} Eliminar proyecto` }), "tv-btn--danger tv-btn--wide", () => { this.prjConfirm = slug; this.render(); }));
    // Cuatro bloques plegados, cada uno con su resumen en una línea: se abre solo lo que se va a tocar.
    const r = p.rumbo || {};
    const flowSum = fl.review ? T`revisa ${display(this.person(fl.review) || { id: fl.review })}` : T("sin revisión");
    const repoSum = repo.url ? T`${where[repo.service] || T("Repositorio")} · rama ${g.branch || "main"}${g.ahead ? T` · ${g.ahead} para subir` : ""}${g.behind ? T` · ${g.behind} para traer` : ""}`
      : T("Solo en esta máquina");
    const objetivo = (r.objetivo || p.description || T("Sin objetivo")).replace(/\s+/g, " ");
    return [
      h("p.tv-hint.pf-tip", T`Todo esto también se lo podés pedir a ${mainName()} charlando: «los límites ahora son…», «quiero reuniones de lunes a viernes a las 9».`),
      this.fold(slug, "rumbo", T("Rumbo"), `${r.fuera || r.terminado ? "" : T("Sin límites · ")}${objetivo.length > 70 ? objetivo.slice(0, 68) + "…" : objetivo}`,
        () => [this.rumboSection(slug, p)]),
      this.fold(slug, "meet", T("Reuniones automáticas"), this.meetSummary(slug), () => [this.autoMeetSection(slug, p)]),
      this.fold(slug, "team", T("Cómo trabaja el equipo"), flowSum, () => [flowSec]),
      this.fold(slug, "code", T("Código"), repoSum, () => p.imported ? [...this.importedSection(slug, p, busy, act), repoSec] : [repoSec, syncSec, branchSec]),
      this.fold(slug, "end", archived ? T("Archivado · eliminar") : T("Archivar o eliminar"), "", () => [archSec, delSec]),
    ];
  }

  /** Las reuniones automáticas del proyecto en una línea (las pide si todavía no llegaron). */
  meetSummary(slug, short = false) {
    const m = this._sched?.get(slug);
    if (!m) { if (this._schedAsked !== slug) { this._schedAsked = slug; this.d.send({ type: "meeting_schedule", slug }); } return short ? "…" : T("Cargando…"); }
    if (short) return !m.enabled ? T("apagadas") : m.state === "resting" ? T("en reposo") : T("activadas");
    if (!m.enabled) return T("Apagadas");
    const names = [T("lun"), T("mar"), T("mié"), T("jue"), T("vie"), T("sáb"), T("dom")];
    const days = m.days.length === 7 ? T("todos los días") : m.days.join() === "0,1,2,3,4" ? T("lun a vie") : m.days.map((d) => names.at(d)).join(", ");
    return `${m.mode === "libre" ? T("Cuando no haya trabajo") : `${days} · ${m.times.join(", ")}`}${m.state === "resting" ? T(" (en reposo)") : ""}`;
  }

  /** Va a Ajustes con las reuniones automáticas abiertas y a la vista. */
  openMeetSettings(slug) {
    (this.folds ??= new Set()).add(`${slug}:meet`);
    this.projectTab.set(slug, "settings");
    this.render();
    requestAnimationFrame(() => this.root.querySelector(".pf.is-open")?.scrollIntoView({ block: "start" }));
  }

  /** Bloque plegable de Ajustes: título + resumen; adentro, sus secciones (se arman solo si está abierto). */
  fold(slug, key, title, summary, content) {
    this.folds ??= new Set();
    const id = `${slug}:${key}`, open = this.folds.has(id);
    return h(`section.pf${open ? ".is-open" : ""}`,
      h("button.pf__head", { type: "button", "aria-expanded": String(open), on: { click: () => { open ? this.folds.delete(id) : this.folds.add(id); this.render(); } } },
        h("span.pf__main", h("span.pf__title", title), summary ? h("span.pf__sum", summary) : null),
        h("span.tv-chev", { html: svg("chev") })),
      open ? h("div.pf__body", ...content()) : null);
  }

  /** Credenciales del repositorio: clave SSH propia del proyecto (direcciones ssh) o token (https). */
  repoAccess(slug, repo, busy, act) {
    if (repo.kind === "local") return null;
    const https = repo.url.startsWith("https://");
    const where = {
      github: [T("En GitHub: el repositorio → Settings → Deploy keys → Add deploy key. Pegala y marcá «Allow write access»."),
        T("En GitHub: Settings → Developer settings → Fine-grained tokens → solo este repositorio, con permiso Contents: Read and write.")],
      gitlab: [T("En GitLab: el proyecto → Settings → Repository → Deploy keys. Pegala y marcá «Grant write permissions to this key»."),
        T("En GitLab: el proyecto → Settings → Access tokens, con rol Developer (o más) y permiso write_repository.")],
      gitea: [T("En Gitea / Forgejo: el repositorio → Configuración → Claves de despliegue → Añadir clave, con «Habilitar acceso de escritura»."),
        T("En Gitea / Forgejo: tu configuración → Aplicaciones → Generar token, con permiso de escritura en repositorios.")],
      codeberg: [T("En Codeberg: el repositorio → Settings → Deploy keys → Add key, con «Enable write access»."),
        T("En Codeberg: tu configuración → Applications → Generate token, con permiso de escritura en repositorios.")],
      bitbucket: [T("En Bitbucket las claves de un repositorio son solo de lectura: cargala en tu cuenta (Personal settings → SSH keys) o usá un token con una dirección https."),
        T("En Bitbucket: el repositorio → Repository settings → Access tokens, con permiso Repositories: Write.")],
      otro: [T("En tu servidor: agregala al archivo ~/.ssh/authorized_keys del usuario de git (o donde tu servicio cargue las claves de despliegue)."),
        T("Usá un token de tu servicio con permiso de escritura en el repositorio.")],
    }[repo.service] || [];
    if (https) {
      const tok = h("input.tv-input", { "data-keep": `token:${slug}`, type: "password", placeholder: repo.token ? "•••••••• (guardado)" : T("Pegá el token"), autocomplete: "off", spellcheck: "false" });
      return h("div.tv-access",
        h("p.tv-hint", repo.token ? T("Este proyecto sube con su token (guardado en el servidor, no se muestra).") : T("La dirección es https: para subir hace falta un token.")),
        where[1] ? h("p.tv-hint", where[1]) : null,
        tok,
        h("div.tv-actions",
          this.btn(busy === "token" ? T("Guardando…") : repo.token ? T("Reemplazar token") : T("Guardar token"), "tv-btn--primary",
            () => { const token = tok.value.trim(); if (token) { tok.value = ""; act("token", { token }); } }, { disabled: !!busy }),
          repo.token ? this.btn(T("Quitar token"), "", () => act("token", { token: "" }), { disabled: !!busy }) : null),
        h("p.tv-hint", T("¿Preferís sin token? Usá la dirección ssh del repositorio (git@…) y una clave del proyecto.")));
    }
    if (!repo.public_key) {
      return h("div.tv-access",
        h("p.tv-hint", T("Generá una clave solo para este proyecto: se carga en el repositorio y da acceso a ese repositorio nada más. La parte privada no sale de esta máquina.")),
        this.btn(busy === "key" ? T("Generando…") : T("Generar clave del proyecto"), "tv-btn--primary tv-btn--wide", () => act("key"), { disabled: !!busy }),
        h("p.tv-hint", T("Sin clave propia se usa la clave SSH general de esta máquina.")));
    }
    const pub = h("textarea.tv-input.tv-key", { readonly: true, rows: 3, spellcheck: "false" });
    pub.value = repo.public_key;
    const copy = async (e) => {
      const b = e.currentTarget;
      try { await navigator.clipboard.writeText(repo.public_key); }
      catch { pub.select(); document.execCommand?.("copy"); }
      b.textContent = T("¡Copiada!");
      setTimeout(() => { b.textContent = T("Copiar clave"); }, 2000);
    };
    return h("div.tv-access",
      h("p.tv-hint", T("Clave del proyecto (parte pública). Copiala y cargala en el repositorio con permiso de escritura:")),
      where[0] ? h("p.tv-hint.tv-hint--how", where[0]) : null,
      pub,
      h("div.tv-actions",
        this.btn(T("Copiar clave"), "tv-btn--primary", copy)),
      h("details.tv-more", h("summary", T("Cambiar o borrar la clave")),
        h("p.tv-hint", T("Generar otra invalida la anterior: hay que volver a cargarla en el repositorio.")),
        h("div.tv-actions",
          this.btn(T("Generar otra"), "", () => act("key"), { disabled: !!busy }),
          this.btn(T("Borrar clave"), "tv-btn--danger", () => act("key_delete"), { disabled: !!busy }))));
  }

  vProject(s) {
    const base = (this.data?.projects || []).find((p) => p.slug === s.id);
    const p = this.projects.get(s.id) || base;
    if (!p) return { title: T("Proyecto"), body: this.empty(T("Ese proyecto ya no existe.")) };
    let tab = this.projectTab.get(s.id) || "tasks";
    if (tab === "settings" && !can("team_project_action")) tab = "tasks";
    const mine = this.projectTasks(s.id);
    const st = this.projectStats(s.id);
    const seg = h("div.tv-seg", { role: "tablist" }, [["tasks", T`Tareas${mine.length ? ` ${mine.length}` : ""}`], ["notes", T("Notas")], ["code", T("Código")], ["history", T("Historial")], ["usage", T("Consumo")], ["settings", T("Ajustes")]]
      .filter(([id]) => id !== "settings" || can("team_project_action"))
      .map(([id, label]) => h("button", { type: "button", role: "tab", "aria-selected": String(tab === id), on: { click: () => { this.projectTab.set(s.id, id); this.renderTab(); } } }, label)));
    let content;
    if (tab === "tasks") {
      const act = mine.filter((t) => ACTIVE.has(t.status)), rest = mine.filter((t) => !ACTIVE.has(t.status));
      const stats = h("div.tv-stats",
        h("div", h("b", String(st.active)), h("small", T("activas"))),
        h("div", h("b", String(st.done)), h("small", T("hechas"))),
        h("div", h("b", String(base?.commits ?? "–")), h("small", T("cambios"))));
      content = mine.length ? [stats, act.length ? h("div.tv-list", taskChains(act).map((g) => this.chainBlock(g, { showProject: false }))) : null,
        rest.length ? this.section(T`Terminadas · ${rest.length}`, this.paged(rest, `proj:${s.id}`, 10, (t) => this.taskRow(t, { showProject: false }))) : null]
        : this.empty(T("Este proyecto todavía no tiene tareas."));
    } else if (tab === "notes") {
      content = !this.projects.has(s.id) ? this.empty(T("Cargando…"))
        : p.notes ? h("div.tv-md", { html: renderMarkdown(p.notes) }) : this.empty(T("Sin NOTAS.md todavía: cada agente lo completa al terminar una tarea."));
    } else if (tab === "usage") {
      content = this.usageBoard({ slug: s.id });
    } else if (tab === "code") {
      content = this.codeBrowser(s.id);
    } else if (tab === "settings") {
      content = this.projectSettings(s.id, p);
    } else {
      content = h("div.tv-list", (p.history || []).map((c) => {
        // "t_7ce5f465: Documentar decisiones (dev, hecha)" → título limpio; quién y el código del cambio, abajo
        const m = c.subject.match(/^(?:t_[0-9a-f]+:\s*)?(.*?)(?:\s*\(([\w-]+), [^)]*\))?$/) || [];
        const who = m[2] ? display(this.person(m[2]) || { id: m[2] }) : "";
        return h("button.tv-row.tv-row--commit", { type: "button", on: { click: () => this.push({ kind: "diff", id: s.id, hash: c.hash }) } },
          h("span.tv-row__main", h("span.tv-row__title", m[1] || c.subject),
            h("span.tv-row__meta", [who, ago(c.ts)].filter(Boolean).join(" · "), " · ", h("code.tv-hash", c.hash))),
          h("span.tv-chev", { html: svg("chev") }));
      }));
    }
    return {
      title: p.name, sub: `~/equipo/proyectos/${s.id}${p.archived ? T(" · archivado") : ""}`,
      body: [
        p.description ? h("p.tv-lead", p.description) : null,
        p.finished && !st.active ? h("div.tv-card.tv-finished",
          h("p", h("b", T("Terminado")), ` · ${p.finished.why || T("el equipo no ve nada más para hacer.")}`),
          h("p.tv-hint", T("No hay reuniones automáticas mientras esté terminado. Para seguir, pedile algo nuevo (una tarea o un cambio de rumbo) y se reabre solo.")),
          h("div.tv-actions", this.btn(T("Ver el balance"), "tv-btn--sm", () => { this.projectTab.set(s.id, "usage"); this.render(); }),
            this.btn(T("Reabrir"), "tv-btn--sm", () => this.d.send({ type: "team_project_action", slug: s.id, action: "reopen" }), { needs: "team_project_action" }))) : null,
        this.previewCard(s.id, p),
        this.subagents.length ? this.crewSection(s.id) : null,
        // en un renglón propio: suelto, en pantallas anchas se iba al borde de la ventana en vez de la columna
        this.subagents.length && !p.archived && can("meeting_start") ? h("div.mt-projrow", this.btn(h("span", { html: T`${svg("people")} Reunión sobre este proyecto` }), "tv-btn--sm mt-projbtn",
          () => { this._mtForm = null; this.push({ kind: "meeting", project: s.id, fresh: true }); }),
          can("team_project_action") ? this.btn(h("span", h("span", { html: svg("clock") }), T` Automáticas: ${this.meetSummary(s.id, true)}`), "tv-btn--sm mt-projbtn", () => this.openMeetSettings(s.id)) : null) : null,
        seg, h("div.tv-tabpanel", content),
      ],
      action: this.addBtn(T("Nueva tarea"), () => this.form("task", { project: s.id, lockProject: true }), "team_assign"),
    };
  }

  /** Equipo del proyecto: tocar una cara la suma o la saca. Solo ellos reciben sus tareas y van a sus reuniones. */
  crewSection(slug) {
    const crew = new Set(this.crew(slug));
    const busy = (id) => this.projectTasks(slug).some((t) => t.assignee === id && WORKING.has(t.status));
    return this.section(T`Equipo · ${crew.size}`,
      h("div.tv-crew", this.subagents.map((a) => h("button.tv-fchip", {
        type: "button", "aria-pressed": String(crew.has(a.id)), title: crew.has(a.id) ? T`Sacar a ${display(a)}` : T`Sumar a ${display(a)}`,
        disabled: !can("team_project_action"), on: { click: () => this.toggleMember(slug, a.id) },
      }, this.avatar(a, "sm"), display(a), busy(a.id) ? h("span.tv-crew__run", T("trabajando")) : null))),
      h("p.tv-hint", crew.size ? T("Tocá una cara para sumarla o sacarla. Solo el equipo recibe las tareas del proyecto y va a sus reuniones; ")
        + T("si sacás a alguien, termina lo que tenía empezado.") : T("No hay nadie: sumá a alguien para poder darle tareas.")));
  }

  // ------------------------------------------------------------ vista previa
  previewCard(slug, p) {
    const pv = p.preview;
    if (!pv) return null;
    if (!pv.kind && (p.kind === "docs" || p.kind === "cad")) return this.outputsCard(slug, p);
    const open = (version = "") => this.push({ kind: "preview", id: slug, version });
    if (pv.kind === "static") {
      return h("div.tv-card.tv-pv",
        h("div.tv-pv__head", h("span.tv-pv__dot.is-on"), h("b", T("Vista previa")), h("small", T("web estática"))),
        h("div.tv-actions.tv-actions--wide",
          this.btn(h("span", { html: T`${svg("eye")} Abrir` }), "tv-btn--primary", () => open()),
          this.btn(h("span", { html: T`${svg("ext")} Navegador` }), "", () => this.external(slug))));
    }
    if (pv.kind === "server") {
      const on = pv.running;
      return h(`div.tv-card.tv-pv${on ? ".is-on" : ""}`,
        h("div.tv-pv__head", h(`span.tv-pv__dot${on ? ".is-on" : ""}`), h("b", on ? T("App prendida") : T("App apagada")),
          h("small", on ? T`desde ${ago(pv.since)}` : pv.error || T("se prende cuando la necesites"))),
        h("p.tv-pv__cmd", h("code", pv.command)),
        h("div.tv-actions.tv-actions--wide",
          on ? this.btn(h("span", { html: T`${svg("eye")} Abrir` }), "tv-btn--primary", () => open())
            : this.btn(h("span", { html: `${svg("power")} ${this.starting ? T("Prendiendo…") : T("Prender")}` }), "tv-btn--primary",
              () => { this.starting = true; this.render(); this.d.send({ type: "preview_start", slug }); }, { disabled: this.starting }),
          on ? this.btn(h("span", { html: T`${svg("power")} Apagar` }), "tv-btn--danger", () => this.d.send({ type: "preview_stop", slug })) : null,
          this.btn("Logs", "", () => this.push({ kind: "logs", id: slug }))),
        h("p.tv-hint", T("Se apaga sola después de 30 minutos sin uso.")));
    }
    return h("div.tv-card.tv-card--quiet.tv-pv", h("p", T("Sin vista previa todavía.")),
      h("small", T("Si es una web estática, alcanza con un index.html en la raíz. Si tiene servidor (Flask, Node…), un hmi-preview.json con el comando.")));
  }

  external(slug, version = "") {
    // un pase nuevo para abrirlo afuera del HMI (pestaña del navegador)
    const w = window.open("about:blank", "_blank");
    this.pendingExternal = { slug, w };
    this.d.send({ type: "preview_open", slug, version });
  }

  vPreview(s) {
    const p = this.projects.get(s.id) || (this.data?.projects || []).find((x) => x.slug === s.id) || { name: s.id };
    const pv = this.previews.get(s.id);
    const hist = (this.projects.get(s.id)?.history || []);
    const isStatic = this.projects.get(s.id)?.preview?.kind !== "server";
    // el marco se reusa mientras la dirección no cambie: rehacerlo recargaría la app a cada refresco
    if (pv && this._frame?.url === pv.url && this._frame.slug === s.id) return { ...this._frameOut, keep: true };
    // Vista previa en otro puerto (instalación por IP): si el navegador no confía en el certificado de la HMI,
    // el marco queda en blanco sin decir nada. Se prueba antes y, si falla, se explica qué hacer.
    const trust = pv ? this.certTrust(pv.url) : true;
    if (pv && trust !== true) {
      const origin = new URL(pv.url).origin;
      return { title: p.name, sub: T("vista previa"), full: false, body: trust === null ? this.empty(T("Abriendo…")) : h("div.tv-card.tv-certcard",
        h("p", h("b", T("Tu navegador todavía no confía en el certificado de la HMI"))),
        h("p.tv-hint", T("Por eso no puede mostrar la app acá adentro. Instalá el certificado una vez en este dispositivo (sirve para la HMI y para todas las vistas previas) y tocá «Probar de nuevo».")),
        h("div.tv-actions.tv-actions--wide",
          this.btn(T("Instalar el certificado"), "tv-btn--primary", () => window.open("/ca.html", "_blank")),
          this.btn(T("Probar de nuevo"), "", () => { this._cert?.delete(origin); this.render(); })),
        h("p.tv-hint", T("¿Apurado? «Abrir igual» la abre en otra pestaña: el navegador avisa del certificado; aceptalo, volvé y probá de nuevo.")),
        this.btn(h("span", { html: T`${svg("ext")} Abrir igual` }), "tv-btn--sm", () => window.open(pv.url, "_blank"))) };
    }
    const frame = pv ? h("iframe.tv-frame", { src: pv.url, title: T`Vista previa de ${p.name}`,
      sandbox: "allow-scripts allow-same-origin allow-forms allow-modals allow-popups allow-downloads", allow: "fullscreen; clipboard-write" }) : this.empty(T("Abriendo…"));
    const sel = isStatic && hist.length ? h("select.tv-input.tv-input--sm", { "aria-label": T("Versión"), on: { change: (e) => {
      this.stack.pop(); this.push({ kind: "preview", id: s.id, version: e.target.value }); } } },
      h("option", { value: "" }, T("Versión actual")),
      hist.slice(0, 20).map((c) => h("option", { value: c.hash, selected: c.hash === s.version }, `${c.hash} · ${c.subject.slice(0, 40)}`))) : null;
    const out = {
      title: p.name, sub: s.version ? T`versión ${s.version}` : T("versión actual"),
      action: h("button.tv-icon", { type: "button", "aria-label": T("Recargar"), title: T("Recargar"), html: svg("reload"),
        on: { click: () => this.d.send({ type: "preview_open", slug: s.id, version: s.version || "" }) } }),
      body: frame,
      bar: sel ? h("div.tv-row2", sel, this.btn(h("span", { html: T`${svg("ext")} Navegador` }), "tv-btn--sm", () => this.external(s.id, s.version || "")))
        : this.btn(h("span", { html: T`${svg("ext")} Abrir en el navegador` }), "tv-btn--wide", () => this.external(s.id, s.version || "")),
      full: true,
    };
    if (pv) { this._frame = { url: pv.url, slug: s.id }; this._frameOut = out; }
    return out;
  }

  /** ¿El navegador acepta el certificado de esa dirección? true, false, o null mientras se prueba. */
  certTrust(url) {
    let origin;
    try { origin = new URL(url, location.href).origin; } catch { return true; }
    if (origin === location.origin) return true;
    this._cert ??= new Map();
    if (this._cert.has(origin)) return this._cert.get(origin);
    this._cert.set(origin, null);
    // no-cors: no importa la respuesta (sin pase da 401), solo que la conexión TLS se haya podido abrir
    fetch(`${origin}/favicon.ico`, { mode: "no-cors", credentials: "omit", cache: "no-store" })
      .then(() => true, () => false)
      .then((ok) => { this._cert.set(origin, ok); if (this.screen.kind === "preview") this.render(); });
    return null;
  }

  vLogs(s) {
    const text = this.logs.get(s.id);
    return {
      title: T("Logs de la app"), sub: s.id,
      action: h("button.tv-icon", { type: "button", "aria-label": T("Actualizar"), html: svg("reload"), on: { click: () => this.d.send({ type: "preview_logs", slug: s.id }) } }),
      body: text == null ? this.empty(T("Cargando…")) : text ? h("pre.tv-code.tv-code--log", text) : this.empty(T("Todavía no hay logs: prendé la app.")),
    };
  }

  // ------------------------------------------------------------ visor de código
  /** Lo que entrega un proyecto de documentos o de piezas: se toca y se ve; desde ahí se descarga. */
  outputsCard(slug, p) {
    const cad = p.kind === "cad", items = p.outputs || [];
    return h("div.tv-card.tv-pv",
      h("div.tv-pv__head", h(`span.tv-pv__dot${items.length ? ".is-on" : ""}`), h("b", cad ? T("Piezas y planos") : T("Informes"))),
      items.length ? h("div.tv-list.tv-files", items.slice(0, 30).map((f) => h("button.tv-file", { type: "button", on: { click: () => {
        this.files.delete(`${slug}:${f.path}@`);
        this.push({ kind: "file", id: slug, path: f.path });
      } } }, h("span.tv-file__name", { html: svg("file") }, f.name), h("span.tv-file__size", size(f.size)))))
        : h("small", cad ? T("Pedile una pieza a alguien del equipo, con sus medidas. Cuando termine, aparece acá.")
          : T("Pedile un informe a alguien del equipo. Cuando termine, aparece acá.")));
  }

  /** Un STL o un plano: se baja una vez y se dibuja. El lienzo se conserva entre repintados. */
  pieceView(slug, path) {
    const key = `${slug}:${path}`;
    if (this._piece?.key === key) return this._piece.box;
    this._piece?.stop?.();
    const box = h("div.tv-piece", this.empty(T("Cargando…")));
    const mine = this._piece = { key, box, stop: null };
    fetch(fileUrl(slug, path)).then((r) => { if (!r.ok) throw new Error(r.status); return r.blob(); }).then(async (blob) => {
      if (this._piece !== mine) return;
      if (/\.svg$/i.test(path)) {
        const url = URL.createObjectURL(new Blob([blob], { type: "image/svg+xml" }));      // como imagen: no corre código
        mine.stop = () => URL.revokeObjectURL(url);
        return box.replaceChildren(h("img", { src: url, alt: path.split("/").pop() }));
      }
      const { showStl } = await import("./stl.js");
      const data = await blob.arrayBuffer();
      if (this._piece === mine) mine.stop = showStl(box, data);
    }).catch(() => { if (this._piece === mine) { box.replaceChildren(this.empty(T("No se pudo mostrar. Probá descargarlo."))); this._piece = null; } });
    return box;
  }

  codeBrowser(slug) {
    const path = this.codePath.get(slug) || "";
    const key = `${slug}:${path}`;
    if (!this.trees.has(key)) {
      this.d.send({ type: "project_tree", slug, path });
      return this.empty(T("Cargando…"));
    }
    const parts = path ? path.split("/") : [];
    const crumbs = h("div.tv-crumbs",
      h("button.tv-link", { type: "button", on: { click: () => { this.codePath.set(slug, ""); this.render(); } } }, slug),
      parts.map((part, i) => [h("span", " / "), h("button.tv-link", { type: "button", on: { click: () => { this.codePath.set(slug, parts.slice(0, i + 1).join("/")); this.render(); } } }, part)]));
    const items = this.trees.get(key);
    return [crumbs, items.length ? h("div.tv-list.tv-files", items.map((f) => h("button.tv-file", { type: "button", on: { click: () => {
      if (f.dir) { this.codePath.set(slug, f.path); this.render(); } else this.push({ kind: "file", id: slug, path: f.path });
    } } }, h("span.tv-file__name", { html: `${svg(f.dir ? "dir" : "file")}` }, f.name), h("span.tv-file__size", f.dir ? "" : size(f.size))))) : this.empty(T("Carpeta vacía."))];
  }

  vFile(s) {
    const f = this.files.get(`${s.id}:${s.path}@${s.version || ""}`);
    let body;
    if (/\.(stl|svg)$/i.test(s.path) && !s.version && !f?.blocked) body = this.pieceView(s.id, s.path);
    else if (!f) body = this.empty(T("Cargando…"));
    else if (f.blocked) body = this.empty(f.blocked);
    else if (f.binary) body = this.empty(T`Archivo binario (${size(f.size)}): no se muestra.`);
    else {
      const isMd = /\.(md|markdown|mdx)$/i.test(s.path);
      const raw = !isMd || this.mdRaw;
      const lines = f.text.split("\n");
      body = [
        isMd ? h("div.tv-seg", { role: "tablist" }, [[false, T("Vista")], [true, T("Texto")]].map(([val, label]) =>
          h("button", { type: "button", role: "tab", "aria-selected": String(raw === val), on: { click: () => { this.mdRaw = val; this.renderTab(); } } }, label))) : null,
        raw ? h("pre.tv-code", h("code", lines.map((ln, i) => h("span.tv-ln", h("i", String(i + 1)), ln + "\n"))))
          : h("div.tv-md.tv-md--doc", { html: renderMarkdownDoc(f.text) }),
        f.truncated ? h("p.tv-hint", T("Archivo largo: se muestra el principio.")) : null];
    }
    if (!s.version && f && !f.blocked) {
      body = [h("div.tv-actions.tv-noprint",
        h("a.tv-btn.tv-btn--primary", { href: fileUrl(s.id, s.path), download: s.path.split("/").pop() }, T("Descargar")),
        /\.(md|markdown)$/i.test(s.path) && !f.binary ? this.btn(T("Imprimir o guardar en PDF"), "", () => { this.mdRaw = false; this.render(); requestAnimationFrame(() => window.print()); }) : null), ...[body].flat()];
    }
    return { title: s.path.split("/").pop(), sub: `${s.id}/${s.path}${s.version ? ` @ ${s.version}` : ""}`, body, full: "code" };
  }

  vDiff(s) {
    const d = this.diffs.get(`${s.id}:${s.hash}`);
    if (!d) return { title: T("Cambios"), sub: s.hash, body: this.empty(T("Cargando…")) };
    const task = (d.subject.match(/^(t_[A-Za-z0-9]+)/) || [])[1];
    const lines = d.patch.split("\n").map((ln) => {
      const cls = ln.startsWith("+++") || ln.startsWith("---") ? "meta" : ln.startsWith("+") ? "add" : ln.startsWith("-") ? "del"
        : ln.startsWith("@@") ? "hunk" : ln.startsWith("diff ") ? "file" : "";
      return h(`span.tv-dl${cls ? `.tv-dl--${cls}` : ""}`, ln + "\n");
    });
    const isStatic = this.projects.get(s.id)?.preview?.kind === "static";
    return {
      title: T("Qué cambió"), sub: `${d.hash} · ${ago(d.ts)}`,
      body: [
        h("h1.tv-h1", d.subject),
        d.body ? h("p.tv-hint", d.body) : null,
        h("div.tv-list.tv-files", d.files.map((f) => h("div.tv-file", h("span.tv-file__name", f.path),
          h("span.tv-file__size", f.add == null ? T("binario") : h("span", h("b.tv-plus", `+${f.add}`), " ", h("b.tv-minus", `−${f.del}`)))))),
        h("div.tv-actions",
          task ? this.btn(T("Ver la tarea"), "", () => this.push({ kind: "task", id: task })) : null,
          isStatic ? this.btn(h("span", { html: T`${svg("eye")} Ver esta versión` }), "tv-btn--primary", () => this.push({ kind: "preview", id: s.id, version: d.hash })) : null),
        h("pre.tv-code.tv-diff", h("code", lines)),
        d.truncated ? h("p.tv-hint", T("El cambio es muy grande: se muestra el principio.")) : null,
      ],
      full: "code",
    };
  }

  // ------------------------------------------------------------ Tareas
  vTasks() {
    if (!this.data) return { title: T("Tareas"), body: this.empty(T("Consultando al equipo…")) };
    const all = this.allTasks;
    const f = this.filter;
    const groups = [
      ["active", T("Activas"), (t) => ACTIVE.has(t.status)],
      ["review", T("A revisar"), (t) => t.status === "review"],
      ["blocked", T("Bloqueadas"), (t) => t.status === "blocked" || t.status === "triage"],
      ["done", T("Hechas"), (t) => t.status === "done"],
      ["all", T("Todas"), () => true],
    ];
    const byAgent = (t) => !f.agent || t.assignee === f.agent;
    const chips = h("div.tv-filter", groups.map(([id, label, fn]) => {
      const n = all.filter((t) => fn(t) && byAgent(t)).length;
      return h("button.tv-fchip", { type: "button", "aria-pressed": String(f.status === id), on: { click: () => { f.status = id; this.render(true); } } },
        label, n ? h("b", String(n)) : null);
    }));
    const people = h("div.tv-filter.tv-filter--people", h("span.tv-filter__label", T("Agente")),
      h("button.tv-fchip", { type: "button", "aria-pressed": String(!f.agent), on: { click: () => { f.agent = ""; this.render(true); } } }, T("Todos")),
      this.subagents.map((p) => h("button.tv-fchip", { type: "button", "aria-pressed": String(f.agent === p.id), on: { click: () => { f.agent = p.id; this.render(true); } } },
        this.avatar(p, "xs"), display(p))));
    const fn = groups.find(([id]) => id === f.status)[2];
    const items = all.filter((t) => fn(t) && byAgent(t));
    // Pausar o reanudar toda la cola de una vez
    const queued = all.filter((t) => ["todo", "ready"].includes(t.status)).length;
    const paused = all.filter((t) => t.paused).length;
    const queueBtn = (label, action, cls) => this.btn(label, `tv-btn--sm ${cls}`, (e) => {
      e.currentTarget.disabled = true;
      this.d.send({ type: "team_queue", action });
    }, { disabled: this.busy });
    // Eliminar las pausadas: dos toques, avisando si alguna otra tarea las espera
    const pausedNeeded = all.filter((t) => t.paused && t.needed).length;
    const delPaused = paused ? this.btn(this.qDelete ? T`¿Eliminar ${paused === 1 ? T("la pausada") : T`las ${paused}`}? Tocá de nuevo` : T("✕ Eliminar pausadas"),
      `tv-btn--sm tv-btn--danger${this.qDelete ? " is-confirm" : ""}`, (e) => {
        if (!this.qDelete) {
          this.qDelete = true;
          this.render();
          setTimeout(() => { if (this.qDelete && !this.busy) { this.qDelete = false; this.render(); } }, 5000);
          return;
        }
        e.currentTarget.disabled = true;
        this.busy = true;
        this.d.send({ type: "team_queue", action: "delete" });
      }, { disabled: this.busy }) : null;
    const queueBar = queued || paused ? h("div.tv-queuebar",
      h("span.tv-hint", [queued ? T`${queued} en cola` : "", paused ? T`${paused} pausada${paused > 1 ? "s" : ""}` : ""].filter(Boolean).join(" · ")),
      queued ? queueBtn(T("❚❚ Pausar la cola"), "pause", "") : null,
      paused ? queueBtn(T("▶ Reanudar todas"), "resume", "tv-btn--primary") : null,
      delPaused,
      this.qDelete ? h("p.tv-hint.tv-queuebar__warn", T("Se borran para siempre, con su historial.")
        + (pausedNeeded ? T(" Otras tareas esperan a alguna de estas: van a dejar de esperarlas y pueden arrancar.") : "")) : null) : null;
    return {
      title: T("Tareas"), sub: T`${all.filter((t) => ACTIVE.has(t.status)).length} activas`,
      body: [chips, this.subagents.length > 1 ? people : null, queueBar,
        ...(() => {
          // en Activas, primero lo que espera una decisión (a revisar o bloqueadas), en su propio grupo
          // las que dependen de otra van debajo de ella; un flujo con algo que te espera va entero arriba
          const chains = taskChains(items);
          const wait = f.status === "active" ? chains.filter((g) => g.some(({ t }) => needsYou(t))) : [];
          const rest = wait.length ? chains.filter((g) => !wait.includes(g)) : chains;
          const nWait = wait.reduce((n, g) => n + g.filter(({ t }) => needsYou(t)).length, 0);
          const block = (g) => this.chainBlock(g);
          return [
            wait.length ? this.section(T`Esperan tu decisión · ${nWait}`, h("div.tv-list", wait.map(block))) : null,
            rest.length ? (wait.length ? this.section(T("En marcha"), this.paged(rest, `tasks:${f.status}:${f.agent}`, 20, block))
              : this.paged(rest, `tasks:${f.status}:${f.agent}`, 20, block))
              : wait.length ? null : this.empty(f.status === "active" ? T("No hay tareas activas.") : T("No hay tareas acá.")),
          ];
        })()],
      action: this.addBtn(T("Nueva tarea"), () => this.form("task", { agent: f.agent }), "team_assign"),
    };
  }

  vTask(s) {
    const base = this.allTasks.find((t) => t.id === s.id);
    const o = this.optim.get(s.id);
    const t = { ...(base || {}), ...(this.tasks.get(s.id) || {}), ...(o?.patch || {}) };
    if (o?.comment) t.comments = [...(t.comments || []).filter((c) => !(c.author === "usuario" && c.body === o.comment.body)), o.comment];
    if (!t.id) return { title: T("Tarea"), body: this.empty(this.tasks.has(s.id) ? T("Esa tarea ya no existe.") : T("Cargando…")) };
    const p = this.person(t.assignee);
    const took = t.started && t.completed ? t.completed - t.started : null;
    const meta = h("dl.tv-meta",
      h("dt", T("Agente")), h("dd", h("button.tv-link", { type: "button", on: { click: () => p && this.push({ kind: "agent", id: p.id }) } }, this.avatar(p || { id: t.assignee }, "xs"), ` ${display(p || { id: t.assignee || "?" })}`)),
      t.project ? [h("dt", T("Proyecto")), h("dd", h("button.tv-link", { type: "button", on: { click: () => this.push({ kind: "project", id: t.project }) } }, this.projectName(t.project)))] : null,
      h("dt", T("Pedida")), h("dd", `${ago(t.created)}${t.created_by ? T` · por ${creator(t.created_by)}` : ""}`),
      took != null ? [h("dt", T("Tardó")), h("dd", dur(took))] : WORKING.has(t.status) ? [h("dt", T("Trabajando")), h("dd", ago(t.started))] : null,
      t.workspace && !t.project ? [h("dt", T("Carpeta")), h("dd.tv-mono", t.workspace.replace(/^\/home\/[^/]+/, "~"))] : null);
    const comments = t.comments || [];
    const key = `task:${t.id}`;
    const ta = h("textarea.tv-input", { rows: 1, maxLength: 2000, placeholder: T("Comentario, o qué cambiar…"), value: this.drafts.get(key) || "",
      on: { input: (e) => { this.drafts.set(key, e.target.value); grow(e.target); } } });
    const act = (label, action, cls, needsText) => this.btn(label, cls, (e) => {
      const text = ta.value.trim();
      if (needsText && !text) { this.d.toast(needsText); ta.focus(); return; }
      if (action === "followup") { this.form("task", { agent: t.assignee, project: t.project || "", parent: t.id, title: `Cambios: ${t.title}`.slice(0, 140), body: text }); return; }
      const fast = OPTIMISTIC[action];
      if (fast) {                                    // se ve al instante; Hermes lo confirma en segundo plano
        if (this.optim.get(t.id) && !this.optim.get(t.id).ok) return;   // ya hay uno en camino
        const now = Date.now() / 1000;
        this.optim.set(t.id, { patch: fast.patch && fast.patch(now), draft: text, msg: fast.msg,
          comment: (action === "comment" || action === "changes") && text ? { author: T("usuario"), body: text, at: now } : null });
        const mine = this.optim.get(t.id);
        setTimeout(() => { if (this.optim.get(t.id) === mine && !mine.ok) { this.optim.delete(t.id); this._soft(); } }, 90000);
        this.drafts.delete(key);
        ta.value = "";
        this.d.toast(fast.msg, 2500);
        this.d.send({ type: "team_task", id: t.id, action, text });
        this.render();
        return;
      }
      if (this.busy) return;                         // un solo pedido aunque se toque dos veces
      this.busy = true;
      e.currentTarget.disabled = true;
      this.d.send({ type: "team_task", id: t.id, action, text });
    }, { disabled: this.busy, needs: action === "followup" ? "team_assign" : `team_task:${action}` });
    const btns = [];
    if (t.status === "review") btns.push(act(T("Aprobar"), "approve", "tv-btn--primary"), act(T("Pedir cambios"), "changes", "tv-btn--warn", T("Contá qué hay que cambiar.")));
    if (t.paused) btns.push(act(T("▶ Reanudar"), "resume", "tv-btn--primary"));
    else if (["todo", "ready", "blocked"].includes(t.status)) btns.push(act(T("❚❚ Pausar"), "pause", ""));
    if (t.status === "blocked" && !t.prep) btns.push(act(T("Desbloquear"), "unblock", "tv-btn--primary"));
    if (t.status === "triage" && !t.prep) btns.push(act(T("Volver a la cola"), "unblock", "tv-btn--primary"));
    if (WORKING.has(t.status)) btns.push(this.stopBtn(t.id, () => ta.value.trim()));
    if (t.status === "done" && p && !p.main) btns.push(act(T("Pedir cambios"), "followup", "tv-btn--warn", T("Contá qué hay que cambiar.")));
    btns.push(act(T("Comentar"), "comment", "", T("Escribí el comentario.")));
    // reasignar: solo si no está trabajando (en cola, pausada, frenada o bloqueada) y hay a quién
    const targets = this.reassignTargets(t);
    if (REASSIGNABLE.has(t.status) && !t.prep && targets.length) btns.push(this.btn(T("⇄ Reasignar"), "", () => { this.reassign = t.id; this.render(); },
      { disabled: this.busy, needs: "team_task:reassign" }));
    if (!WORKING.has(t.status)) btns.push(this.btn(T("Eliminar"), "tv-btn--danger", () => { this.delConfirm = t.id; this.render(); }, { disabled: this.busy, needs: "team_task:delete" }));
    // dependencias: de cuáles depende y cuáles la esperan
    const open = (x) => !["done", "archived"].includes(x.status);
    const parents = t.parents || [], children = t.children || [];
    const waiting = children.filter(open);
    const depRow = (x) => this.taskRow({ ...x, project: null }, { showProject: false });
    const deps = parents.length || children.length ? this.section(T("Dependencias"),
      parents.length ? h("p.tv-hint", parents.some(open) ? T("Arranca cuando terminen:") : T("Dependía de (ya terminadas):")) : null,
      parents.length ? h("div.tv-list", parents.map(depRow)) : null,
      children.length ? h("p.tv-hint", waiting.length ? T("La esperan para arrancar:") : T("La esperaban (ya terminadas):")) : null,
      children.length ? h("div.tv-list", children.map(depRow)) : null) : null;
    // confirmación de eliminar: reemplaza la barra de acciones
    const confirmDel = this.delConfirm === t.id ? h("div.tv-compose.tv-danger",
      h("p", T("Se borra para siempre: el pedido, los comentarios y su historial. No se puede deshacer.")),
      waiting.length ? h("p.tv-hint.tv-hint--err", T`⛓ ${waiting.map((x) => `«${x.title}»`).join(", ")} ${waiting.length === 1 ? T("espera") : T("esperan")} a esta tarea: `
        + T`si la eliminás, ${waiting.length === 1 ? T("deja") : T("dejan")} de esperarla y ${waiting.length === 1 ? T("puede") : T("pueden")} arrancar.`) : null,
      h("div.tv-actions",
        this.btn(this.deleting === t.id ? T("Eliminando…") : T("Sí, eliminar"), "tv-btn--danger", (e) => {
          if (this.busy) return;
          this.busy = true;
          this.deleting = t.id;
          e.currentTarget.disabled = true;
          this.d.send({ type: "team_task", id: t.id, action: "delete", text: "" });
        }, { disabled: this.busy }),
        this.btn(T("Cancelar"), "", () => { this.delConfirm = null; this.render(); }, { disabled: this.busy }))) : null;
    // reasignar: elegir a quién (reemplaza la barra de acciones)
    const pickAgent = this.reassign === t.id ? h("div.tv-compose",
      h("p.tv-hint", T`¿A quién se la pasás? Conserva lo hecho y los comentarios; el agente nuevo trabaja con su modelo.`
        + (t.project ? T(" Solo aparecen los que están en el equipo del proyecto.") : "")),
      h("div.tv-crew", targets.map((a) => h("button.tv-fchip", { type: "button", disabled: this.busy, on: { click: (e) => {
        if (this.busy) return;
        this.busy = true;
        e.currentTarget.disabled = true;
        const note = ta.value.trim();
        this.d.send({ type: "team_task", id: t.id, action: "reassign", text: `${a.id}${note ? `: ${note}` : ""}` });
      } } }, this.avatar(a, "sm"), display(a)))),
      h("div.tv-actions", this.btn(T("Cancelar"), "", () => { this.reassign = null; this.render(); }, { disabled: this.busy }))) : null;
    return {
      title: T("Tarea"), sub: t.id,
      body: [
        h("div.tv-taskhead", this.pill(pillOf(t)), h("h1.tv-h1", t.title)),
        t.prep ? h("p.tv-hint", t.prep === "running"
          ? T`OpenCode está revisando el código para esta tarea (puede tardar varios minutos). Cuando termine, el informe queda en los comentarios y ${display(this.person(t.assignee) || { id: t.assignee || T("el agente") })} arranca con eso.`
          : T("Antes de que arranque, OpenCode va a revisar el código y dejarle el informe. Empieza cuando nadie esté trabajando.")) : null,
        t.paused ? h("p.tv-hint", T("Pausada: no se ejecuta hasta que la reanudes. Al reanudarla vuelve a la cola.")) : null,
        t.status === "triage" ? h("p.tv-hint", T("Se trabó dos veces por lo mismo, así que quedó apartada y nadie la va a tomar sola ")
          + T("(ni las tareas que dependen de ella). Mirá el problema y tocá «Volver a la cola»; si querés, escribí antes qué tiene que hacer distinto.")) : null,
        meta,
        WORKING.has(t.status) ? this.btn(h("span", { html: T`${svg("eye")} Ver en vivo qué está haciendo` }), "tv-btn--add tv-btn--wide tv-live-btn",
          () => this.push({ kind: "live", id: t.id }))
          : t.started ? this.btn(h("span", { html: T`${svg("eye")} Ver paso a paso qué hizo` }), "tv-btn--wide", () => this.push({ kind: "live", id: t.id })) : null,
        t.error ? this.section(T("Problema"), h("div.tv-block.tv-block--bad", t.error)) : null,
        t.summary ? this.section(t.status === "done" ? T("Resultado") : T("Último avance"), h("div.tv-md.tv-block", { html: renderMarkdown(t.summary) })) : null,
        this.section(T("Pedido"), h("div.tv-md.tv-block", { html: renderMarkdown(t.body || T("(sin descripción)")) })),
        deps,
        comments.length ? this.section(T`Comentarios · ${comments.length}`, h("div.tv-thread", comments.map((c) =>
          h(`div.tv-msg${c.author === "usuario" ? ".is-me" : ""}`, h("span.tv-msg__who", `${c.author === "usuario" ? T("Vos") : c.author} · ${ago(c.at)}`), h("p", c.body))))) : null,
        (t.runs || []).length > 1 ? this.section(T("Ejecuciones"), h("ol.tv-runs", t.runs.map((r) =>
          h("li", h("b", `#${r.id}`), ` ${r.outcome || r.status}`, r.started && r.ended ? ` · ${dur(r.ended - r.started)}` : "", r.started ? ` · ${ago(r.started)}` : "")))) : null,
      ],
      bar: confirmDel || pickAgent || (can("team_task", "comment") ? h("div.tv-compose", ta, h("div.tv-actions", btns.filter(Boolean))) : null),
    };
  }

  // ------------------------------------------------------------ En vivo: qué hace el agente con una tarea
  /** Pide (o corta) los pasos en vivo según la pantalla que se ve. Solo hay envío mientras se mira. */
  _syncWatch() {
    const s = this.screen;
    const want = this.isOpen && s.kind === "live" ? s.id : null;
    if (want === this._watching) return;
    this._watching = want;
    if (want) {
      this.liveFeed = { task: want, items: [], index: new Map(), finished: false };
      this._liveStick = true;
      this.d.send({ type: "team_watch", id: want, on: true });
    } else this.d.send({ type: "team_watch", on: false });
  }

  onLive(m) {
    const f = this.liveFeed;
    if (!f || f.task !== m.task) return;
    if (m.reset) { f.items = []; f.index = new Map(); }
    Object.assign(f, { found: m.found, finished: m.finished, status: m.status, agent: m.agent, title: m.title, has_session: m.has_session, loop: m.loop || null });
    const put = (it, oc) => {
      const old = f.index.get(it.id);
      if (it.kind === "result") {                     // resultado de una llamada: se suma a esa llamada
        if (old) Object.assign(old, { text: it.text, done: true });
        else { const x = { ...it, kind: "call", args: "", done: true }; f.items.push(x); f.index.set(it.id, x); }
        return;
      }
      if (old) Object.assign(old, it, { oc, done: oc ? ["completed", "error"].includes(it.status) : old.done });
      else {
        const x = { ...it, oc, done: oc ? ["completed", "error"].includes(it.status) : false };
        f.items.push(x);
        f.index.set(it.id, x);
      }
    };
    (m.items || []).forEach((it) => put(it, false));
    (m.oc || []).forEach((it) => put(it, true));
    f.items.sort((a, b) => (a.ts || 0) - (b.ts || 0));
    if (f.items.length > 600) f.items.splice(0, f.items.length - 600);
    if (this.screen.kind === "live" && this.screen.id === m.task) {
      const b = this.body;
      // en vivo sigue el final (si estabas abajo); una tarea terminada se lee desde el principio
      this._liveStick = m.reset ? !m.finished : !m.finished && b.scrollHeight - b.scrollTop - b.clientHeight < 80;
      this._soft();
    }
  }

  vLive(s) {
    const f = this.liveFeed && this.liveFeed.task === s.id ? this.liveFeed : null;
    const t = this.allTasks.find((x) => x.id === s.id) || this.tasks.get(s.id) || {};
    const open = this.liveOpen || (this.liveOpen = new Set());
    const icon = (tool, oc) => {
      const x = String(tool || "");
      if (/terminal|bash|process|execute_code|shell/.test(x)) return "💻";
      if (/read|write|patch|edit|file|glob|grep|list|search_files/.test(x)) return "📄";
      if (/browser|web|fetch/.test(x)) return x === "web_search" ? "🔍" : "🌐";
      if (/kanban/.test(x)) return "📋";
      if (/todo/.test(x)) return "☑";
      return oc ? "🧩" : "⚙️";
    };
    const live = f && !f.finished;
    const rows = !f ? [] : f.items.map((it) => {
      if (it.kind === "say") {
        const long = (it.text || "").length > 280 || (it.text || "").split("\n").length > 5;
        const unfolded = open.has(it.id);
        return h(`div.tv-live__say.tv-md${it.oc ? ".is-oc" : ""}${long && !unfolded ? ".is-clamped" : ""}`,
          { html: (it.oc ? "<b>OpenCode</b> " : "") + renderMarkdown(it.text || ""),
            on: long ? { click: () => { if (open.has(it.id)) open.delete(it.id); else open.add(it.id); this.render(); } } : {} });
      }
      const isOpen = open.has(it.id);
      const running = !it.done && live;
      const head = h("button.mstep__head", { type: "button", "aria-expanded": String(isOpen),
        on: { click: () => { if (open.has(it.id)) open.delete(it.id); else open.add(it.id); this.render(); } } },
        h("span.mstep__icon", icon(it.tool, it.oc)),
        h("span.mstep__tool", it.oc ? T`OpenCode · ${OC_TOOLS[it.tool] || it.tool}` : LIVE_TOOLS[it.tool] || toolName(it.tool)),
        h("span.mstep__sum", it.args || ""),
        h(`span.mstep__state${running ? ".tool__state" : ""}`, running ? "" : it.status === "error" ? "✗" : "✓"),
        h("span.mstep__chev", "›"));
      return h(`div.mstep${running ? "" : ".is-done"}${isOpen ? ".is-open" : ""}${it.oc ? ".is-oc" : ""}`, head,
        isOpen ? h("div.mstep__body", h("pre.mterm", it.text || (running ? T("trabajando…") : T("(sin salida)")))) : null);
    });
    let note = null;
    if (!f) note = this.empty(T("Conectando…"));
    else if (!f.found) note = this.empty(T("No encontré esa tarea."));
    else if (!f.has_session) note = this.empty(f.finished ? T("Esta tarea no dejó registro de sus pasos.") : T("Esperando que el agente arranque…"));
    else if (!rows.length) note = this.empty(f.finished ? T("Sin pasos registrados.") : T("Arrancando…"));
    return {
      title: live ? T("En vivo") : T("Paso a paso"), sub: `${t.title || f?.title || s.id} · ${f?.agent || t.assignee || ""}`,
      bar: live ? h("div.tv-actions.tv-actions--wide", this.stopBtn(s.id)) : null,
      body: [
        h("div.tv-live__bar", h(`span.tv-live__dot${live ? ".is-on" : ""}`),
          h("span", live ? T`${display({ id: f.agent || t.assignee || "?" })} está trabajando · se actualiza solo` : f ? T`Terminó (${STATUS[f.status]?.[0] || f.status})` : ""),
          rows.length ? h("small", T`${f.items.filter((x) => x.kind !== "say").length} pasos`) : null),
        f?.loop ? h("div.tv-block.tv-block--bad", (f.loop.period > 1 ? T`Parece trabado: repite en círculo la misma secuencia, ${f.loop.times} vueltas (${f.loop.args}). `
          : T`Parece trabado: repitió ${f.loop.times} veces lo mismo (${f.loop.tool}: ${f.loop.args}). `)
          + T("Podés detenerlo con el botón de abajo.")) : null,
        note,
        rows.length ? h("div.tv-live", rows) : null,
      ],
    };
  }

  // ------------------------------------------------------------ Agentes
  vAgent(s) {
    const p = this.person(s.id);
    if (!p) return { title: T("Agente"), body: this.empty(T("Ese agente ya no está en el equipo.")) };
    const mine = this.allTasks.filter((t) => t.assignee === p.id);
    const queued = mine.filter((t) => ["ready", "todo", "scheduled"].includes(t.status)).length;
    const voice = !can("agent_voice") ? null : this.section(T("Voz"), h("button.tv-row.tv-acct", { type: "button", on: { click: () => this.push({ kind: "voice", id: `agent:${p.id}` }) } },
      h("span.tv-acct__i", { html: svg("wave") }), h("span.tv-row__main", h("span.tv-row__title", p.voice), h("span.tv-row__meta", T("Tocá para escuchar otras y cambiarla"))), h("span.tv-chev", { html: svg("chev") })));
    const top = [
      this.agentRow(p, queued, { still: true }),
      h("p.tv-lead.tv-agent__about", p.main ? T("Coordina al equipo: reparte tareas, sigue el avance y te cuenta.") : p.description || T("Sin descripción.")),
      h("div.tv-actions.tv-actions--wide",
        p.engine === "opencode" ? null : this.btn(h("span", { html: T`${svg("chat")} Hablar` }), "tv-btn--primary", () => { this.close(); this.d.onTalk(p.id); }),
        p.main ? null : this.btn(h("span", { html: T`${svg("plus")} Asignar tarea` }), "tv-btn--add", () => this.form("task", { agent: p.id }), { needs: "team_assign" })),
    ];
    if (p.main) return { title: display(p), sub: T("Agente principal"), body: [...top, voice, this.section(T("Consumo"), ...this.usageBoard({ agent: "default" }))] };

    this.agentTab ??= new Map();
    let tab = this.agentTab.get(p.id) || "summary";
    if ((tab === "powers" || tab === "settings") && !can("team_power_set")) tab = "summary";
    if (tab === "powers" && p.engine === "opencode") tab = "summary";
    const open = mine.filter((t) => ACTIVE.has(t.status)), done = mine.filter((t) => !ACTIVE.has(t.status));
    const tabs = h("div.tv-seg.tv-seg--agent", { role: "tablist", "aria-label": T`Secciones de ${display(p)}` },
      [["summary", T("Resumen")], ["tasks", T`Tareas${open.length ? ` ${open.length}` : ""}`], ["usage", T("Consumo")], ["powers", T("Poderes")], ["settings", T("Ajustes")]]
        .filter(([id]) => ["summary", "tasks", "usage"].includes(id) || (can("team_power_set") && !(id === "powers" && p.engine === "opencode")))
        .map(([id, label]) => h("button", { type: "button", role: "tab", "aria-selected": String(tab === id),
          on: { click: () => { this.agentTab.set(p.id, id); this.renderTab(); } } }, label)));
    let content;
    if (tab === "summary") {
      const needs = mine.filter((t) => needsYou(t));
      const now = p.current ? this.allTasks.find((t) => t.id === p.current.id) : null;
      content = [
        now ? this.section(T("Ahora"), this.taskRow(now, { showAgent: false })) : null,
        needs.length ? this.section(T`Esperan tu decisión · ${needs.length}`, h("div.tv-list", needs.map((t) => this.taskRow(t, { showAgent: false })))) : null,
        can("team_power_set") && p.engine !== "opencode" ? this.powersSection(p) : null,
      ];
      if (!content.some(Boolean)) content = [this.empty(T("Está libre y no hay nada esperando tu decisión."))];
    } else if (tab === "tasks") {
      content = mine.length ? [
        open.length ? this.section(T`En marcha · ${open.length}`, h("div.tv-list", taskChains(open).map((g) => this.chainBlock(g, { showAgent: false })))) : null,
        done.length ? this.section(T`Terminadas · ${done.length}`, this.paged(done, `agent:${p.id}`, 10, (t) => this.taskRow(t, { showAgent: false }))) : null,
      ] : [this.empty(T("Todavía no tiene tareas."))];
    } else if (tab === "usage") {
      content = this.usageBoard({ agent: p.id });
    } else if (tab === "powers") {
      content = this.powersBody(p);
    } else {
      content = p.engine === "opencode"
        ? [this.agentRole(p), this.agentEngine(p), this.agentModel(p), this.agentEffort(p), this.agentEyes(p), voice, this.dangerZone(p)]   // Programa con · Mira con
        : [this.agentEngine(p), this.agentServer(p), this.agentEyes(p), this.agentModel(p), voice, this.dangerZone(p)];
    }
    return { title: display(p), sub: p.model, body: [...top, tabs, ...[content].flat(Infinity)] };
  }

  // ------------------------------------------------------------ Memoria de trabajo (contexto) por modelo
  memorySection() {
    const c = this.ctx;
    if (!c) {
      if (!this._ctxAsked) { this._ctxAsked = true; this.d.send({ type: "team_context" }); }
      return [h("p.tv-hint", T("Consultando…"))];
    }
    const row = (kind, r, title, who) => {
      const key = `${kind}:${r.key}`;
      const base = r.value || (kind === "agents" ? r.server : r.original) || r.max;
      const v = this.ctxDraft.has(key) ? this.ctxDraft.get(key) : base;
      const compactOf = (x) => (kind === "agents" ? Math.round(x * c.compact_ratio) : Math.max(0, x - Math.min(r.output || 32000, Math.max(4096, Math.floor(x / 4)))));
      const label = (x, model) => [h("b", kib(x)), T` · resume la charla a los ~${kib(compactOf(x))}`, model ? T(" (la del modelo)") : ""];
      const out = h("p.tv-mem__val", { "aria-live": "polite" }, ...label(v, !r.value && !this.ctxDraft.has(key)));
      const range = h("input.tv-range", { type: "range", min: c.min, max: r.max, step: c.step, value: v, "aria-label": T`Memoria de ${title}`,
        on: {
          // mientras se arrastra solo cambia el texto (redibujar cortaría el arrastre)
          input: (e) => { this.ctxDraft.set(key, Number(e.target.value)); out.replaceChildren(...label(Number(e.target.value), false)); },
          change: (e) => this.d.send({ type: "team_context_set", kind, model: r.key, value: Number(e.target.value) }),
        } });
      return h("div.tv-card.tv-mem",
        h("div.tv-server__head", h("b", title), h("small", who)),
        range, out,
        h("div.tv-mem__scale", h("span", kib(c.min)), r.server ? h("span", T`el servidor: ${kib(r.server)} por sesión`) : h("span"), h("span", kib(r.max))),
        r.value ? this.btn(T("Volver a la del modelo"), "tv-btn--sm", () => this.d.send({ type: "team_context_set", kind, model: r.key, value: null })) : null);
    };
    const short = (m) => m.replace(/\.gguf$/i, "").replace(/-0000\d-of-0000\d$/i, "");
    const cur = (c.stats || []).find((g) => g.current);
    return [
      h("p.tv-hint", T("Cuánta conversación aguanta cada uno antes de resumirla. Con un modelo local chico, más no es mejor: ")
        + T("pasados los 50 a 90 mil tokens empieza a repetirse. Vale desde la próxima tarea.")),
      ...(c.agents || []).map((r) => row("agents", r, T`Subagentes · ${short(r.model)}`,
        T`${r.agents.join(", ")} · en ${(r.base_url || "").replace(/^https?:\/\//, "").replace(/\/v1\/?$/, "")}`)),
      ...(c.opencode || []).map((r) => row("opencode", r, T`OpenCode · ${r.name}`, T("programar y revisar"))),
      cur ? h("div.tv-card.tv-nowcard",
        h("p.tv-nowcard__title", T("Así está ahora")),
        h("p", T`Subagentes ${T(cur.label.agents)} · OpenCode ${T(cur.label.opencode)}`),
        h("p.tv-hint", T`Servidor: ${T(cur.label.server)}. ${cur.runs ? T`${cur.runs} ${cur.runs === 1 ? T("tarea") : T("tareas")} con esta configuración.` : T("Todavía ninguna tarea con esta configuración.")}`),
        this.btn(T("Ver estadísticas"), "tv-btn--sm", () => { this.page = "stats"; this.statsTab = "config"; this.render(true); })) : null,
      h("p.tv-hint", T`Si cambiás algo del servidor de modelos (cuantización, temperatura…), contáselo a ${mainName()}: lo anota y las `
        + T("estadísticas arrancan un período nuevo para comparar.")),
    ];
  }

  // ------------------------------------------------------------ Cuentas y permisos (users.py)
  // La lista; cada cosa se hace en su propia pantalla (vAccount), que guarda lo escrito aunque se redibuje.
  _askUsers() { if (!this.accounts && !this._usersAsked) { this._usersAsked = true; this.d.send({ type: "users" }); } }

  usersSection() {
    this._askUsers();
    const a = this.accounts;
    if (!a) return [h("p.tv-hint", T("Consultando…"))];
    const me = a.me || {};
    const go = (id, user) => () => this.openAccount(id, user);
    const item = (icon, title, sub, on) => h("button.tv-row.tv-acct", { type: "button", on: { click: on } },
      h("span.tv-acct__i", { html: svg(icon) }), h("span.tv-row__main", h("span.tv-row__title", title), h("span.tv-row__meta", sub)), h("span.tv-chev", { html: svg("chev") }));
    const person = (u) => {
      const self = u.username === me.username;
      const av = h("span.tv-av.tv-av--sm", { "aria-hidden": "true" }, (u.name || u.username)[0].toUpperCase());
      av.style.setProperty("--h", hue(u.username));
      return h("button.tv-row.tv-acct", { type: "button", on: { click: self ? go("password") : go("user", u.username) } }, av,
        h("span.tv-row__main", h("span.tv-row__title", u.name, self ? h("small.tv-acct__me", T("vos")) : null), h("span.tv-row__meta", u.username)),
        h("span.tv-user__role", u.role_label), h("span.tv-chev", { html: svg("chev") }));
    };
    const users = a.users || [];
    const notes = (a.my_notes || []).length, keys = (a.mcp_keys || []).length;
    return [
      me.role === "dueno" ? this.section(T`Personas · ${users.length}`,
        h("div.tv-list", users.map(person)),
        this.btn(h("span", { html: T`${svg("plus")} Sumar a alguien` }), "tv-btn--add tv-btn--wide", go("add")),
        h("p.tv-hint", T`Cada persona entra con su usuario y tiene su propia charla con ${mainName()}, que comparte lo del equipo y los proyectos.`)) : null,
      this.section(T("Mi cuenta"),
        me.role === "dueno" ? null : h("p.tv-hint", h("b", me.name || me.username || ""), ` · ${me.role_label || ""}: ${ROLE_HINT[me.role] || ""}.`),
        h("div.tv-list",
          item("lock", T("Cambiar mi contraseña"), me.username || "", go("password")),
          item("people", T`Lo que ${mainName()} sabe de vos`, notes ? `${notes} ${notes === 1 ? T("cosa") : T("cosas")}` : T("todavía nada"), go("notes")),
          item("link", T("Conectar un asistente (MCP)"), keys ? `${keys} ${keys === 1 ? T("clave") : T("claves")}` : T("Hermes, Claude, OpenCode…"), go("mcp"))),
        me.username ? h("label.tv-field", h("span.tv-field__label", T("Idioma de la app")),
          h("select.tv-input", { "aria-label": T("Idioma de la app"), on: { change: (e) => this.d.send({ type: "ui_lang", lang: e.target.value }) } },
            Object.entries(LANGS).map(([k, v]) => h("option", { value: k, selected: k === LANG }, v)))) : null),
    ];
  }

  openAccount(id, user = "") {
    if (this.accounts) this.accounts.new_key = "";              // una clave nueva se ve una sola vez
    this.acct = { id, user, busy: false, error: "", role: id === "add" ? "dev" : (this.accounts?.users || []).find((u) => u.username === user)?.role, show: false };
    this.push({ kind: "account", id: user ? `${id}:${user}` : id });
  }

  vAccount() {
    this._askUsers();
    const a = this.accounts, st = this.acct;
    if (!a || !st) return { title: T("Cuentas y permisos"), body: [this.empty(T("Consultando…"))] };
    const me = a.me || {}, roles = a.roles || {};
    const send = (m) => { if (st.busy) return; st.busy = m.type; st.error = ""; this.d.send(m); this.render(); };
    const err = st.error ? h("p.tv-result.is-bad", { role: "alert" }, st.error) : null;
    const text = (key, attrs) => h("input.tv-input", { value: st[key] || "", ...attrs, on: { input: (e) => { st[key] = e.target.value; attrs.after?.(e); } } });
    const secret = (key, extra = {}) => {
      const i = h("input.tv-input", { type: st.show ? "text" : "password", value: st[key] || "", autocomplete: "new-password", autocapitalize: "none", spellcheck: "false", maxLength: 200, ...extra,
        on: { input: (e) => { st[key] = e.target.value; } } });
      return h("div.tv-secret", i, h("button.tv-btn.tv-btn--sm", { type: "button", "aria-pressed": String(st.show), on: { click: () => { st.show = !st.show; this.render(); } } }, st.show ? T("Ocultar") : T("Ver")));
    };
    const generate = this.btn(T("Generar una"), "tv-btn--sm", () => {
      const abc = "abcdefghijkmnpqrstuvwxyz23456789";
      const r = crypto.getRandomValues(new Uint32Array(12));
      st.pw = [...r].map((n, k) => (k && k % 4 === 0 ? "-" : "") + abc[n % abc.length]).join("");
      st.show = true;
      this.render();
      navigator.clipboard?.writeText(st.pw).then(() => this.d.toast(T("Contraseña generada y copiada.")), () => {});
    });
    const rolePick = () => h("div.tv-pick.tv-pick--col", { role: "group", "aria-label": T("Rol") }, Object.entries(roles).map(([k, v]) =>
      h("button.tv-option", { type: "button", "aria-pressed": String(st.role === k), disabled: !!st.busy, on: { click: () => { st.role = k; st.error = ""; this.render(); } } },
        h("b", v), h("small", ROLE_HINT[k] || ""))));
    const short = (p) => (p || "").length < 8;

    if (st.id === "add") {
      const auto = (n) => n.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim().split(/\s+/)[0]?.replace(/[^a-z0-9._-]/g, "").slice(0, 31) || "";
      const user = text("username", { autocapitalize: "none", autocomplete: "off", spellcheck: "false", maxLength: 31, placeholder: T("ej. juan"), after: () => { st.typed = true; } });
      const name = text("name", { autocomplete: "off", maxLength: 40, placeholder: T("ej. Juan Pérez"), after: () => { if (!st.typed) { st.username = auto(st.name); user.value = st.username; } } });
      return { title: T("Sumar a alguien"), body: [err,
        field(T("Nombre"), name),
        field(T("Usuario"), user, T("Con este entra a la app. Minúsculas y números, sin espacios ni acentos.")),
        h("div.tv-field", h("span.tv-field__label", T("Contraseña inicial")), secret("pw", { placeholder: T("mínimo 8 caracteres"), "aria-label": T("Contraseña inicial") }),
          h("div.tv-actions", generate), h("p.tv-hint", T("Anotala para pasársela: después no se puede ver. La puede cambiar desde su cuenta."))),
        h("div.tv-field", h("span.tv-field__label", T("Rol")), rolePick())],
      bar: this.btn(st.busy ? T("Creando…") : h("span", { html: T`${svg("plus")} Crear la cuenta` }), "tv-btn--add tv-btn--wide", () => {
        const u = (st.username || "").trim().toLowerCase();
        st.error = !/^[a-z0-9][a-z0-9._-]{1,30}$/.test(u) ? T("Usuario: de 2 a 31 letras minúsculas o números, sin espacios ni acentos.")
          : short(st.pw) ? T("La contraseña tiene que tener al menos 8 caracteres.") : "";
        if (st.error) { this.render(); this.body.scrollTop = 0; return; }
        send({ type: "user_add", username: u, name: (st.name || "").trim(), role: st.role, password: st.pw });
      }, { disabled: !!st.busy }) };
    }
    if (st.id === "user") {
      const u = (a.users || []).find((x) => x.username === st.user);
      if (!u) return { title: T("Cuenta"), body: [this.empty(T("Esa cuenta ya no existe."))] };
      return { title: u.name, sub: u.username, body: [err,
        this.section(T("Rol"), rolePick(),
          st.role !== u.role ? h("div.tv-actions", this.btn(st.busy === "user_role" ? T("Guardando…") : T`Pasar a ${roles[st.role]}`, "tv-btn--primary", () => send({ type: "user_role", username: u.username, role: st.role }), { disabled: !!st.busy }),
            this.btn(T("Dejar como estaba"), "", () => { st.role = u.role; this.render(); }, { disabled: !!st.busy })) : null),
        this.section(T("Contraseña nueva"), h("p.tv-hint", T("Para cuando se la olvidó. Se cierran sus sesiones abiertas.")),
          secret("pw", { placeholder: T("mínimo 8 caracteres"), "aria-label": T("Contraseña nueva") }),
          h("div.tv-actions", generate, this.btn(st.busy === "user_password" ? T("Guardando…") : T("Guardar"), "tv-btn--sm tv-btn--primary", () => {
            if (short(st.pw)) { this.d.toast(T("Al menos 8 caracteres.")); return; }
            send({ type: "user_password", username: u.username, password: st.pw });
          }, { disabled: !!st.busy }))),
        h("section.tv-sec.tv-danger", h("h3.tv-label", T("Zona peligrosa")),
          st.sure ? [h("p", T`${u.name} deja de poder entrar y se cierran sus sesiones.`),
            h("div.tv-actions", this.btn(st.busy === "user_remove" ? T("Dando de baja…") : T("Sí, dar de baja"), "tv-btn--danger", () => send({ type: "user_remove", username: u.username }), { disabled: !!st.busy }),
              this.btn(T("Cancelar"), "", () => { st.sure = false; this.render(); }, { disabled: !!st.busy }))]
            : this.btn(T("Dar de baja"), "tv-btn--danger tv-btn--wide", () => { st.sure = true; this.render(); }))] };
    }
    if (st.id === "password") return { title: T("Cambiar mi contraseña"), sub: me.username, body: [err,
      h("div.tv-field", h("span.tv-field__label", T("Contraseña actual")), secret("cur", { autocomplete: "current-password", "aria-label": T("Contraseña actual") })),
      h("div.tv-field", h("span.tv-field__label", T("Contraseña nueva")), secret("pw", { placeholder: T("mínimo 8 caracteres"), "aria-label": T("Contraseña nueva") })),
      h("div.tv-field", h("span.tv-field__label", T("Repetila")), secret("rep", { "aria-label": T("Repetir la contraseña nueva") }))],
    bar: this.btn(st.busy ? T("Cambiando…") : T("Cambiar la contraseña"), "tv-btn--primary tv-btn--wide", () => {
      st.error = !st.cur ? T("Escribí tu contraseña actual.") : short(st.pw) ? T("La nueva tiene que tener al menos 8 caracteres.") : st.pw !== st.rep ? T("Las dos nuevas no coinciden.") : "";
      if (st.error) return this.render();
      send({ type: "me_password", current: st.cur, password: st.pw });
    }, { disabled: !!st.busy }) };
    if (st.id === "notes") return { title: T`Lo que ${mainName()} sabe de vos`, body: [err,
      h("p.tv-hint", T`Lo que aprende charlando con vos: cómo querés que te hable, tus gustos, tu rol. Es solo tuyo: no lo usa con las demás personas.`),
      (a.my_notes || []).length ? h("div.tv-list", a.my_notes.map((n, k) => h("div.tv-card.tv-acct__note", h("p", n.text),
        h("div", h("small", ago(n.ts)), this.btn(T("Olvidar"), "tv-btn--sm", () => send({ type: "me_note_forget", n: k + 1 }), { disabled: !!st.busy })))))
        : this.empty(T("Todavía nada."))] };
    // Conectar un asistente (MCP)
    const copy = (t, what) => async () => { try { await navigator.clipboard.writeText(t); this.d.toast(`${what} copiada.`); } catch { this.d.toast(T("No pude copiarla: seleccionala a mano.")); } };
    return { title: T("Conectar un asistente"), sub: "MCP", body: [err,
      h("p.tv-hint", T("Para manejar la fábrica desde otro asistente (tu Hermes, Claude, OpenCode…). Configurá en él un servidor MCP por HTTP con esta dirección y el encabezado ")
        + T("Authorization: Bearer <clave>. Tiene los permisos de tu rol.")),
      this.section(T("Dirección"), h("p.tv-mono.tv-mcp__url", a.mcp_url || "/mcp"), this.btn(T("Copiar dirección"), "tv-btn--sm", copy(a.mcp_url || "", T("Dirección")))),
      this.section(T("Clave nueva"), a.new_key ? h("div.tv-card.tv-mcp__new", h("p", h("b", T("Copiala ahora, no se vuelve a mostrar:"))), h("p.tv-mono.tv-mcp__key", a.new_key),
        this.btn(T("Copiar clave"), "tv-btn--primary", copy(a.new_key, T("Clave")))) : null,
      field(T("Para qué es"), text("label", { maxLength: 60, placeholder: T("ej. Hermes de casa"), autocomplete: "off" })),
      this.btn(st.busy === "mcp_key_new" ? T("Creando…") : T("Crear clave"), "tv-btn--wide", () => send({ type: "mcp_key_new", label: (st.label || "").trim() }), { disabled: !!st.busy })),
      (a.mcp_keys || []).length ? this.section(T`Claves · ${a.mcp_keys.length}`, h("div.tv-list", a.mcp_keys.map((k) => h("div.tv-card.tv-acct__note", h("p", k.label || T("asistente")),
        h("div", h("small", T`creada ${ago(k.created)}${k.used ? T` · usada ${ago(k.used)}` : T(" · sin usar")}`),
          this.btn(st.revoke === k.id ? T("¿Seguro? Revocar") : T("Revocar"), "tv-btn--sm tv-btn--danger", () => { if (st.revoke !== k.id) { st.revoke = k.id; this.render(); return; } send({ type: "mcp_key_revoke", id: k.id }); }, { disabled: !!st.busy })))))) : null] };
  }

  // ------------------------------------------------------------ Servidores de modelos (nodes.py)
  nodesSection() {
    if (!this.nodes) {
      if (!this._nodesAsked) { this._nodesAsked = true; this.d.send({ type: "nodes" }); }
      return [h("p.tv-hint", T("Consultando los servidores…"))];
    }
    const host = (u) => (u || "").replace(/^https?:\/\//, "").replace(/\/v1\/?$/, "");
    const short = (m) => m.split("/").pop().replace(/\.gguf$/i, "").replace(/-0000\d-of-0000\d$/i, "");
    const SOURCE = { hermes: T`lo usa ${mainName()}`, opencode: T("para programar"), manual: T("agregado acá") };
    const card = (n) => {
      const editing = this.nodeEdit === n.url;
      const fact = (label, value, note) => h("div.tv-node__fact", h("small", label), h("b", value), note ? h("em", note) : null);
      const ctx = n.context ? kib(n.context) : T("no lo informa");
      const ses = n.sessions ? `${n.sessions}${n.busy != null ? T` · ${n.busy} ocupada${n.busy === 1 ? "" : "s"}` : ""}` : T("no lo informa");
      const declared = n.declared || {};
      const edit = editing ? (() => {
        const ci = h("input.tv-input", { "data-keep": `ctx:${n.url}`, type: "number", min: 2, step: 1, value: declared.context ? Math.round(declared.context / 1024) : "", placeholder: T("ej. 64"), "aria-label": T("Contexto por sesión en K") });
        const si = h("input.tv-input", { "data-keep": `ses:${n.url}`, type: "number", min: 1, max: 64, value: declared.sessions || "", placeholder: T("ej. 2"), "aria-label": T("Sesiones") });
        return h("div.tv-node__edit",
          h("p.tv-hint", T("Lo que el servidor no informa. Dejalo vacío para usar lo que diga el servidor.")),
          h("div.tv-row2", h("label.tv-field", h("span.tv-field__label", T("Contexto por sesión (K)")), ci), h("label.tv-field", h("span.tv-field__label", T("Sesiones")), si)),
          h("div.tv-actions",
            this.btn(T("Guardar"), "tv-btn--primary tv-btn--sm", () => this.d.send({ type: "node_declare", url: n.url,
              context: ci.value ? Math.round(Number(ci.value) * 1024) : 0, sessions: si.value ? Number(si.value) : 0 })),
            this.btn(T("Cancelar"), "tv-btn--sm", () => { this.nodeEdit = null; this.render(); })));
      })() : null;
      return h(`div.tv-card.tv-node${n.ok ? "" : ".is-down"}`,
        h("div.tv-node__head", h("span.tv-node__dot", { "aria-hidden": "true" }), h("b", n.name),
          h("span.tv-node__kind", n.kind_label)),
        h("p.tv-node__url", host(n.url), " · ", n.ok ? T`responde en ${String(n.took ?? "–").replace(".", ",")} s` : n.error),
        n.ok ? h("div.tv-node__facts",
          fact(T("Contexto por sesión"), ctx, declared.context && n.context === declared.context ? T("declarado") : null),
          fact(T("Sesiones"), ses, declared.sessions && n.sessions === declared.sessions ? T("declarado") : null),
          fact(T("Contar tokens"), n.tokenize ? T("exacto") : T("estimado"))) : null,
        n.ok && n.models.length ? h("p.tv-node__models", n.models.slice(0, 6).map((x) => short(x) + ((n.vision || []).includes(x) ? T(" (ve imágenes)") : "")).join(" · ")
          + (n.models.length > 6 ? T` · y ${n.models.length - 6} más` : "")) : null,
        h("p.tv-hint.tv-node__src", SOURCE[n.source] || n.source),
        edit,
        editing ? null : h("div.tv-actions",
          // solo hace falta si el servidor no informa algo (o si ya se declaró y se quiere cambiar)
          n.ok && (!n.context || !n.sessions || declared.context || declared.sessions)
            ? this.btn(T("Declarar contexto y sesiones"), "tv-btn--sm", () => { this.nodeEdit = n.url; this.render(); }) : null,
          n.source !== "hermes" ? this.btn(T("Quitar"), "tv-btn--sm tv-btn--danger", (e) => {
            const b = e.currentTarget;
            if (!b.classList.contains("is-confirm")) { b.classList.add("is-confirm"); b.textContent = T("¿Quitar? Tocá de nuevo"); return; }
            this.d.send({ type: "node_remove", url: n.url });
          }) : null));
    };
    const f = this.nodeForm;
    const form = f ? (() => {
      const url = h("input.tv-input", { "data-keep": "node-url", type: "url", inputmode: "url", autocapitalize: "none", autocomplete: "off", value: f.url || "", placeholder: "http://192.168.1.30:8080/v1", "aria-label": T("Dirección") });
      const name = h("input.tv-input", { "data-keep": "node-name", value: f.name || "", maxLength: 60, placeholder: T("ej. PC del taller"), "aria-label": T("Nombre") });
      const key = h("input.tv-input", { "data-keep": "node-key", type: "password", autocomplete: "off", value: f.key || "", placeholder: T("solo si el servidor la pide"), "aria-label": T("Clave") });
      return h("div.tv-card.tv-node",
        h("label.tv-field", h("span.tv-field__label", T("Dirección")), url),
        h("label.tv-field", h("span.tv-field__label", T("Nombre")), name),
        h("label.tv-field", h("span.tv-field__label", T("Clave (opcional)")), key),
        h("div.tv-actions",
          this.btn(this.nodesBusy ? T("Probando…") : T("Agregar"), "tv-btn--primary", () => {
            this.nodeForm = { url: url.value, name: name.value, key: key.value };
            this.nodesBusy = true;
            this.d.send({ type: "node_add", url: url.value, name: name.value, key: key.value });
            this.render();
          }, { disabled: !!this.nodesBusy }),
          this.btn(T("Cancelar"), "", () => { this.nodeForm = null; this.render(); })));
    })() : this.btn(h("span", { html: T`${svg("plus")} Agregar servidor` }), "tv-btn--add tv-btn--wide", () => { this.nodeForm = {}; this.render(); });
    const ok = this.nodes.filter((n) => n.ok), sessions = ok.reduce((t, n) => t + (n.sessions || 0), 0);
    return [
      h("p.tv-hint", T("Las máquinas de tu red que corren modelos (llama.cpp, Ollama, LM Studio, MLX o cualquier API compatible con OpenAI). ")
        + T`Cada una se carga una sola vez: sirve para ${mainName()}, para programar (se elige en la ficha de cada agente, «Programa con») `
        + T("y, si tiene un modelo que ve imágenes, para mirar («Mira con»).")),
      this.nodes.length ? h("div.tv-nodes__sum", T`${ok.length} de ${this.nodes.length} ${this.nodes.length === 1 ? T("responde") : T("responden")}`
        + (sessions ? T` · ${sessions} ${sessions === 1 ? T("sesión") : T("sesiones")} en total` : "")) : null,
      this.capacityCard(),
      h("div.tv-list", this.nodes.map(card)),
      form,
    ];
  }

  // Por servidor + modelo: para comparar hardware (solo si hay más de uno)
  nodeStats() {
    const rows = this.ctx?.by_node || [];
    if (rows.length < 2) return null;
    const top = Math.max(...rows.map((r) => r.minutes || 0), 1);
    return h("div.tv-chart",
      h("h4.tv-sublabel", T("Por servidor")),
      h("p.tv-hint", T("Minutos por tarea en cada servidor y modelo (y cuántas terminaron bien).")),
      rows.map((r) => h("div.tv-hbar",
        h("span.tv-hbar__name", `${r.node} · ${r.model}`),
        h("span.tv-hbar__track", h("i.is-ok", { style: `width:${Math.max(1.5, ((r.minutes || 0) / top) * 100)}%` })),
        h("span.tv-hbar__val", T`${String(r.minutes).replace(".", ",")} min · ${Math.round((r.ok / r.runs) * 100)} % de ${r.runs}`))));
  }

  capacityCard() {
    const c = this.nodesCap;
    if (!c || !c.by_node?.length) return null;
    return h("div.tv-card.tv-cap",
      h("div.tv-cap__head", h("b", `${c.total}`), h("span", c.total === 1 ? T("subagente trabaja a la vez") : T("subagentes trabajan a la vez"))),
      h("p.tv-hint", T("Cada servidor atiende tantas tareas juntas como sesiones tenga. Los agentes que piensan en servidores distintos ")
        + T("trabajan al mismo tiempo; los que comparten un servidor de una sesión, por turnos.")),
      h("ul.tv-cap__list", c.by_node.map((n) => h("li",
        h("b", n.name), ` · ${n.agents.join(", ")} · `,
        n.sessions ? T`${n.usable} de ${n.sessions} ${n.sessions === 1 ? T("sesión") : T("sesiones")}${n.reserved ? T(" (1 queda para la charla)") : ""}` : T("no responde")))),
      ...(c.notes || []).map((t) => h("p.tv-hint.tv-cap__note", t)),
      h("details.tv-cap__how", h("summary", T("¿Cómo hago para que trabajen más a la vez?")),
        h("ol",
          h("li", T("Sumá otro servidor con un modelo de texto (otra PC con GPU, una Mac, o uno de la nube) con «Agregar servidor».")),
          h("li", T("En la ficha de cada agente → Ajustes → «Dónde piensa», elegí ese servidor. Repartí: por ejemplo, el de programar en uno y el de seguridad en otro.")),
          h("li", T("Si el número de arriba cambió, reiniciá Hermes cuando no haya tareas trabajando."))),
        h("p.tv-hint", T("Los servidores de visión no suman: con ellos los agentes solo miran imágenes, no piensan."))),
      this.restartPending ? h("div.tv-cap__restart",
        h("p.tv-hint", T("Cambió cuántos trabajan a la vez: se aplica al reiniciar Hermes (las tareas que estén trabajando se cortan).")),
        this.btn(T("Reiniciar Hermes ahora"), "tv-btn--sm", () => { this.restartPending = false; this.d.send({ type: "restart_gateway" }); this.render(); })) : null);
  }

  // ------------------------------------------------------------ Estadísticas: cómo anduvieron las tareas por período
  statsSection() {
    const c = this.ctx;
    if (!c) {
      if (!this._ctxAsked) { this._ctxAsked = true; this.d.send({ type: "team_context" }); }
      return [h("p.tv-hint", T("Consultando…"))];
    }
    const groups = c.stats || [];
    if (!groups.some((g) => g.runs)) return [this.empty(T("Todavía no hay tareas para mostrar."))];
    const when = (ts) => { const d = new Date(ts * 1000); return `${d.getDate()}/${d.getMonth() + 1} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
    const untouched = (g) => g.label.agents === "la del modelo" && g.label.opencode === "la del modelo" && g.label.server === "como venía";
    const name = (g) => (g.current ? T("Ahora") : untouched(g) ? T("Antes") : T`Desde ${when(g.since)}`);
    const pct = (a, b) => (b ? Math.round((a / b) * 100) : 0);
    const FEW = 20;
    const cur = groups.find((g) => g.current);
    // la configuración actual, en grande
    const big = (v, label, tone = "") => h(`div.tv-kpi${tone}`, h("b", v), h("small", label));
    const now = cur ? h("div.tv-card.tv-nowcard",
      h("p.tv-nowcard__title", T("Ahora")),
      h("p", T`Subagentes ${T(cur.label.agents)} · OpenCode ${T(cur.label.opencode)}`),
      h("p.tv-hint", T`Servidor: ${T(cur.label.server)} · desde ${when(cur.since)}`),
      cur.runs ? h("div.tv-kpis",
        big(`${pct(cur.ok, cur.runs)} %`, T("terminaron bien"), ".is-ok"),
        big(String(cur.loops), cur.loops === 1 ? T("bucle") : T("bucles"), cur.loops ? ".is-bad" : ""),
        big(cur.minutes != null ? `${String(cur.minutes).replace(".", ",")}` : "–", T("min por tarea")),
        big(String(cur.runs), cur.runs === 1 ? T("tarea") : T("tareas"))) : h("p.tv-hint", T("Todavía ninguna tarea con esta configuración.")),
      cur.runs && cur.runs < FEW ? h("p.tv-hint", T`Con ${cur.runs} ${cur.runs === 1 ? T("tarea") : T("tareas")} todavía no alcanza para comparar: conviene llegar a unas ${FEW}.`) : null) : null;

    // un gráfico de barras por medida, con un renglón por período (el actual primero)
    const list = groups.filter((g) => g.runs);
    const chart = (title, hint, val, fmt, tone, max) => {
      const top = max ?? Math.max(...list.map(val), 1);
      return h("div.tv-chart", h("h4.tv-sublabel", title), hint ? h("p.tv-hint", hint) : null,
        list.map((g) => h(`div.tv-hbar${g.current ? ".is-now" : ""}`,
          h("span.tv-hbar__name", name(g)),
          h("span.tv-hbar__track", h(`i.${tone}`, { style: `width:${Math.max(1.5, (val(g) / top) * 100)}%` })),
          h("span.tv-hbar__val", fmt(g)))));
    };
    const charts = [
      chart(T("Terminaron bien"), null, (g) => pct(g.ok, g.runs), (g) => `${pct(g.ok, g.runs)} %`, "is-ok", 100),
      chart(T("Bucles cada 10 tareas"), T("Menos es mejor."), (g) => (g.loops / g.runs) * 10, (g) => String(Math.round((g.loops / g.runs) * 100) / 10).replace(".", ","), "is-bad"),
      chart(T("Minutos por tarea"), T("Promedio de cada ejecución."), (g) => g.minutes || 0, (g) => String(g.minutes ?? "–").replace(".", ","), "is-time"),
      chart(T("Hasta dónde llega la memoria del subagente"), T("Mediana del tamaño de su conversación al terminar."),
        (g) => g.agent_peak || 0, (g) => kib(g.agent_peak), "is-mem"),
    ];
    // cada tarea, un cuadradito de color, en orden
    const COLORS = { ok: ["is-ok", T("bien")], bucle: ["is-bad", T("bucle")], "bloqueada": ["is-warn", T("bloqueada")], "falló": ["is-fail", T("falló")] };
    const strip = (g) => h("div.tv-tiles-row",
      h("p.tv-tiles__head", h("b", name(g)), ` · ${g.runs} ${g.runs === 1 ? T("tarea") : T("tareas")}`,
        h("small", T` · Subagentes ${T(g.label.agents)} · OpenCode ${T(g.label.opencode)} · Servidor: ${T(g.label.server)}`)),
      h("div.tv-tiles", { role: "img", "aria-label": T`${name(g)}: ${g.ok} bien, ${g.loops} en bucle, ${g.blocked} bloqueadas, ${g.failed} fallaron` },
        g.timeline.map((x) => h(`i.${(COLORS[x.r] || ["is-fail"])[0]}`, { title: `${x.t} · ${x.a} · ${(COLORS[x.r] || [x.r, x.r])[1]} · ${String(x.m).replace(".", ",")} min` }))));
    const legend = h("div.tv-legend", Object.values(COLORS).map(([cls, label]) => h("span.tv-legend__i", h(`i.${cls}`), label)));
    return [
      now,
      h("p.tv-hint", T("Cada cambio de memoria o del servidor abre un período nuevo; cada tarea cuenta en el período en que empezó.")),
      ...charts,
      this.nodeStats(),
      h("h4.tv-sublabel", T("Cada tarea")), legend,
      ...list.map(strip),
    ];
  }

  // ------------------------------------------------------------ Poderes: skills y herramientas de cada agente
  /** Pide los poderes del agente (una vez por visita) y devuelve el estado guardado. */
  _powers(id) {
    const st = this.powers.get(id) || {};
    if (!st.asked) { st.asked = true; this.powers.set(id, st); this.d.send({ type: "team_powers", agent: id }); }
    return st;
  }

  /** Lo que ocupa al arrancar, con los cambios que se están guardando ya aplicados. */
  _powerUse(st) {
    const d = st.data;
    const now = (kind, id, on) => (st.pending?.kind === kind && st.pending.id === id ? st.pending.on : on);
    let tools = d.start.tools;
    if (tools != null) for (const t of d.tools) if (t.tokens && now("tool", t.id, t.on) !== t.on) tools += now("tool", t.id, t.on) ? t.tokens : -t.tokens;
    const skills = d.skills.reduce((n, x) => n + (now("skill", x.name, x.on) ? x.tokens : 0), 0);
    const base = d.start.personal + d.start.hermes;
    const total = (tools || 0) + skills + base;
    const win = d.window, compact = win ? Math.round(win * 0.75) : null;
    return { tools, skills, base, total, win, compact, free: compact ? Math.max(0, compact - total) : null,
      on: (kind, id, on) => now(kind, id, on) };
  }

  /** Barra de memoria: qué ocupa al arrancar y dónde resume. */
  _powerMeter(u, withLegend = false) {
    if (!u.win) return null;
    const seg = (n, cls) => (n ? h(`i.tv-mem__seg.${cls}`, { style: `width:${Math.max(0.6, (n / u.win) * 100)}%` }) : null);
    const bar = h("div.tv-mem__bar", { role: "img", "aria-label": T`Al arrancar ocupa ${kib(u.total)} de ${kib(u.win)}; resume a los ${kib(u.compact)}` },
      seg(u.tools, "is-tools"), seg(u.skills, "is-skills"), seg(u.base, "is-base"),
      u.compact ? h("b.tv-mem__mark", { style: `left:${(u.compact / u.win) * 100}%` }) : null);
    if (!withLegend) return bar;
    const item = (cls, label, n) => h("span.tv-legend__i", h(`i.${cls}`), `${label} ${kib(n)}`);
    return h("div", bar, h("div.tv-legend",
      item("is-tools", T("Herramientas"), u.tools), item("is-skills", "Skills", u.skills), item("is-base", T("Instrucciones"), u.base),
      h("span.tv-legend__i", h("i.is-mark"), T`Resume a los ${kib(u.compact)}`)));
  }

  /** En la ficha del agente: una tarjeta que lleva a la pantalla de poderes. */
  powersSection(p) {
    const st = this._powers(p.id);
    if (!st.data) return this.section(T("Poderes"), h("p.tv-hint", st.error || T("Consultando…")));
    const u = this._powerUse(st), d = st.data;
    const nT = d.tools.filter((t) => u.on("tool", t.id, t.on)).length, nS = d.skills.filter((x) => u.on("skill", x.name, x.on)).length;
    return this.section(T("Poderes"), h("button.tv-card.tv-powcard", { type: "button", on: { click: () => { this.agentTab.set(p.id, "powers"); this.render(true); } } },
      h("span.tv-powcard__top", h("b", T`${nT} herramientas · ${nS} skills`), h("span.tv-powcard__go", { html: svg("chevron") })),
      this._powerMeter(u),
      h("small", u.win ? T`Al arrancar ocupa ~${kib(u.total)} de ${kib(u.win)}. Le quedan ~${kib(u.free)} para trabajar antes de resumir.`
        : T`Al arrancar ocupa ~${kib(u.total)}.`)));
  }

  /** Pantalla de poderes (la misma que la pestaña "Poderes" de la ficha). */
  vPowers(s) {
    const p = this.person(s.id);
    if (!p) return { title: T("Poderes"), body: this.empty(T("Ese agente ya no está en el equipo.")) };
    const st = this._powers(p.id);
    return { title: T`Poderes de ${display(p)}`, sub: st.pending ? T("Guardando…") : T("Los cambios valen desde su próxima tarea"), body: this.powersBody(p) };
  }

  /** Herramientas / Skills con interruptores, y lo que ocupa al arrancar. */
  powersBody(p) {
    const st = this._powers(p.id);
    if (!st.data) return [this.empty(st.error || T("Consultando…"))];
    const d = st.data, u = this._powerUse(st);
    this.powUi ??= new Map();
    const ui = this.powUi.get(p.id) || { tab: "tools", filter: "on" };
    this.powUi.set(p.id, ui);
    const setUi = (k, v) => { ui[k] = v; ui.confirm = null; this.render(true); };
    const send = (kind, id, on) => {
      ui.confirm = null;
      st.pending = { kind, id, on };
      this.d.send({ type: "team_power_set", agent: p.id, kind, item: id, on });
      this.render();
    };
    // interruptor: si cambiarlo merece una advertencia, primero aparece la advertencia debajo de la fila
    const sw = (kind, id, on, label, warn) => h(`button.tv-sw${st.pending?.kind === kind && st.pending.id === id ? ".is-busy" : ""}`, {
      type: "button", role: "switch", "aria-checked": String(on), "aria-label": label, disabled: !!st.pending,
      on: { click: () => { if (warn) { ui.confirm = { kind, id }; this.render(); } else send(kind, id, !on); } },
    }, h("i"));
    const confirmBox = (kind, id, on, text, yes) => (ui.confirm?.kind === kind && ui.confirm.id === id
      ? h("div.tv-confirm", h("p", text), h("div.tv-actions",
        this.btn(yes, on ? "tv-btn--warn" : "tv-btn--primary", () => send(kind, id, !on)),
        this.btn(T("Cancelar"), "", () => { ui.confirm = null; this.render(); }))) : null);

    const head = h("div.tv-card.tv-powhead",
      h("p.tv-powhead__big", u.win ? [h("b", `~${kib(u.free)}`), T(" libres para trabajar")] : [h("b", `~${kib(u.total)}`), T(" al arrancar")]),
      h("p.tv-hint", u.win ? T`Al arrancar una tarea ocupa ~${kib(u.total)} de ${kib(u.win)}, y resume la charla al llegar a ${kib(u.compact)}. `
        + T("Lo que apagues deja más lugar.") : ""),
      this._powerMeter(u, true));

    const nT = d.tools.filter((t) => u.on("tool", t.id, t.on)).length, nS = d.skills.filter((x) => u.on("skill", x.name, x.on)).length;
    const seg = h("div.tv-seg.tv-seg--sub", { role: "tablist", "aria-label": T("Herramientas o skills") }, [["tools", `Herramientas ${nT}/${d.tools.length}`], ["skills", `Skills ${nS}/${d.skills.length}`]]
      .map(([id, label]) => h("button", { type: "button", role: "tab", "aria-selected": String(ui.tab === id), on: { click: () => { ui.tab = id; ui.confirm = null; this.renderTab(".tv-seg--sub"); } } }, label)));

    let list;
    if (ui.tab === "tools") {
      const req = d.tools.filter((t) => t.required);
      const opt = d.tools.filter((t) => !t.required).sort((a, b) => (b.tokens || 0) - (a.tokens || 0));
      const row = (t) => {
        const on = u.on("tool", t.id, t.on);
        return h("div.tv-pw", h("div.tv-pw__row",
          h("span.tv-pw__main", h("b", t.label), h("small", t.lose),
            t.tokens ? h("small.tv-pw__tok", on ? T`Apagarla libera ${kib(t.tokens)} tokens` : T`Prenderla ocupa ${kib(t.tokens)} tokens`) : null),
          t.required ? h("span.tv-pw__lock", T("Siempre")) : sw("tool", t.id, on, `${t.label}: ${on ? T("prendida") : T("apagada")}`, false)));
      };
      list = [
        h("h4.tv-sublabel", T("Opcionales · de mayor a menor peso")), h("div.tv-list", opt.map(row)),
        h("h4.tv-sublabel", T("Imprescindibles")), h("p.tv-hint", T("Sin estas no puede trabajar una tarea.")), h("div.tv-list", req.map(row)),
      ];
    } else {
      const filters = [["on", T("Prendidas")], ["off", T("Apagadas")], ["class", T("De su clase")], ["private", T("Privadas")], ["all", T("Todas")]];
      const test = { on: (x) => u.on("skill", x.name, x.on), off: (x) => !u.on("skill", x.name, x.on), class: (x) => x.class,
        private: (x) => x.private || x.conflict, all: () => true }[ui.filter] || (() => true);
      const chips = h("div.tv-filter", filters.map(([id, label]) => h("button.tv-fchip", { type: "button", "aria-pressed": String(ui.filter === id),
        on: { click: () => setUi("filter", id) } }, label, h("b", String(d.skills.filter({ on: (x) => u.on("skill", x.name, x.on),
        off: (x) => !u.on("skill", x.name, x.on), class: (x) => x.class, private: (x) => x.private || x.conflict, all: () => true }[id]).length)))));
      const shown = d.skills.filter(test);
      const cats = new Map();
      for (const x of shown) { if (!cats.has(x.category)) cats.set(x.category, []); cats.get(x.category).push(x); }
      const row = (x) => {
        const on = u.on("skill", x.name, x.on);
        const warnOn = !on && (x.private || x.conflict), warnOff = on && x.class;
        const text = x.private ? T`Es privada: ${display(p)} va a poder ver y usar «${x.name}» (cuentas, datos o proyectos que no son del equipo).`
          : x.conflict ? T`Choca con las reglas del equipo: puede llevar a ${display(p)} a saltearse «equipo programar» o a tocar la configuración.`
          : T`Es de su clase: le sirve para su trabajo de todos los días. ¿Apagarla igual?`;
        return h("div.tv-pw", h("div.tv-pw__row",
          h("span.tv-pw__main",
            h("b", x.name, x.private ? h("em.tv-badge.is-private", "privada") : null, x.conflict ? h("em.tv-badge.is-conflict", T("choca con las reglas")) : null,
              x.class ? h("em.tv-badge.is-class", T("de su clase")) : null),
            h("small", x.description)),
          sw("skill", x.name, on, `${x.name}: ${on ? T("prendida") : T("apagada")}`, warnOn || warnOff)),
        confirmBox("skill", x.name, on, text, on ? T("Apagar igual") : T("Prender igual")));
      };
      list = [
        h("p.tv-hint", T("De cada skill entra una sola línea al arrancar (~30 tokens; la lee entera si la usa). Apagarlas libera poco, ")
          + T("pero el agente se distrae menos y no ve lo que no le corresponde.")),
        chips,
        shown.length ? [...cats].map(([cat, xs]) => [h("h4.tv-sublabel", cat.replace(/-/g, " ")), h("div.tv-list", xs.map(row))])
          : h("p.tv-hint", T("No hay skills en este filtro.")),
      ];
    }
    return [head, seg, ...[list].flat(Infinity),
      h("p.tv-hint.tv-pw__foot", st.pending ? T("Guardando…") : T("Los cambios valen desde su próxima tarea."))];
  }

  // En qué servidor de modelos piensa este subagente (nodes.assign)
  agentServer(p) {
    if (!this.nodes) {
      if (!this._nodesAsked) { this._nodesAsked = true; this.d.send({ type: "nodes" }); }
      return this.section(T("Dónde piensa"), h("p.tv-hint", T("Consultando los servidores…")));
    }
    const short = (m) => (m || "").split("/").pop().replace(/\.gguf$/i, "").replace(/-0000\d-of-0000\d$/i, "");
    const cur = p.node || {}, key = `agentnode:${p.id}`;
    const opts = this.nodes.filter((n) => n.ok).flatMap((n) => n.models.map((m) => ({ v: `${n.url}|${m}`, label: `${n.name} · ${short(m)}` })));
    const now = `${cur.url}|${cur.model}`;
    if (!opts.some((o) => o.v === now)) opts.unshift({ v: now, label: T`${(cur.url || "?").replace(/^https?:\/\//, "")} · ${short(cur.model)} (no responde)` });
    const chosen = this.drafts.get(key) ?? now;
    const sel = h("select.tv-input", { "aria-label": T`Servidor de ${display(p)}`,
      on: { change: (e) => { this.drafts.set(key, e.target.value); this.render(); } } },
      opts.map((o) => h("option", { value: o.v, selected: o.v === chosen }, o.label)));
    const cap = this.nodesCap;
    return this.section(T("Dónde piensa"),
      h("p.tv-hint", T("El servidor de modelos y el modelo con que trabaja. Con varios servidores, cada uno puede trabajar en uno distinto y al mismo tiempo.")),
      sel,
      chosen !== now ? h("div.tv-actions",
        this.btn(T("Guardar"), "tv-btn--primary", () => {
          const [url, ...rest] = chosen.split("|");
          this.d.send({ type: "node_assign", agent: p.id, url, model: rest.join("|") });
          this.drafts.delete(key);
        }),
        this.btn(T("Cancelar"), "", () => { this.drafts.delete(key); this.render(); })) : null,
      cap ? h("p.tv-hint", T`Trabajan a la vez: ${cap.total} ${cap.total === 1 ? T("subagente") : T("subagentes")}.`) : null);
  }

  agentEyes(p) {
    if (!this.nodes) {
      if (!this._nodesAsked && can("nodes")) { this._nodesAsked = true; this.d.send({ type: "nodes" }); }
      return null;
    }
    const short = (m) => (m || "").split("/").pop().replace(/\.gguf$/i, "").replace(/-0000\d-of-0000\d$/i, "");
    const cur = p.eyes || {}, key = `agenteyes:${p.id}`;
    const seeing = this.nodes.filter((n) => n.ok).flatMap((n) => (n.vision || []).map((m) => ({ v: `${n.url}|${m}`, label: `${n.name} · ${short(m)}` })));
    if (!seeing.length && !cur.url && p.class !== "vision") return null;
    const now = cur.url ? `${cur.url}|${cur.model}` : "";
    const opts = [{ v: "", label: T("Los suyos (su modelo, si ve imágenes)") }, ...seeing];
    if (now && !opts.some((o) => o.v === now)) opts.push({ v: now, label: `${cur.url.replace(/^https?:\/\//, "")} · ${short(cur.model)}` });
    const chosen = this.drafts.get(key) ?? now;
    const sel = h("select.tv-input", { "aria-label": T`Con qué mira ${display(p)}`,
      on: { change: (e) => { this.drafts.set(key, e.target.value); this.render(); } } },
      opts.map((o) => h("option", { value: o.v, selected: o.v === chosen }, o.label)));
    return this.section(T("Mira con"),
      h("p.tv-hint", seeing.length
        ? T("El modelo de visión al que le pasa las imágenes (capturas, fotos) con la herramienta «mirar». Programa con su modelo y mira con este, aunque tenga poco contexto.")
        : T("Ningún servidor tiene un modelo que vea imágenes. Sumá uno en Más → Modelos.")),
      sel,
      chosen !== now ? h("div.tv-actions",
        this.btn(T("Guardar"), "tv-btn--primary", () => {
          const [url, ...rest] = chosen.split("|");
          this.d.send({ type: "node_eyes", agent: p.id, url, model: rest.join("|") });
          this.drafts.delete(key);
        }),
        this.btn(T("Cancelar"), "", () => { this.drafts.delete(key); this.render(); })) : null);
  }

  agentModel(p) {
    if (!this.oc) return this.section(p.engine === "opencode" ? T("Programa con") : T("Modelo para programar (OpenCode)"), h("p.tv-hint", T("Consultando OpenCode…")));
    const key = `agentmodel:${p.id}`;
    const chosen = this.drafts.has(key) ? this.drafts.get(key) : p.opencode;
    const sel = this.modelSelect(chosen, { withDefault: true, label: T`Modelo de OpenCode de ${display(p)}` });
    sel.addEventListener("change", (e) => { this.drafts.set(key, e.target.value); this.render(); });
    const changed = (chosen || "") !== (p.opencode || "");
    const effective = chosen || this.oc.model;
    return this.section(p.engine === "opencode" ? T("Programa con") : T("Modelo para programar (OpenCode)"),
      h("p.tv-hint", (p.opencode ? T`Ahora programa con ${p.opencode}.` : T`Ahora usa el predeterminado (${this.oc.model || T("sin definir")}).`)
        + (p.engine === "opencode" ? T(" De tus servidores, gratis de OpenCode o de tus cuentas (Más → Modelos).") : "")),
      sel,
      h("div.tv-actions",
        this.btn(this.ocTesting === effective ? T("Probando…") : T("Probar"), "", () => this.test(effective), { disabled: !!this.ocTesting }),
        changed ? this.btn(T("Guardar"), "tv-btn--primary", () => { this.d.send({ type: "agent_opencode", agent: p.id, model: chosen || "" }); this.drafts.delete(key); }) : null),
      this.testResult(effective));
  }

  /** Con qué trabaja: OpenCode directo (la HMI corre y verifica sus tareas) o un Hermes que maneja a OpenCode. */
  /** Cambiarle el rol: con qué instrucciones trabaja y si puede modificar archivos. */
  agentRole(p) {
    const roles = this.data?.roles || [];
    if (!can("team_role") || !roles.length) return null;
    const ask = this.roleAsk?.id === p.id ? roles.find((r) => r.id === this.roleAsk.role) : null;
    const waiting = this.allTasks.filter((t) => t.assignee === p.id && ["todo", "ready", "scheduled", "blocked", "triage"].includes(t.status)).length;
    const pick = (role) => { this.roleAsk = role ? { id: p.id, role } : null; this.render(); };
    return this.section(T("Rol"),
      h("div.tv-filter.tv-roles", roles.map((r) => h("button.tv-fchip", { type: "button", "aria-pressed": String((ask?.id || p.class) === r.id), disabled: !!p.current || !!this.engineBusy,
        on: { click: () => pick(r.id === p.class ? null : r.id) } }, AGENT_ROLE[r.id] || r.label))),
      p.current ? h("p.tv-hint", T("Está trabajando: se puede cambiar cuando termine.")) : null,
      ask ? h("div.tv-card",
        h("p", h("b", T`${display(p)} pasa a ${AGENT_ROLE[ask.id] || ask.label}`)),
        h("p.tv-hint", ["security", "research"].includes(ask.id) ? T("En el código solo va a leer e informar: no modifica archivos.") : T("Va a poder modificar los archivos de sus proyectos."),
          " ", T("Conserva su nombre, voz, modelo, proyectos e historial.")),
        p.own_soul ? h("p.tv-hint", T("Tiene instrucciones propias o de una versión anterior: se reemplazan por las del rol nuevo (queda una copia).")) : null,
        waiting ? h("p.tv-hint", T`Tiene ${waiting} tareas pendientes de su rol actual: si no van con el nuevo, pasáselas a otro.`) : null,
        h("div.tv-actions", this.btn(T("Cambiar el rol"), "tv-btn--primary", () => { this.engineBusy = true; this.d.send({ type: "team_role", agent: p.id, role: ask.id }); this.render(); }, { disabled: !!this.engineBusy }),
          this.btn(T("Cancelar"), "", () => pick(null)))) : null);
  }

  agentEngine(p) {
    if (!can("team_engine")) return null;
    const direct = p.engine === "opencode";
    const opts = [["opencode", T("OpenCode directo"), T("Programa él mismo; la HMI verifica cada tarea con pruebas (compila, tests, la app carga sin errores). Más rápido y se traba menos.")],
      ["hermes", T("Hermes + OpenCode"), T("Un Hermes coordina y le pide el código a OpenCode (como antes).")]];
    return this.section(T("Motor"),
      h("div.tv-pick.tv-pick--col", opts.map(([id, label, desc]) => h("button.tv-option", { type: "button", "aria-pressed": String((direct ? "opencode" : "hermes") === id),
        disabled: !!this.engineBusy || !!p.current,
        on: { click: () => { if ((direct ? "opencode" : "hermes") === id) return; this.engineBusy = true; this.d.send({ type: "team_engine", agent: p.id, engine: id }); this.render(); } } },
      h("b", label), h("small", desc)))),
      p.current ? h("p.tv-hint", T("Está trabajando: se puede cambiar cuando termine.")) : null);
  }

  dangerZone(p) {
    const box = h("section.tv-sec.tv-danger");
    const draw = (confirm) => {
      if (!confirm) {
        box.replaceChildren(...[h("h3.tv-label", T("Zona peligrosa")), this.btn(T`Dar de baja a ${display(p)}`, "tv-btn--danger tv-btn--wide", () => draw(true), { disabled: !!p.current }),
          p.current ? h("p.tv-hint", T("Está trabajando: esperá a que termine.")) : null].filter(Boolean));
        return;
      }
      const chk = h("input", { type: "checkbox" });
      const perm = h("input", { type: "checkbox" });
      const info = h("p"), folder = h("span"), go = this.btn("", "tv-btn--danger", (e) => {
        e.currentTarget.disabled = true; e.currentTarget.textContent = perm.checked ? T("Eliminando…") : T("Dando de baja…");
        this.d.send({ type: "team_delete", name: p.id, workspace: chk.checked, permanent: perm.checked });
      });
      const sync = () => {
        info.textContent = perm.checked
          ? T("Se borran su memoria, sus conversaciones y su configuración para siempre. No queda copia ni se puede restaurar.")
          : T("Se borran su memoria y sus conversaciones. Queda una copia 30 días en la papelera del equipo.");
        folder.textContent = perm.checked ? T` Borrar también su carpeta ~/equipo/${p.id}` : T` Mandar también su carpeta ~/equipo/${p.id} a la papelera`;
        go.textContent = perm.checked ? T("Sí, eliminar para siempre") : T("Sí, dar de baja");
      };
      perm.addEventListener("change", sync);
      sync();
      box.replaceChildren(h("h3.tv-label", T("Zona peligrosa")), info,
        h("label.tv-check", perm, T(" Eliminar definitivamente (sin papelera)")),
        h("label.tv-check", chk, folder),
        h("div.tv-actions", go, this.btn(T("Cancelar"), "", () => draw(false))));
    };
    draw(false);
    return box;
  }

  /** <select> con los modelos de OpenCode agrupados por servidor (con "predeterminado" opcional). */
  modelSelect(value, { withDefault = false, label = T("Modelo de OpenCode") } = {}) {
    const m = this.oc || {};
    const names = new Map([...(m.providers || []), ...(m.accounts || [])].map((p) => [p.id, p.name]));
    const groups = new Map();
    for (const id of m.models || []) { const g = id.split("/")[0]; if (!groups.has(g)) groups.set(g, []); groups.get(g).push(id); }
    const order = [...OC_GROUPS.map(([k]) => k), ...[...groups.keys()].filter((k) => !OC_GROUPS.some(([g]) => g === k))];
    return h("select.tv-input", { "aria-label": label },
      withDefault ? h("option", { value: "", selected: !value }, T`El predeterminado${m.model ? ` (${m.model})` : ""}`) : null,
      order.filter((g) => groups.has(g)).map((g) => h("optgroup", { label: (OC_GROUPS.find(([k]) => k === g) || [g, names.get(g) || g])[1] },
        groups.get(g).map((id) => h("option", { value: id, selected: id === value }, id.slice(g.length + 1))))));
  }

  testResult(model) {
    const r = this.ocResult;
    if (this.ocTesting === model) return h("p.tv-result", T`Probando ${model}… (puede tardar un minuto)`);
    if (!r || r.model !== model) return null;
    return h(`p.tv-result${r.ok ? ".is-ok" : ".is-bad"}`, r.ok ? T`✓ Respondió en ${String(r.took).replace(".", ",")} s.` : `✗ ${r.error}`);
  }

  test(model) {
    if (!model) model = this.oc?.model || "";
    if (!model) return;
    this.ocTesting = model;
    this.ocResult = null;
    this.d.send({ type: "opencode_test", model });
    this.render();
  }

  /** Modelos gratis de OpenCode: andan sin configurar nada. */
  freeSection(m) {
    const free = (m.models || []).filter((id) => id.startsWith("opencode/"));
    return this.section(T("Gratis de OpenCode"),
      h("p.tv-hint", free.length
        ? T`${free.length} ${free.length === 1 ? T("modelo") : T("modelos")} sin cuenta ni configuración: ${free.map((id) => id.slice(9)).join(", ")}. `
          + T("Corren en internet: el código de la tarea pasa por los servidores de OpenCode. Cambian seguido.")
        : T("No aparecen modelos gratis: OpenCode necesita salir a internet para verlos.")));
  }

  /** Cuentas en proveedores de internet: se pega la clave una vez; aparecen todos sus modelos. */
  accountsSection(m) {
    const have = new Set((m.accounts || []).map((a) => a.id));
    const count = (pid) => (m.models || []).filter((id) => id.startsWith(`${pid}/`)).length;
    const cards = (m.accounts || []).map((a) => h("div.tv-card.tv-server",
      h("div.tv-server__head", h("b", a.name), h("small", T`${count(a.id)} modelos`)),
      h("div.tv-actions", this.btn(T("Quitar"), "tv-btn--sm tv-btn--danger", (e) => {
        const b = e.currentTarget;
        if (!b.classList.contains("is-confirm")) { b.classList.add("is-confirm"); b.textContent = T("¿Quitar? Tocá de nuevo"); return; }
        b.disabled = true;
        this.d.send({ type: "opencode_account_remove", provider: a.id });
      }, { needs: "opencode_account_remove" }))));
    const left = (m.catalog || []).filter((c) => !have.has(c.id));
    const st = this.accDraft || (this.accDraft = { provider: left[0]?.id || "" });
    if (!left.some((c) => c.id === st.provider)) st.provider = left[0]?.id || "";
    const hint = h("p.tv-hint", (left.find((c) => c.id === st.provider) || {}).hint || "");
    const prov = h("select.tv-input", { "aria-label": T("Proveedor"), on: { change: (e) => { st.provider = e.target.value; hint.textContent = (left.find((c) => c.id === st.provider) || {}).hint || ""; } } },
      left.map((c) => h("option", { value: c.id, selected: c.id === st.provider }, c.name)));
    const key = h("input.tv-input", { "data-keep": "account-key", type: "password", autocomplete: "off", spellcheck: "false", placeholder: T("Pegá la clave (API key)"), maxLength: 400 });
    const add = left.length ? h("div.tv-card",
      h("p.tv-label", T("Agregar una cuenta")), prov, hint, key,
      h("div.tv-actions", this.btn(this.accBusy ? T("Guardando…") : T("Guardar"), "tv-btn--primary", () => {
        const k = key.value.trim();
        if (!st.provider) return;
        if (k.length < 8) { this.d.toast(T("Pegá la clave completa.")); key.focus(); return; }
        this.accBusy = true;
        this.d.send({ type: "opencode_account_add", provider: st.provider, key: k });
        key.value = "";
        this.render();
      }, { disabled: !!this.accBusy, needs: "opencode_account_add" }))) : null;
    return this.section(T("Tus cuentas"),
      h("p.tv-hint", T("Proveedores de internet donde tenés cuenta (OpenRouter, DeepSeek, Anthropic, OpenAI…). Pegás la clave una vez y ")
        + T("aparecen todos sus modelos para elegir. La clave queda guardada en el servidor y no se vuelve a mostrar; ")
        + T("OpenCode la usa adentro del entorno aislado de las tareas.")),
      cards.length ? h("div.tv-list", cards) : null,
      add);
  }

  // ------------------------------------------------------------ Ajustes (OpenCode)
  vSettings() {
    const m = this.oc;
    let body;
    if (!m) body = this.empty(T("Consultando OpenCode…"));
    else if (!m.available) body = this.empty(T("OpenCode no está instalado en esta máquina."));
    else if (m.error) body = this.empty(m.error);
    else {
      const def = this.modelSelect(m.model);
      body = [
        this.section(T("Modelo predeterminado para programar"),
          h("p.tv-hint", T("Lo usa cada agente que no tenga uno propio (se elige en su ficha), salvo que la tarea pida otro.")),
          def,
          h("div.tv-actions",
            this.btn(T("Usar este"), "tv-btn--primary", () => this.d.send({ type: "opencode_model", model: def.value })),
            this.btn(this.ocTesting === def.value ? T("Probando…") : T("Probar"), "", () => this.test(def.value), { disabled: !!this.ocTesting })),
          this.testResult(def.value)),
        this.section(T("Tus servidores"), ...this.nodesSection()),
        this.freeSection(m),
        this.accountsSection(m),
        this.btn(T("Actualizar la lista de modelos"), "tv-btn--sm", () => {
          this.nodesBusy = true; this.d.send({ type: "nodes", refresh: true }); this.d.send({ type: "opencode", refresh: true }); this.render();
        }),
      ];
    }
    const mode = this.data?.notify || "principal";
    const opts = [["principal", T`${mainName()} me lo cuenta`, T("En el chat, con voz si la tenés activada. Si está ocupada o hablás con otro agente, espera.")],
      ["toast", T("Solo un aviso"), T`Un cartelito arriba; ${mainName()} se entera en tu próximo mensaje.`],
      ["off", T("Nada"), T("Sin avisos. Lo ves en el Equipo cuando entres.")]];
    const notify = this.section(T("Cuando una tarea termina o se traba"),
      h("div.tv-pick.tv-pick--col", opts.map(([id, label, desc]) => h("button.tv-option", { type: "button", "aria-pressed": String(mode === id),
        on: { click: () => { if (this.data) this.data.notify = id; this.d.send({ type: "team_notify", mode: id }); this.render(); } } },
      h("b", label), h("small", desc)))));
    // una pantalla por tema (Más → Equipo): avisos, memoria, estadísticas o modelos para programar
    const page = this.page || "models";
    const ps = this.d.push || {};
    const device = this.section(T("Avisos en este dispositivo"),
      h("p.tv-hint", ps.supported ? T("Te llegan aunque la app esté cerrada: tareas que terminan o se traban, reuniones listas para escuchar.")
        : T("Este navegador no recibe avisos. En iPhone o iPad, instalá la app en la pantalla de inicio (Safari → Compartir → Agregar a inicio) y abrila desde ahí.")),
      ps.supported ? this.btn(ps.on ? T("Apagar los avisos acá") : T("Activar los avisos acá"), ps.on ? "" : "tv-btn--primary", () => this.d.pushToggle()) : null);
    if (page === "notify") return { title: T("Avisos de tareas"), body: [notify, device] };
    if (page === "memory") return { title: T("Memoria de trabajo"), body: [this.memorySection()].flat(), action: this.helpBtn("equipo", "6-memoria-de-trabajo-contexto") };
    if (page === "stats") return this.statsPage();
    if (page === "users") return { title: T("Cuentas y permisos"), body: [this.usersSection()].flat(), action: this.helpBtn("guia", "6-cuentas-y-roles") };
    if (page === "help") return this.vHelp();
    if (page === "voices") return this.vVoices();
    return { title: T("Modelos"), body: [body].flat(), action: this.helpBtn("equipo", "14-modelos-servidores-gratis-y-cuentas") };  // también "nodes"
  }

  // ------------------------------------------------------------ Ayuda (Más → Ayuda): las guías del proyecto
  setHelp(m) { this.help = m; this._helpHtml = new Map(); if (["settings", "doc"].includes(this.screen.kind)) this._soft(); }

  _askHelp() {
    if (!this.help && !this._helpAsked) { this._helpAsked = true; this.d.send({ type: "help" }); }
  }

  /** Botón «?» de la cabecera: abre la guía justo en la parte que explica esa pantalla. */
  helpBtn(doc, anchor = "", find = "") {
    return h("button.tv-icon.tv-help-q", { type: "button", "aria-label": T("Ayuda sobre esta pantalla"),
      on: { click: () => { this._askHelp(); this.push({ kind: "doc", id: doc, anchor, find }); } } }, "?");
  }

  helpLink(doc, anchor, find, label) {
    return h("button.tv-link.tv-help-link", { type: "button",
      on: { click: () => { this._askHelp(); this.push({ kind: "doc", id: doc, anchor, find }); } } }, label);
  }

  /** Lo que se busca, sin mayúsculas ni tildes. */
  _fold(t) { return t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }

  _helpSearch(q) {
    const want = this._fold(q.trim());
    const out = [];
    for (const d of this.help?.docs || []) {
      let head = { text: d.title, slug: "" };
      for (const line of d.text.split("\n")) {
        const hd = line.match(/^\s*#{1,6}\s+(.*?)\s*#*\s*$/);
        if (hd) head = { text: hd[1].replace(/[`*_]/g, ""), slug: headingSlug(hd[1]) };
        if (!this._fold(line).includes(want)) continue;
        const clean = line.replace(/^[\s#>*|-]+/, "").replace(/[`*_]/g, "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
        const at = this._fold(clean).indexOf(want);
        const from = Math.max(0, at - 50);
        out.push({ doc: d, head, snippet: (from ? "…" : "") + clean.slice(from, at + want.length + 90) + (clean.length > at + want.length + 90 ? "…" : "") });
        if (out.length >= 40) return out;
      }
    }
    return out;
  }

  vHelp() {
    this._askHelp();
    if (!this.help) return { title: T("Ayuda"), body: [this.empty(T("Cargando las guías…"))] };
    const q = this.helpQ || "";
    const input = h("input.tv-input.tv-help__search", { type: "search", value: q, placeholder: T("Buscar en la ayuda (ej. reasignar, firewall, modelos)"),
      "aria-label": T("Buscar en la ayuda"), on: { input: (e) => {
        this.helpQ = e.target.value;
        clearTimeout(this._helpT);
        this._helpT = setTimeout(() => { this.render(); const el = this.body.querySelector(".tv-help__search"); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } }, 250);
      } } });
    let list;
    if (q.trim().length >= 3) {
      const hits = this._helpSearch(q);
      list = hits.length ? h("div.tv-list", hits.map((r) => h("button.tv-card.tv-help__hit", { type: "button",
        on: { click: () => this.push({ kind: "doc", id: r.doc.id, anchor: r.head.slug, find: q.trim() }) } },
        h("small.tv-help__where", `${r.doc.title} · ${r.head.text}`), h("span", r.snippet))))
        : this.empty(T("No encontré nada con eso. Probá con otra palabra."));
    } else {
      list = h("div.tv-list", this.help.docs.map((d) => h("button.tv-card.tv-help__doc", { type: "button",
        on: { click: () => this.push({ kind: "doc", id: d.id }) } }, h("b", d.title), h("span.tv-hint", d.description))));
    }
    return { title: T("Ayuda"), body: [
      h("p.tv-hint", T("Las guías del proyecto, las mismas que vienen con el código: siempre al día con esta versión.")),
      input, list,
      this.help.manual && q.trim().length < 3 ? this.section(T("Manual ilustrado"),
        h("p.tv-hint", T("Todo el proyecto explicado con diagramas, en PDF.")),
        h("a.tv-btn.tv-btn--wide", { href: "/api/manual.pdf", target: "_blank", rel: "noopener" }, T("Abrir el manual (PDF)"))) : null,
    ] };
  }

  vDoc(s) {
    this._askHelp();
    const d = (this.help?.docs || []).find((x) => x.id === s.id);
    if (!this.help) return { title: T("Ayuda"), body: [this.empty(T("Cargando…"))] };
    if (!d) return { title: T("Ayuda"), body: [this.empty(T("Esa guía no está disponible para tu cuenta."))] };
    let html = this._helpHtml.get(d.id);
    if (!html) { html = renderMarkdownDoc(d.text, { links: true }); this._helpHtml.set(d.id, html); }
    const content = h("div.tv-md.tv-md--doc.tv-help__body", { html });
    // la sección pedida; si la guía está en otro idioma, la del mismo número («6-memoria…» y «6-working…»)
    const section = (root, anchor) => root.querySelector(`[id="h-${CSS.escape(anchor)}"]`)
      || (/^\d+-/.test(anchor) && root.querySelector(`h2[id^="h-${anchor.match(/^\d+-/)[0]}"]`)) || null;
    const go = (anchor) => section(this.body.querySelector(".tv-help__body") || content, anchor)?.scrollIntoView({ block: "start" });
    content.addEventListener("click", (e) => {
      const a = e.target.closest(".md-doclink");
      if (!a) return;
      e.preventDefault();
      const file = a.dataset.doc, anchor = a.dataset.anchor;
      const target = file ? (this.help.docs.find((x) => x.file === file) || null) : d;
      if (!target) return this.d.toast(file === "TECNICO.md" ? T("Esa guía es solo para el Dueño.") : T("Esa parte no está en la ayuda."));
      if (target.id === d.id) { if (anchor) go(anchor); return; }
      this.push({ kind: "doc", id: target.id, anchor });
    });
    const heads = [...d.text.matchAll(/^##\s+(.*?)\s*$/gm)].map((m) => m[1]).filter((t) => !/^(índice|contents)$/i.test(t.trim()));
    const toc = heads.length > 2 ? h("details.tv-fold.tv-help__toc", h("summary", T`Índice · ${heads.length}`),
      h("ol.tv-help__toclist", heads.map((t) => h("li", h("button.tv-link", { type: "button", on: { click: (e) => {
        e.currentTarget.closest("details").open = false; go(headingSlug(t)); } } }, t.replace(/^\d+\.\s*/, "").replace(/[`*_]/g, "")))))) : null;
    if (!s.placed && (s.anchor || s.find)) {             // al abrir: a la sección pedida (o a la primera vez que aparece lo buscado)
      s.placed = true;
      setTimeout(() => {                               // en lo que está en pantalla (un redibujo reemplaza el contenido)
        const now = this.body.querySelector(".tv-help__body") || content;
        const sec = s.anchor && section(now, s.anchor);
        const hit = s.find && [...now.querySelectorAll("h1,h2,h3,h4,p,li,td")].filter((x) => this._fold(x.textContent).includes(this._fold(s.find)));
        // lo buscado dentro de su sección (si no, la primera vez que aparece); si no, el título de la sección
        const el = (hit?.length && (sec ? hit.find((x) => sec.compareDocumentPosition(x) & Node.DOCUMENT_POSITION_FOLLOWING) : hit[0])) || sec || hit?.[0];
        if (el) { el.scrollIntoView({ block: "start" }); if (s.find) { el.classList.add("is-found"); setTimeout(() => el.classList.remove("is-found"), 2500); } }
      }, 30);
    }
    return { title: d.title, sub: d.file, body: [toc, content], keep: false };
  }

  // ------------------------------------------------------------ formularios
  form(kind, preset = {}) {
    const key = `form:${kind}`;
    if (Object.keys(preset).length || !this.drafts.has(key)) {
      this.drafts.set(key, { agent: "", project: kind === "task" ? this.lastProject || "" : "", title: "", body: "", model: "", parent: "", name: "", description: "", role: "dev", soul: "", ...preset });
    }
    this.push({ kind: "form", form: kind });
  }

  vForm(s) {
    const st = this.drafts.get(`form:${s.form}`) || {};
    const bind = (field) => (e) => { st[field] = e.target.value; if (e.target.tagName === "TEXTAREA") grow(e.target); };
    if (s.form === "import") return this.vImport(st);
    if (s.form === "project") {
      return {
        title: T("Nuevo proyecto"),
        body: [
          field(T("Nombre"), h("input.tv-input", { value: st.name, maxLength: 80, placeholder: T("ej. Inventario del taller"), autocomplete: "off", on: { input: bind("name") } })),
          field(T("Objetivo: ¿de qué se trata?"), h("textarea.tv-input", { rows: 4, value: st.description, maxLength: 1000, placeholder: T("Qué es y para quién, en una o dos frases. Es el rumbo del proyecto: lo leen los agentes en cada tarea."), on: { input: bind("description") } })),
          field(T("Fuera de alcance (opcional)"), h("textarea.tv-input", { rows: 2, value: st.fuera, maxLength: 1200, placeholder: T("Qué NO hacer. Ej.: nada de funciones nuevas sin pedirlas."), on: { input: bind("fuera") } })),
          field(T("Terminado cuando (opcional)"), h("textarea.tv-input", { rows: 2, value: st.terminado, maxLength: 800, placeholder: T("Cómo sería «listo». Ej.: funciona sin internet y tiene 5 ciudades."), on: { input: bind("terminado") } })),
          this.subagents.length ? field(T("¿Quiénes trabajan en él?"), h("div.tv-crew", this.subagents.map((a) => {
            const on = (st.members || []).includes(a.id);
            return h("button.tv-fchip", { type: "button", "aria-pressed": String(on), on: { click: () => {
              st.members = on ? st.members.filter((x) => x !== a.id) : [...(st.members || []), a.id];
              this.drafts.set(`form:${s.form}`, st); this.render();
            } } }, this.avatar(a, "sm"), display(a));
          })), T("Solo ellos reciben sus tareas y van a sus reuniones. Lo cambiás cuando quieras desde la ficha del proyecto.")) : null,
          field(T("Tipo"), h("div.tv-pick.tv-pick--col", [
            ["static", T("Web estática"), T("HTML, CSS y JavaScript, sin servidor. Guarda datos en el navegador.")],
            ["django", "Django + SQLite", T("App web con servidor, usuarios y base de datos persistente.")],
            ["flask", "Flask + SQLite", T("App web liviana con servidor y base de datos.")],
            ["fastapi", "FastAPI + SQLite", T("API (y web) con servidor y base de datos.")],
            ["docs", T("Investigación y documentos"), T("Informes con sus fuentes, para leer acá o descargar.")],
            ["cad", T("Piezas 3D y planos"), T("Piezas a medida: las ves en 3D y descargás el STL para imprimir. También planos 2D.")],
          ].map(([id, label, desc]) => h("button.tv-option", { type: "button", "aria-pressed": String(kindOf(st) === id),
            on: { click: () => { st.kind = id; this.drafts.set(`form:${s.form}`, st); this.render(); } } }, h("b", label), h("small", desc))))),
          !st.kind && kindOf(st) !== "static" ? h("p.tv-hint", T("Elegido por lo que dice el objetivo. Si no es así, tocá otro tipo.")) : null,
          h("p.tv-hint", ["static", "docs", "cad"].includes(kindOf(st))
            ? T("Se crea una carpeta con git en ~/equipo/proyectos. Todas las tareas del proyecto trabajan ahí y cada una queda como un cambio en el historial.")
            : T("Se crea la carpeta con git, las reglas del proyecto para los agentes (estructura, entorno virtual, base SQLite fuera de git) y la vista previa lista: al abrirla prepara sola el entorno, instala lo que falta y corre las migraciones.")),
        ],
        bar: this.btn(this.busy ? T("Creando…") : h("span", { html: T`${svg("plus")} Crear proyecto` }), "tv-btn--add tv-btn--wide", () => {
          if ((st.name || "").trim().length < 2) return this.d.toast(T("Poné un nombre de proyecto."));
          if (this.subagents.length && !(st.members || []).length) return this.d.toast(T("Elegí quiénes trabajan en el proyecto."));
          this.busy = true; this.render();
          this.d.send({ type: "team_project", name: st.name, description: st.description, kind: kindOf(st),
            fuera: st.fuera || "", terminado: st.terminado || "", members: st.members || [] });
        }, { disabled: this.busy }),
      };
    }
    if (s.form === "agent") {
      const roles = this.data?.roles || [];
      const role = roles.find((r) => r.id === st.role) || roles[0] || {};
      return {
        title: T("Nuevo subagente"),
        body: [
          field(T("Nombre"), h("input.tv-input", { value: st.name, maxLength: 24, placeholder: T("ej. lucia"), autocomplete: "off", autocapitalize: "none", on: { input: bind("name") } }),
            T("Minúsculas, sin acentos ni espacios. Así se llama su perfil en Hermes.")),
          field(T("Rol"), h("div.tv-pick.tv-pick--col", roles.map((r) => h("button.tv-option", { type: "button", "aria-pressed": String(r.id === st.role),
            on: { click: () => { st.role = r.id; st.description = r.description; st.soul = ""; this.render(); } } },
          h("b", r.label), r.description ? h("small", r.description) : null)))),
          field(T`Qué hace (para que ${mainName()} sepa qué encargarle)`, h("textarea.tv-input", { rows: 3, maxLength: 400, value: st.description ?? role.description ?? "", on: { input: bind("description") } })),
          h("details.tv-more", h("summary", T("Personalidad (avanzado)")),
            h("textarea.tv-input", { rows: 8, maxLength: 6000, value: st.soul || (role.soul || "").replaceAll("{name}", st.name || "{name}"), on: { input: bind("soul") } })),
          h("p.tv-hint", T`Nace con memoria propia y limpia (sin la de ${mainName()}) y su carpeta en ~/equipo.`),
        ],
        bar: this.btn(this.busy ? T("Creando…") : h("span", { html: T`${svg("plus")} Crear subagente` }), "tv-btn--add tv-btn--wide", () => {
          const name = (st.name || "").trim().toLowerCase();
          if (!/^[a-z][a-z0-9-]{1,23}$/.test(name)) return this.d.toast(T("Nombre: minúsculas, números y guiones; empieza con letra (2 a 24)."));
          this.busy = true; this.render();
          this.d.send({ type: "team_create", name, role: st.role, description: st.description ?? role.description, soul: (st.soul || role.soul || "").replaceAll("{name}", name) });
        }, { disabled: this.busy }),
      };
    }
    // nueva tarea: en un proyecto, solo su equipo
    const all = this.subagents;
    const crew = st.project ? new Set(this.crew(st.project)) : null;
    const subs = crew ? all.filter((p) => crew.has(p.id)) : all;
    if ((!st.agent || !subs.some((p) => p.id === st.agent)) && subs.length) st.agent = subs[0].id;
    const agentName = st.agent ? display(this.person(st.agent) || { id: st.agent }) : "";
    const projects = this.data?.projects || [];
    const parent = st.parent ? this.allTasks.find((t) => t.id === st.parent) : null;
    const models = this.oc?.models || [];
    st.then ??= [];
    const fixedProject = st.lockProject && st.project ? projects.find((p) => p.slug === st.project) : null;
    const agentPick = (value, set, small = false) => h(`div.tv-pick${small ? ".tv-pick--sm" : ""}`, subs.map((p) => h("button.tv-option.tv-option--agent",
      { type: "button", "aria-pressed": String(p.id === value), on: { click: () => { set(p.id); this.render(); } } },
      this.avatar(p, small ? "xs" : "sm"), h("span", h("b", display(p)), small ? null : h("small", p.current ? T("trabajando") : T("libre"))))));
    // Contarlo con tus palabras (o con la voz): el modelo principal arma el borrador y completa el formulario
    const d = this.drafting;
    const say = h("textarea.tv-input.tv-say__text", { rows: 3, maxLength: 3000, value: st.say || "",
      placeholder: T("ej. «Que Atlas agregue modo oscuro a la app y cuando termine que Cipher revise la seguridad»"),
      on: { input: (e) => { st.say = e.target.value; grow(e.target); } } });
    const mic = h(`button.tv-say__mic${d === "listening" ? ".is-on" : ""}`, { type: "button", "aria-label": d === "listening" ? T("Terminar de hablar") : T("Dictar"),
      title: d === "listening" ? T("Terminar de hablar") : T("Dictar"), disabled: d === "thinking",
      html: d === "listening" ? svg("stop") : '<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
      on: { click: () => this.dictate(st) } });
    const sayBox = h("section.tv-say",
      h("div.tv-say__head", h("b", T("Contalo con tus palabras")), h("small", T("o tocá el micrófono y hablá"))),
      h("div.tv-say__row", say, mic),
      voiceStatus(d, { level: this.d.dictation?.level, since: this.dictSince, heard: this.dictHeard,
        thinking: this.dictVoice ? T("Procesando lo que dijiste…") : T`${mainName()} está armando la tarea…` }),
      h("div.tv-say__foot",
        h("span.tv-hint", d ? "" : T("Completa abajo a quién, el título y el pedido, y los pasos que siguen. Revisalo antes de asignar.")),
        this.btn(d === "thinking" ? T("Armando…") : T("Armar la tarea"), "tv-btn--sm tv-btn--primary", () => this.draftFrom(st), { disabled: !!d })));
    const thenRows = st.then.map((x, i) => h("div.tv-then",
      h("div.tv-then__head", h("b", T`${i + 2}. Cuando termine lo anterior`),
        h("button.tv-icon", { type: "button", "aria-label": T("Quitar este paso"), title: T("Quitar"), html: svg("close"),
          on: { click: () => { st.then.splice(i, 1); this.render(); } } })),
      agentPick(x.agent, (id) => { x.agent = id; }, true),
      h("input.tv-input", { value: x.title || "", maxLength: 140, placeholder: T("Título"), autocomplete: "off", on: { input: (e) => { x.title = e.target.value; } } }),
      h("textarea.tv-input", { rows: 3, value: x.body || "", maxLength: 6000, placeholder: T("¿Qué tiene que hacer con lo que entregó el paso anterior?"),
        on: { input: (e) => { x.body = e.target.value; grow(e.target); } } })));
    const addThen = st.then.length < 3 && !st.parent ? h("button.tv-link.tv-then__add", { type: "button",
      on: { click: () => { st.then.push({ agent: subs.find((p) => p.id !== st.agent)?.id || st.agent, title: "", body: "" }); this.render(); } } },
      h("span", { html: svg("plus") }), T("Agregar un paso para cuando termine")) : null;
    return {
      title: st.parent ? T("Pedir cambios") : T("Nueva tarea"), sub: fixedProject ? T`en ${fixedProject.name}` : null,
      body: all.length ? [
        parent ? h("p.tv-hint", T`Sigue a la tarea «${parent.title}»: el agente ve lo que entregó.`) : null,
        st.parent ? null : sayBox,
        field(T("¿Para quién?"), subs.length ? agentPick(st.agent, (id) => { st.agent = id; })
          : h("p.tv-hint.tv-hint--err", T("Este proyecto no tiene a nadie en su equipo: sumalos desde su ficha."))),
        fixedProject ? null : field(T("Proyecto"), h("div.tv-pick", h("button.tv-option", { type: "button", "aria-pressed": String(!st.project), on: { click: () => { st.project = ""; this.render(); } } }, h("b", T("Suelta")), h("small", "carpeta propia")),
          projects.map((p) => h("button.tv-option", { type: "button", "aria-pressed": String(p.slug === st.project), on: { click: () => { st.project = p.slug; this.render(); } } }, h("b", p.name), h("small", T`${p.commits} cambios`))))),
        field(T("Título"), h("input.tv-input", { value: st.title, maxLength: 140, placeholder: T("Si lo dejás vacío, se usa el principio del pedido"), autocomplete: "off", on: { input: bind("title") } })),
        field(T("¿Qué tiene que hacer?"), h("textarea.tv-input.tv-input--long", { rows: 6, value: st.body, maxLength: 6000,
          placeholder: T("Explicalo como a una persona: qué querés, con qué datos y cómo se verifica."), on: { input: bind("body") } })),
        st.then.length ? h("div.tv-thens", thenRows) : null,
        addThen,
        models.length ? h("details.tv-more", h("summary", T("Modelo para programar (avanzado)")),
          h("select.tv-input", { on: { change: bind("model") } }, h("option", { value: "" }, T`El predeterminado${this.oc?.model ? ` (${this.oc.model})` : ""}`),
            models.filter((x) => x !== this.oc?.model).map((x) => h("option", { value: x, selected: x === st.model }, x)))) : null,
      ] : this.empty(T("Todavía no hay subagentes. Creá uno primero."), this.btn(h("span", { html: T`${svg("plus")} Nuevo subagente` }), "tv-btn--add", () => { this.stack.pop(); this.form("agent"); })),
      bar: all.length && subs.length ? this.btn(this.busy ? T("Asignando…") : h("span", { html: svg("plus") }, T` Asignar a ${agentName}${st.then.length ? T` (+${st.then.length} después)` : ""}`), "tv-btn--add tv-btn--wide", () => {
        const body = (st.body || "").trim();
        if (!body) return this.d.toast(T("Contá qué tiene que hacer (escribiendo arriba o con el micrófono)."));
        const title = (st.title || "").trim() || titleFrom(body);
        const then = st.then.map((x) => ({ agent: x.agent, title: (x.title || "").trim() || titleFrom(x.body || ""), body: (x.body || "").trim() }));
        if (then.some((x) => !x.body || !x.agent)) return this.d.toast(T("Completá a quién y qué tiene que hacer en cada paso que sigue (o quitalo)."));
        this.busy = true; this.render();
        this.lastProject = st.project || "";
        this.d.send({ type: "team_assign", agent: st.agent, title, body, model: st.model || "", parent: st.parent || "", project: st.project || "", then });
      }, { disabled: this.busy }) : null,
    };
  }

  // ------------------------------------------------------------ tarea dictada
  /** Micrófono del formulario: primer toque graba, segundo toque manda el audio para armar el borrador. */
  async dictate(st) {
    if (this.drafting === "listening") {
      const rec = await this.d.dictation?.stop();
      if (!rec) { this.drafting = null; return this.render(); }
      if (rec.duration < 0.6) { this.drafting = null; this.d.toast(T("Muy corto: hablá un poco más.")); return this.render(); }
      this.drafting = "thinking";
      this.draftFor = st;
      this.dictVoice = true; this.dictHeard = "";
      this.render();
      this.d.send({ type: "task_draft", data: rec.data, mime: rec.mime, project: st.lockProject ? st.project : "" });
      return;
    }
    if (this.drafting) return;
    try { await this.d.dictation.start(); }
    catch (e) { return this.d.toast(e?.name === "NotAllowedError" ? T("Permiso de micrófono denegado.") : T("No pude abrir el micrófono.")); }
    this.drafting = "listening";
    this.dictSince = Date.now(); this.dictHeard = "";
    this.render();
  }

  draftFrom(st) {
    const text = (st.say || "").trim();
    if (this.drafting) return;
    if (!text) return this.d.toast(T("Escribí arriba qué querés que haga el equipo, o tocá el micrófono."));
    this.drafting = "thinking"; this.dictVoice = false; this.dictHeard = "";
    this.draftFor = st;
    this.render();
    this.d.send({ type: "task_draft", text, project: st.lockProject ? st.project : "" });
  }

  /** Respuesta del servidor: lo que entendió (heard), y después el borrador o el error. */
  onDraft(m) {
    const st = this.draftFor;
    if (!st) return;
    if (m.heard != null) { st.say = m.heard; this.dictHeard = m.heard; return this._soft(); }
    this.drafting = null;
    if (m.error) { this.d.toast(m.error, 6000); return this.render(); }
    const [first, ...rest] = m.draft?.steps || [];
    if (first) {
      Object.assign(st, { agent: first.agent || st.agent, title: first.title, body: first.body });
      st.then = rest.map((x) => ({ ...x }));
      if (!st.lockProject && m.draft.project) st.project = m.draft.project;
      this.d.toast(rest.length ? T`Listo: ${rest.length + 1} pasos. Revisalos y asigná.` : T("Listo: revisalo y asigná."));
    }
    this.render();
  }
}

/** Título a partir del pedido: la primera frase, corta. */
function titleFrom(text) {
  const first = String(text || "").trim().split(/(?<=[.!?])\s|\n/)[0] || "";
  return first.length > 80 ? `${first.slice(0, 77).trimEnd()}…` : first.replace(/[.!?]$/, "");
}


function field(label, control, hint) {
  // label solo para un campo de texto: con botones adentro, tocar el título apretaría el primero
  const tag = /^(INPUT|TEXTAREA|SELECT)$/.test(control.tagName) ? "label" : "div";
  return h(`${tag}.tv-field`, h("span.tv-field__label", label), control, hint ? h("span.tv-hint", hint) : null);
}

function grow(t) {
  t.style.height = "auto";
  t.style.height = `${Math.min(t.scrollHeight + 2, window.innerHeight * 0.5)}px`;
}

function size(n) {
  if (n == null) return "";
  return n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`;
}

installMeeting(TeamView, { h, svg, display, hue, mainName });
installVoices(TeamView, { h, svg, display, mainName, field });
installUsage(TeamView, { h, svg, display });
installProjectAuto(TeamView, { h, svg, display, grow, mainName });
