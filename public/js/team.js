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
import { installMinutes } from "./minutes.js";
import { IDEAS, installIdeas } from "./ideas.js";
import { installData } from "./data.js";
import { installInUse } from "./inuse.js";
import { installSkills } from "./skills.js";
import { installVoices } from "./voices.js";
import { installUsage } from "./usage.js";
import { installCrew } from "./crew.js";
import { installProjects } from "./projects.js";
import { installModelTrack } from "./modeltrack.js";
import { installTerminal } from "./terminal.js";
import { installSettings } from "./settings.js";
import { installConfig } from "./config.js";
import { installLocalModel } from "./localmodel.js";
import { installBackups } from "./backups.js";
import { can, applyNeeds, terminalWho } from "./perms.js";
import { backupsView, codeAttrs, setupView } from "./twofactor.js";
import { voiceStatus } from "./voicefx.js";
import { skeleton } from "./skeleton.js";
import { AGENT_ROLE, PICK_ICONS, iconOf, roleIcon, roleOf, roleSvg } from "./roles.js";

const STATUS = {
  running: [T("Trabajando"), "run"], claimed: [T("Arrancando"), "run"], ready: [T("En cola"), "wait"], todo: [T("En cola"), "wait"],
  waiting: [T("Espera lugar"), "wait"], checking: [T("Verificando"), "run"],
  triage: [T("Por definir"), "bad"], scheduled: [T("Programada"), "wait"], review: [T("A revisar"), "review"],
  blocked: [T("Bloqueada"), "bad"], paused: [T("Pausada"), "muted"], done: [T("Hecha"), "ok"], archived: [T("Archivada"), "muted"], failed: [T("Falló"), "bad"],
};
const ACTIVE = new Set(["running", "claimed", "ready", "todo", "triage", "scheduled", "review", "blocked"]);
const WORKING = new Set(["running", "claimed"]);
const MORE_TABS = new Map([["notes", () => T("Notas")], ["usage", () => T("Consumo")], ["settings", () => T("Ajustes")]]);     // pantallas de un proyecto a las que se entra desde Más
const REASSIGNABLE = new Set(["todo", "ready", "scheduled", "blocked", "triage"]);
/** Esperan una decisión tuya. "triage" = Hermes la apartó porque se bloqueó dos veces por lo mismo. */
const NEEDS_YOU = new Set(["review", "blocked", "triage"]);
/** Espera una decisión tuya (las que OpenCode está revisando antes de arrancar, no: se liberan solas). */
const needsYou = (t) => NEEDS_YOU.has(t.status);
/** Qué pastilla lleva una tarea. */
const projectKinds = () => [
  ["static", T("Web estática"), T("HTML, CSS y JavaScript, sin servidor. Guarda datos en el navegador.")],
  ["app", T("Aplicación"), T("Guarda datos, con cuentas o para varias personas. En TypeScript, con su propia base Postgres; también para mapas.")],
  ["django", "Django + Postgres", T("App web con servidor, usuarios y base de datos persistente.")],
  ["flask", "Flask + Postgres", T("App web liviana con servidor y base de datos.")],
  ["fastapi", "FastAPI + Postgres", T("API (y web) con servidor y base de datos.")],
  ["console", T("Programa de consola"), T("Se ejecuta en una terminal: un comando, un script, un ejercicio o un algoritmo. En C, Python, Bash, Rust, Go…")],
  ["docs", T("Investigación y documentos"), T("Informes con sus fuentes, para leer acá o descargar.")],
  ["cad", T("Piezas 3D y planos"), T("Piezas a medida: las ves en 3D y descargás el STL para imprimir. También planos 2D.")],
  ["house", T("Planos de casas"), T("Decís los ambientes y sus medidas: planos en PDF y DXF, y la maqueta en 3D. Es un anteproyecto, para charlar con un profesional.")],
];
const CONSOLE_WORDS = /\b(consola|l[ií]nea de comandos?|command[- ]line|cli|script|algoritmo|algorithm|hola mundo|hello world|(en|por|desde|para|in|from|for) (la |una |the |a )?terminal)\b/i;
const CONSOLE_LANGS = /\b((en|in) (c|go)(?![\w+#])|c\+\+|c#|(csharp|dotnet|rust|golang|java|bash|perl|lua|ruby|php|python)(?!\w))|(^|\W)\.net\b/i;
// Tipo de proyecto: el elegido o, si no se tocó, el que nombra el objetivo ("una app en Flask…").
const APP_WORDS = /(^|[^\wáéíóú])(typescript|express|postgres\w*|postgis|bases? de datos|database|backend|login|iniciar sesi[oó]n|cuentas? de usuarios?|usuarios|clientes|inventario|stock|turnos|reservas|facturas|facturaci[oó]n|pedidos|gps|geolocali\w+|geoposici\w+|(seguimiento|rastreo) de|tracking|users|customers|inventory|bookings?|invoices|orders)(?![\wáéíóú])/i;
const kindOf = (st) => st.kind || (/\bdjango\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "django"
  : /\bfastapi\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "fastapi"
  : /\bflask\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "flask"
  : /\b(planos?|planta|plan[oi]metr[ií]a|maqueta|floor ?plans?)\b.{0,40}\b(casas?|viviendas?|departamentos?|caba[nñ]as?|d[uú]plex|houses?|apartments?)\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "house"
  : /\b(cad|stl|openscad|dxf|impresi[oó]n 3d|impresora 3d|imprimir en 3d|piezas? 3d|3d print\w*)\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "cad"
  : /^\W*(investigar|investigaci[oó]n|informe|documentaci[oó]n|research|report)\b/i.test(`${st.name || ""} ${st.description || ""}`) ? "docs"
  : CONSOLE_WORDS.test(`${st.name || ""} ${st.description || ""}`) || (CONSOLE_LANGS.test(`${st.name || ""} ${st.description || ""}`) && !/(^|[^\wáéíóú])(web|p[aá]gina|sitio|website|site)(?![\wáéíóú])/i.test(`${st.name || ""} ${st.description || ""}`)) ? "console" : APP_WORDS.test(`${st.name || ""} ${st.description || ""}`) ? "app" : "static");
const IMAGE = /\.(svg|png|jpe?g|webp|gif)$/i;
const MIME = { pdf: "application/pdf", stl: "model/stl", svg: "image/svg+xml", dxf: "image/vnd.dxf", png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg",
  webp: "image/webp", gif: "image/gif", csv: "text/csv", md: "text/markdown", txt: "text/plain" };
const mimeOf = (path) => MIME[path.split(".").pop().toLowerCase()] || "application/octet-stream";
const fileUrl = (slug, path) => `/api/project/${encodeURIComponent(slug)}/file?path=${encodeURIComponent(path)}`;
/** Una tomada puede estar esperando lugar en el servidor o verificándose: lo dice el servidor en `now`, igual para todas las pantallas. */
const pillOf = (t) => (t.paused ? "paused" : WORKING.has(t.status) && t.now?.kind === "wait" ? "waiting" : WORKING.has(t.status) && t.now?.kind === "check" ? "checking" : t.status);
const waitText = (t) => (!t.paused && t.now?.kind === "wait" && (WORKING.has(t.status) || t.status === "ready") ? t.now.text : "");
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
  terminal: '<path d="M3 5h18v14H3zM7 9l3 3-3 3M12.5 15H17"/>',
  spark: '<path d="M12 3.5l2 6.5 6.5 2-6.5 2-2 6.5-2-6.5-6.5-2 6.5-2z"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  reload: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/>',
  ext: '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v6H4V6h6"/>',
  power: '<path d="M12 3v9"/><path d="M6.3 7.3a8 8 0 1 0 11.4 0"/>',
  upload: '<path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v4h16v-4"/>',
  box: '<path d="M3 7h18v4H3z"/><path d="M5 11v9h14v-9M10 15h4"/>',
  pencil: '<path d="M4 20l1-4.5L16.5 4 20 7.5 8.5 19zM14 6.5l3.5 3.5"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="1"/>',
  note: '<path d="M5 4h14v11l-5 5H5z"/><path d="M14 20v-5h5M8.5 9h7M8.5 12.5h4"/>',
  code: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14"/>',
  dots: '<path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="3"/>',
  bars: '<path d="M5 20v-7M12 20V5M19 20v-10"/>',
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

/** Lo que el servidor contesta con team_done: puede tardar unos segundos. */
const SLOW = new Set(["team_assign", "team_role", "team_queue", "team_request", "team_create", "team_delete", "team_restore", "team_purge", "team_project", "team_project_action"]);

export class TeamView {
  /** deps: { send, toast, onClose() } */
  constructor(root, deps) {
    this.root = root;
    this.d = Object.assign(Object.create(deps), { send: (msg) => this._send(deps, msg) });
    this.data = null;
    this.oc = null;
    this.ctx = null;                 // contexto por modelo y cómo le fue con cada uno
    this.ctxDraft = new Map();       // slider movido y todavía sin soltar
    this.requests = [];
    this.tab = "home";
    this.stack = [];                 // pantallas apiladas sobre la pestaña: {kind, id, …}
    this.left = new Map();           // sección → cómo quedó al irse a otra ({stack, page}): al volver con la barra se sigue ahí
    this.tasks = new Map();          // detalle de tareas (bajo pedido)
    this.optim = new Map();          // id → {patch, comment, draft, ok}: cambios mostrados antes de que Hermes los confirme
    this.projects = new Map();       // detalle de proyectos
    this.filter = { status: "active", agent: "" };
    this.projectTab = new Map();     // pestaña elegida en cada proyecto
    this.drafts = new Map();         // texto escrito (sobrevive a los refrescos)
    for (const [k, st] of Object.entries(this.d.store?.get("taskDrafts", null) || {})) {      // tareas a medio armar: también a una recarga
      if (k.startsWith("form:task") && st && Date.now() - (st.at || 0) < 14 * 86400e3) this.drafts.set(k, { ...st, then: Array.isArray(st.then) ? st.then : [] });
    }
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

  /** Manda al servidor. Lo que tarda deja su botón «esperando» hasta que llegue la respuesta; sin conexión, nada queda trabado. */
  _send(deps, msg) {
    const sent = deps.send(msg);
    if (!SLOW.has(msg.type) || msg.action === "members") return sent;
    if (sent === false) {
      this.busy = false; this.prjBusy = null; this.assigning = this.sentTask = null;
      queueMicrotask(() => this.render());
    } else if (this._tap && performance.now() - this._tap.at < 800) {
      this._wait = this._tap;
      clearTimeout(this._waitTimer);
      this._waitTimer = setTimeout(() => { this._wait = null; this._soft(); }, 60000);
      queueMicrotask(() => this._markWait());
    }
    return sent;
  }

  _markWait() {
    const w = this._wait;
    if (!w || w.key !== this._key()) return;
    const b = [...this.root.querySelectorAll(".tv-btn")].find((x) => x.textContent === w.text && !x.disabled);
    if (b) { b.setAttribute("aria-busy", "true"); b.disabled = true; }
  }

  /** Volvió la conexión: lo que había quedado a mitad de camino se retoma o se suelta. */
  online() {
    if (this.assigning) return this.d.send(this.assigning);           // misma clave: si ya se había creado, solo lo confirma
    if (this.drafting === "thinking") { this.drafting = null; this.d.toast(T("Se cortó la conexión mientras se armaba: probá de nuevo."), 5000); }
    this._wait = null; this.busy = false; this.prjBusy = null;
    if (this.term?.asked) this.term.ask();                            // el programa siguió andando: se retoma donde iba
    this._soft();
  }

  /** Va creando las tareas: se cuenta en el botón. */
  onProgress(m) {
    if (m.action !== "team_assign" || !this.busy) return;
    this.assignAt = m;
    if (this.screen.form === "task") this.render();
  }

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
    // qué botón se tocó: si manda algo al servidor, queda esperando a la vista y no se puede tocar de nuevo
    this.root.addEventListener("click", (e) => {
      const b = e.target.closest?.("button");
      if (b?.getAttribute("aria-busy") === "true") { e.stopPropagation(); e.preventDefault(); return; }
      this._tap = b ? { key: this._key(), text: b.textContent, at: performance.now() } : null;
    }, true);
    this.root.addEventListener("focusout", () => setTimeout(() => { if (this.pendingRender && !this._typing()) this.render(); }, 60));
    this.root.addEventListener("keydown", (e) => { if (e.key === "Escape") this.back(); });
    this.body.addEventListener("input", () => { if (this.screen.form === "task") this._keepTasks(); });
  }

  /** `keep`: volver a la sección como estaba. Sin eso (un aviso, un atajo), se abre en su portada. */
  open(tab, keep = false) {
    if (this.isOpen && tab !== this.tab) this._stow();
    this.root.hidden = false;
    document.body.classList.add("team-open");
    this._leaveTask();
    let again = "";
    if (tab) {
      const was = this.left.get(tab), back = keep && was && (tab !== "settings" || was.page === this.page) ? was.stack : [];
      this.left.delete(tab);
      this.tab = tab;
      this.stack = back;
      if (this.term?.tab === tab && !back.some((x) => x.kind === "terminal")) this._closeTerm();
      if (this.screen.kind === "terminal") {
        if (this.term?.slug === this.screen.id && this.term.tool === this.screen.tool) this._termBack(); else again = this.stack.pop();    // se abrió otra mientras tanto: se vuelve a esta
      }
    }
    this.d.send({ type: "team", have: this.data?.sig || "" });
    this.d.send({ type: "opencode" });
    this._again();
    if (can("term_list")) this.d.send({ type: "term_list" });
    if (this.tab === "settings") {                       // lo de cada pantalla, al día
      this.mainAsk = this.spreadAsk = false;
      this.d.send({ type: "team_context" });
      if (["servers", "updates"].includes(this.page)) this.cfgAsk();
      if (["main", "models"].includes(this.page || "models")) { this._nodesAsked = true; this.d.send({ type: "nodes" }); }
      if (["main", "voices"].includes(this.page)) { this._voxAsked = true; this.d.send({ type: "voices" }); }
    }
    clearInterval(this.timer);
    this.timer = setInterval(() => this.isOpen && this.d.send({ type: "team", have: this.data?.sig || "" }), 8000);
    this.render();
    if (again) this.openTool(again.id, again.tool);
  }

  /** Se va a otra sección: esta queda como está, y la terminal sigue recibiendo lo que muestra el programa. */
  _stow() {
    this._saveScroll();
    this.left.set(this.tab, { stack: this.stack, page: this.page });
  }

  close() {
    this._leaveTask();
    if (this.isOpen) this._stow();
    if (this._watching) { this.d.send({ type: "team_watch", on: false }); this._watching = null; }
    this._borrowed(false);
    this._lastKey = null;
    this.root.hidden = true;
    this._termBig();
    document.body.classList.remove("team-open");
    clearInterval(this.timer);
    this.d.onClose?.();
  }

  go(tab) {
    this._saveScroll();
    if (this.tab === tab && !this.stack.length) { this.body.scrollTo({ top: 0, behavior: "smooth" }); return; }
    this._leaveTask();
    if (this.term?.tab === tab) this._closeTerm();
    this.tab = tab;
    this.stack = [];
    if (tab === "settings") { this.d.send({ type: "opencode" }); this.d.send({ type: "team_context" }); }
    this.render(true);
  }

  push(screen) {
    this._saveScroll();
    this.delConfirm = null;
    this.reassign = null;
    this.stack.push(screen);
    if (screen.kind === "task") this.d.send({ type: "team_task_detail", id: screen.id });
    if (screen.kind === "project") { this.d.send({ type: "team_project_detail", slug: screen.id }); if (can("term_list")) this.d.send({ type: "term_list" }); }
    if (screen.kind === "preview") this.d.send({ type: "preview_open", slug: screen.id, version: screen.version || "" });
    if (screen.kind === "file") this.d.send({ type: "project_file", slug: screen.id, path: screen.path, version: screen.version || "" });
    if (screen.kind === "diff") this.d.send({ type: "project_diff", slug: screen.id, hash: screen.hash });
    if (screen.kind === "logs") this.d.send({ type: "preview_logs", slug: screen.id });
    this.render(true);
  }

  back() {
    if (this.term?.big && this.screen.kind === "terminal") return this._termBig(false);
    this.delConfirm = null;
    this.reassign = null;
    if (!this.stack.length) return this.d.embedded ? this.d.onRootBack?.() : this.close();
    if (this.screen.kind === "project" && MORE_TABS.has(this.projectTab.get(this.screen.id))) { this.projectTab.set(this.screen.id, "more"); return this.renderTab(); }
    if (this.screen.kind === "preview") this._frame = null;
    if (this.screen.kind === "terminal") this._closeTerm();
    this._leaveTask();
    this.stack.pop();
    this._again();
    this.render();
  }

  /** De vuelta en un proyecto: en la terminal pudo cambiar algo. */
  _again() { if (this.screen.kind === "project") this.d.send({ type: "team_project_detail", slug: this.screen.id }); }

  get screen() { return this.stack[this.stack.length - 1] || { kind: this.tab }; }
  _key() { const s = this.screen; return `${s.kind}:${s.id || (s.kind === "settings" ? `${this.page}${this.page === "main" ? this.mainTab || "" : ""}` : "")}`; }
  _saveScroll() { this.scroll.set(this._key(), this.body.scrollTop); }
  _typing() {
    const a = document.activeElement;
    return this.root.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName);
  }

  // ------------------------------------------------------------ datos del servidor
  update(m) {
    if (m.same) { if (!this.data) return this.d.send({ type: "team" }); m = this.data; }      // no cambió nada: vale lo que ya estaba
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
  setOpenCode(m) { this.oc = m; this.accBusy = false; if (["settings", "model"].includes(this.screen.kind)) this._soft(); }
  setContext(m) {
    if (m.error) { this.d.toast?.(T`No se pudo: ${m.error}`); this.ctxDraft.clear(); }
    else { this.ctx = m; this.ctxDraft.clear(); if (m.message) this.d.toast?.(m.message); }
    if (["settings", "model"].includes(this.screen.kind)) this._soft();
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
      if (did === "tfa_begin") Object.assign(st, { setup: m.tfa_setup, cur: "", code: "", error: "" });
      else if (["user_add", "user_remove", "user_password", "me_password", "tfa_off"].includes(did)) { this.acct = null; this.stack.pop(); }
      else Object.assign(st, { label: "", revoke: null, error: "" });
      this.render();
      return;
    }
    if (here || this.screen.kind === "settings") this._soft();
  }

  setNodes(m) {
    this.nodesBusy = false;
    this.nodeCheck = "";
    const loading = this.loadSt?.busy;
    if (loading && (m.failed === "node_load" || (!m.error && m.message))) this.loadSt = m.error ? { ...this.loadSt, busy: false, error: m.error } : null;
    if (m.error) { this.d.toast?.(T`No se pudo: ${m.error}`); }
    else {
      this.nodes = m.nodes || [];
      this.nodesCap = m.capacity || this.nodesCap;
      this.vision = m.vision || this.vision;
      this.mainNow = m.main || this.mainNow;
      this.tests = m.tests || this.tests;
      if (m.message) {
        this.d.toast?.(m.message);
        if (this.nodeForm && this.screen.kind === "serveradd" && this.screen.what === "models") { this.stack.pop(); this.render(); }
        this.nodeForm = null;
        const at = this.screen;                      // se quitó el que se estaba mirando: a la lista
        if (at.kind === "server" && at.id.startsWith("node:") && !this.nodes.some((n) => `node:${n.url}` === at.id)) { this.stack.pop(); this.render(); }
      }
    }
    if (["settings", "agent", "model", "server", "serveradd"].includes(this.screen.kind)) this._soft();
    this.d.overview?.();
  }
  setTask(id, t) { if (t) this.tasks.set(id, t); if (t && this.optim.get(id)?.ok) this.optim.delete(id); if (this.screen.kind === "task" && this.screen.id === id) this._soft(); }
  setProject(slug, p) { if (p) this.projects.set(slug, p); if (this.screen.kind === "project" && this.screen.id === slug) this._soft(); }

  /** Respuestas de vista previa y visor de código. */
  onProjectMsg(m) {
    if (m.error) this.d.toast(m.error, 6000);
    const p = this.projects.get(m.slug);
    if (m.preview && p) p.preview = m.preview;
    if (m.log != null) this.logs.set(m.slug, m.log);
    if (m.type === "project_photo") { this.photoBusy = null; if (p && m.photos) p.photos = m.photos; }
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
      const wanted = this._tryOpen === m.slug;
      this._tryOpen = null;
      if (m.url && !m.error) {
        this.previews.set(m.slug, { url: m.url, at: Date.now() });
        if (wanted && this.isOpen && this.screen.kind === "project" && this.screen.id === m.slug) this.push({ kind: "preview", id: m.slug, version: "" });
        else this.d.toast(T("La app está prendida."));
      }
    }
    if (m.type === "preview_stop") this.d.toast(T("La app se apagó."));
    if (m.type === "project_tree" && m.items) this.trees.set(`${m.slug}:${m.path}`, m.items);
    if (m.type === "project_file" && m.file) this.readyFiles?.clear();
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
    clearTimeout(this._ocTimer);
    // el botón está en la pantalla del agente; el desplegable que quedó con el foco no es «escribiendo»
    if (document.activeElement?.tagName === "SELECT" && this.isOpen) this.render(); else this._soft();
  }

  /** Se cambió algo en pantalla antes de que el servidor lo confirme: la próxima vez, que mande todo (si falló, se corrige). */
  _dirty() { if (this.data) this.data.sig = ""; }

  /** Resultado de una acción (team_done). Devuelve true si no hace falta avisar (ya se mostró al tocar). */
  done(m) {
    this._dirty();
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
    this._wait = this.assignAt = null;
    if (m.action === "team_assign") this.assigning = null;
    if (!m.ok && m.action === "team_assign") this.sentTask = null;      // no salió: sigue sin asignar
    this.roleBusy = false;
    this.roleAsk = null;
    if (m.action === "opencode_account_add") this.accBusy = false;
    if (m.ok) {
      const s = this.screen;
      if (m.action === "team_assign") {              // ya asignada: su borrador se va, aunque se esté mirando otra pantalla
        const sent = this.sentTask;
        this.sentTask = null;
        if (sent) this.drafts.delete(sent);
        this._keepTasks();
        if (s.form === "task" && s.key === sent) {
          this.stack.pop();
          if (this.screen.kind === "project") this.projectTab.set(this.screen.id, "tasks");       // ahí se ven las nuevas
        }
      } else if (s.kind === "form" && s.form !== "task") {
        const made = this.drafts.get(`form:${s.form}`);
        this.drafts.delete(`form:${s.form}`);
        this.stack.pop();
        if (m.action === "team_project" && m.id) {
          this.projTab = "active";
          this.push({ kind: "project", id: m.id });
          if (made?.begin) this.firstTasks(m.id, made);
        }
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
        if (this.prjBusy === "rename") this.drafts.delete(`name:${s.id}`);
        if (this.prjBusy === "delete") { this.projects.delete(s.id); this.stack.pop(); }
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
  /** A quiénes se le puede pasar una tarea: los demás agentes y, si es de un proyecto, los de su equipo. */
  reassignTargets(t) {
    const inPrj = t.project ? new Set(this.crew(t.project)) : null;
    return this.subagents.filter((a) => a.id !== t.assignee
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
    this._dirty();
    this.d.send({ type: "team_project_action", slug, action: "members", agent: id, add });
    this.render();
  }
  projectName(slug) { return slug === IDEAS ? T("Ideas para proyectos nuevos") : (this.data?.projects || []).find((p) => p.slug === slug)?.name || slug; }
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
      project: () => this.vProject(s), task: () => this.vTask(s), preview: () => this.vPreview(s), terminal: () => this.vTerminal(s),
      file: () => this.vFile(s), diff: () => this.vDiff(s), logs: () => this.vLogs(s), agent: () => this.vAgent(s), settings: () => this.vSettings(), model: () => this.vModel(s),
      doc: () => this.vDoc(s), account: () => this.vAccount(), voice: () => this.vVoice(s), skill: () => this.vSkill(s), skilladd: () => this.vSkillAdd(),
      form: () => this.vForm(s), live: () => this.vLive(s), meeting: () => this.vMeeting(s),
      projectai: () => this.vProjectAI(s), localmodel: () => this.vLocalModel(s), localone: () => this.vLocalOne(s), localset: () => this.vLocalSet(s), recover: () => this.vRecover(s), bases: () => this.vBases(s), base: () => this.vBase(s), basetable: () => this.vBaseTable(s), inuse: () => this.vInUse(s), inuseset: () => this.vInUseSetup(s), inusewhere: () => this.vInUseWhere(s), server: () => this.vServer(s), serveradd: () => this.vServerAdd(s), inushare: () => this.vInUseShare(s),
      minutes: () => this.vMinutes(s), minute: () => this.vMinute(s),
    }[s.kind];
    const out = fn ? fn() : { title: T("Equipo"), body: [] };
    // misma pantalla redibujada (sondeo cada 8 s, detalle que llega…): quedarse donde estaba el scroll
    const key = this._key(), same = !fresh && key === this._lastKey;
    const keepY = this.body.scrollTop;
    const waited = same && !!this.body.querySelector(".skl");
    const typed = same ? new Map([...this.body.querySelectorAll("[data-keep]")].map((el) => [el.dataset.keep, el.value])) : null;
    const keepX = same ? [...this.body.querySelectorAll(".tv-code, .tv-md pre, .tv-md table")].map((el) => el.scrollLeft) : [];
    this._lastKey = key;
    if (["home", "projects", "tasks", "project"].includes(s.kind)) {
      const list = [out.body].flat(), at = s.kind === "home" && this.data ? 1 : 0;      // en Equipo, debajo de las pestañas
      out.body = [...list.slice(0, at), this.pendingTasks(), ...list.slice(at)];
    }
    if (s.form === "task") {                         // se puede asignar ya: los agentes esperan a que esté el lenguaje
      const pv = this.projects.get(this.drafts.get(s.key)?.project)?.preview;
      if (pv?.missing) out.body = [this.languageCard(pv), out.body];
    }
    this._head(out.title, out.sub, out.action);
    if (!(out.keep && this.body.contains([out.body].flat()[0]))) {
      // lo desplegado sigue desplegado al redibujar (antes, el sondeo de cada 8 s lo cerraba)
      const opened = same ? new Set([...this.body.querySelectorAll("details[open]")].map(foldKey)) : null;
      this.body.replaceChildren(...[out.body].flat(3).filter(Boolean));
      if (typed?.size) this.body.querySelectorAll("[data-keep]").forEach((el) => { if (typed.has(el.dataset.keep)) el.value = typed.get(el.dataset.keep); });
      if (opened?.size) this.body.querySelectorAll("details").forEach((d) => { if (opened.has(foldKey(d))) d.open = true; });
      this.bar.replaceChildren(...[out.bar || []].flat().filter(Boolean));
    }
    this._markWait();
    this._termBig();
    this.root.dataset.busy = this.busy && s.kind === "form" ? "1" : "";           // mientras se crea, el formulario no se toca
    // llegó lo que se esperaba: entra suave en lugar de las siluetas
    const arrived = waited && !this.body.querySelector(".skl");
    if (arrived) { this.body.classList.add("is-arriving"); setTimeout(() => this.body.classList.remove("is-arriving"), 300); }
    this.root.dataset.bar = out.bar ? "1" : "";
    this.root.dataset.cfg = this.tab === "settings" || ["server", "serveradd"].includes(s.kind) ? "1" : "";      // Más: listas agrupadas, como Sistema
    this._borrowed();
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

  /** La cara y la memoria del agente principal viven en main.js: se prestan a su pantalla mientras está a la vista. */
  _borrowed(open = true) {
    this._mnLeave(open);
    for (const x of [this.d.face, this.d.memory]) x?.sync(open && this.body.contains(x.box));
    const sys = this.d.system;
    if (sys) sys.sync(open && Object.values(sys.box).some((b) => this.body.contains(b)));
  }

  /** Cambió la pestaña de adentro de la pantalla: la barra de pestañas queda donde estaba, sin saltar arriba. */
  renderTab(bar = ".tv-seg", go = false) {
    this._tabGo = go;             // se eligió desde otro lado (no tocando la pestaña): llevar hasta ella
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
        const at = Math.max(0, Math.ceil(bar.getBoundingClientRect().top - b.getBoundingClientRect().top - stuck));
        y = this._tabGo ? at : Math.min(y, at);
      }
      this._tabGo = false;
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
    const id = p?.id || "?", who = p?.class ? p : this.person(id);       // el color es de cada agente; el dibujo, de su rol
    const a = h(`span.tv-av${size ? `.tv-av--${size}` : ""}${p?.main ? ".is-main" : ""}`, { "aria-hidden": "true" },
      p?.main ? "★" : who?.class ? h("span.tv-av__i", { html: iconOf(who) }) : (id[0] || "?").toUpperCase());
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
  /** «Nueva tarea», escrito y siempre a mano, abajo. */
  newTaskBtn(preset) {
    return this.btn(h("span", { html: svg("plus") }, T("Nueva tarea")), "tv-btn--add tv-btn--wide", () => this.form("task", preset), { needs: "team_assign" });
  }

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
    const waiting = attrs.disabled && /…$/.test(label?.textContent ?? label);          // «Creando…»: con la ruedita
    return h(`button.tv-btn${cls ? `.${cls.split(" ").join(".")}` : ""}`, { type: "button", ...attrs, ...(waiting ? { "aria-busy": "true" } : {}), on: { click: on } }, label);
  }

  taskRow(t, { showAgent = true, showProject = true, nested = false } = {}) {
    const p = this.person(t.assignee);
    const deps = nested ? [t.waits > 1 ? T`↑ espera a esta y ${t.waits - 1} más` : T("↑ espera a la de arriba")]
      : [t.waits ? T`⛓ espera ${t.waits === 1 ? T("a otra tarea") : T`a ${t.waits} tareas`}` : null,
        t.needed ? `⛓ ${t.needed === 1 ? T("otra la espera") : T`${t.needed} la esperan`}` : null];
    const wait = waitText(t);                       // la que espera dice por qué y cuánto falta, no hace cuánto se pidió
    const named = wait && p && wait.includes(display(p));          // «Nova está con otra tarea»: no hace falta repetir quién
    const meta = [showAgent && !named ? display(p || { id: t.assignee || "?" }) : null, showProject && t.project ? this.projectName(t.project) : null, t.plain?.what || wait || when(t), ...deps]
      .filter(Boolean).join(" · ");
    return h(`button.tv-row.tv-row--${(STATUS[pillOf(t)] || [])[1] || "muted"}`, { type: "button", on: { click: () => this.push({ kind: "task", id: t.id }) } },
      showAgent ? this.avatar(p || { id: t.assignee }, "sm") : null,
      h("span.tv-row__main", h("span.tv-row__title", t.title), h(`span.tv-row__meta${wait || t.plain ? ".is-two" : ""}`, meta)),
      this.pill(pillOf(t)));
  }

  /** De qué proyecto es: tocarlo lleva a su ficha. */
  projectLink(slug) {
    return h("button.tv-inprj", { type: "button", title: T("Ir al proyecto"), "aria-label": T`Ir al proyecto ${this.projectName(slug)}`, on: { click: () => this.push({ kind: "project", id: slug }) } },
      h("span.tv-inprj__i", { html: svg("folder") }), h("span.tv-inprj__n", this.projectName(slug)), h("span.tv-chev", { html: svg("chev") }));
  }

  /** Un flujo: la tarea de arriba y, debajo y con sangría, las que la esperan (con una línea que las une). */
  chainBlock(group, opts = {}) {
    if (group.length === 1) return this.taskRow(group[0].t, opts);
    return h("div.tv-chain", { role: "group", "aria-label": T`Flujo de ${group.length} tareas` },
      group.map(({ t, level, last }) => h(`div.tv-chain__item${level ? ".is-nested" : ""}${last ? ".is-last" : ""}`,
        { style: `--lvl:${Math.min(level, 3)}` }, this.taskRow(t, { ...opts, showProject: opts.inProject === undefined ? opts.showProject : t.project !== opts.inProject, nested: level > 0 }))));
  }

  requestCard(r) {
    const card = h(`div.tv-card.tv-req.tv-req--${r.kind}`,
      h("p.tv-req__title", T`${mainName()} pide: ${r.label}`),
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
    if (!this.data) return { title: T("Equipo"), body: skeleton("rows", 6) };
    if (!this.nodes && !this._nodesAsked && can("nodes")) { this._nodesAsked = true; this.d.send({ type: "nodes" }); }
    const att = this.requests.map((r) => this.requestCard(r));
    const org = (this.crewTab || "org") === "org";
    const trash = this.data.trash || [];
    const working = this.people.filter((p) => p.current).length;
    return {
      title: T("Equipo"),
      sub: `${this.subagents.length} ${this.subagents.length === 1 ? T("agente") : T("agentes")}${working ? T` · ${working} trabajando` : ""}`
        + (this.nodesCap?.total ? T` · hasta ${this.nodesCap.total} a la vez` : ""),
      body: [
        this.crewTabs(),
        att.length ? this.section(T`Para aprobar · ${att.length}`, h("div.tv-list", att)) : null,
        ...this.crewBoard(),
        org && trash.length ? this.section(T("Papelera del equipo"), h("div.tv-list", trash.map((it) => h("div.tv-row.tv-row--static",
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
  agentRow(p, queued, { still = false, role: showRole = true, model: showModel = true } = {}) {
    const role = roleOf(p);
    const inMeeting = this.meetingActive?.() && (this._mt?.data?.people || []).some((x) => x.id === p.id);
    const doing = p.current && this.allTasks.find((t) => t.id === p.current.id);
    const [state, text] = inMeeting ? ["talk", T("En la reunión")]
      : p.current ? ["work", [doing?.project ? this.projectName(doing.project) : null, p.current.title].filter(Boolean).join(" · ")]
        : p.waiting ? ["alert", T`${p.waiting} ${p.waiting === 1 ? T("espera") : T("esperan")} tu decisión`]
          : queued ? ["wait", T`${queued} en cola`]
            : p.main ? ["ready", T("Coordina al equipo")]
              : ["idle", p.last ? T`Libre · terminó ${ago(p.last.at)}` : T("Libre")];
    const runs = p.runs && (showModel || p.runs.state !== "ok") ? p.runs : null;
    if (state === "idle" && !still && !showRole && !runs)          // sin novedad y con el grupo diciendo el resto: un solo renglón
      return h("button.ag.ag--slim.is-idle", { type: "button", on: { click: () => this.push({ kind: "agent", id: p.id }) } },
        this.avatar(p, "sm"), h("span.ag__main", h("span.ag__top", h("b", display(p)), h("small", text))), h("span.tv-chev", { html: svg("chev") }));
    const kids = [this.avatar(p, still ? "lg" : "md"),
      h("span.ag__main",
        h("span.ag__top", h("b", still ? role : display(p)), still || !showRole ? null : h("small", role)),
        h("span.ag__state", h("i.ag__dot", { "aria-hidden": "true" }), h("span", state === "work" ? h("em", T("Trabajando · ")) : null, text)),
        runs ? h(`span.ag__runs.is-${p.runs.state}`, h("i", p.runs.local ? T("Local") : T("Internet")),
          h("span", [p.runs.model, p.runs.local && p.runs.server && p.runs.state !== "sub" ? p.runs.server : null, p.runs.note].filter(Boolean).join(" · "))) : null),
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

  /** Lo que alguien cambió a mano (en la terminal, con OpenCode…) y todavía no está en el historial. */
  unsaved(slug, p, st) {
    const files = p.git?.dirty || [];
    if (!files.length || p.archived || st.working) return null;             // con un agente trabajando, lo suelto es de él
    const saving = this.prjBusy === "save";
    return h("div.tv-card.tv-unsaved",
      h("p", h("b", T("Hay cambios sin guardar"))),
      h("p.tv-hint", `${files.slice(0, 4).join(", ")}${files.length > 4 ? T` y ${files.length - 4} más` : ""}`),
      h("div.tv-actions",
        can("team_project_action") ? this.btn(saving ? T("Mirando qué cambió…") : T("Guardar cambios"), "tv-btn--primary", () => { this.prjBusy = "save"; this.d.send({ type: "team_project_action", slug, action: "save" }); this.render(); }, { needs: "team_project_action", disabled: !!this.prjBusy }) : null,
        this.btn(T("Ver qué cambió"), "", () => { this.diffs.delete(`${slug}:ahora`); this.push({ kind: "diff", id: slug, hash: "ahora" }); })));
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
    if (!this.projects.has(slug)) return skeleton("cards", 3);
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
      !archived && this._csApp(slug)?.versions.length ? h("p.tv-hint", T("La aplicación sigue en uso.")) : null,
      this.btn(h("span", { html: `${svg("box")} ${archived ? T("Volver a activos") : T("Archivar proyecto")}` }), "tv-btn--wide", () => act(archived ? "unarchive" : "archive"), { disabled: !!busy }));
    const confirm = this.prjConfirm === slug, inUse = this._csApp(slug)?.versions.length ? this._csApp(slug) : null;
    const delSec = h("section.tv-sec.tv-danger", h("h3.tv-label", T("Zona peligrosa")),
      confirm ? [
        inUse ? h("div.iu-warnbox", h("b", T`${p.name || slug} está en uso.`),
          h("p", inUse.kind === "sitio" ? T("Se va a apagar y nadie más va a poder abrirla. Se elimina junto con el proyecto.") : T("Se va a apagar y nadie más va a poder abrirla. Se eliminan también los datos que cargaste y sus copias.")),
          inUse.kind === "sitio" ? null : h("label.tv-check", h("input", { type: "checkbox", checked: !!this._delKeep, on: { change: (e) => { this._delKeep = e.target.checked; } } }), T(" Guardar una última copia de los datos"))) : null,
        h("p", T`Se borra la carpeta ~/equipo/proyectos/${slug} entera: código, notas e historial de git. Sus tareas se archivan. No se puede deshacer${repo.url ? T(" (lo que ya se subió al repositorio remoto queda allá)") : ""}.`),
        h("div.tv-actions",
          this.btn(busy === "delete" ? T("Eliminando…") : inUse ? T("Sí, apagarla y eliminar todo") : T("Sí, eliminar para siempre"), "tv-btn--danger", () => act("delete", { in_use: !!inUse, keep: !!this._delKeep }), { disabled: !!busy }),
          this.btn(T("Cancelar"), "", () => { this.prjConfirm = null; this.render(); }))]
        : this.btn(h("span", { html: T`${svg("trash")} Eliminar proyecto` }), "tv-btn--danger tv-btn--wide", () => { this.prjConfirm = slug; this._delKeep = false; this._cs(true); this.render(); }));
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
      p.imported ? null : this.fold(slug, "kind", T("Tipo de proyecto"), projectKinds().find(([id]) => id === p.kind)?.[1] || "", () => [this.kindSection(slug, p, busy, act)]),
      this.fold(slug, "skills", "Skills", this.skillsSummary(slug), () => this.projectSkills(slug)),
      this.fold(slug, "code", T("Código"), repoSum, () => p.imported ? [...this.importedSection(slug, p, busy, act), repoSec] : [repoSec, syncSec, branchSec]),
      this.fold(slug, "end", archived ? T("Archivado · eliminar") : T("Archivar o eliminar"), "", () => [archSec, delSec]),
    ];
  }

  /** Cambiar el tipo: se elige y recién con el botón se aplica. */
  kindSection(slug, p, busy, act) {
    const key = `kind:${slug}`, pick = this.drafts.get(key) || p.kind;
    const working = this.projectTasks(slug).some((t) => t.status === "running" || t.status === "claimed");
    const to = pick !== p.kind && projectKinds().find(([id]) => id === pick);
    return h("section.tv-sec",
      h("p.tv-hint", T("Decide qué instrucciones leen los agentes, qué herramientas usan y cómo se controla lo que hacen.")),
      h("div.tv-pick.tv-pick--col", projectKinds().map(([id, label, desc]) => h("button.tv-option", { type: "button", "aria-pressed": String(pick === id), disabled: !!busy,
        on: { click: () => { this.drafts.set(key, id); this.render(); } } }, h("b", label), h("small", desc)))),
      to ? h("p.tv-hint", T("Lo ya hecho no se borra ni se convierte: después pedí de nuevo lo que necesites.")) : null,
      working ? h("p.tv-hint", T("Hay tareas trabajando: se puede cambiar cuando terminen.")) : null,
      to ? h("div.tv-actions",
        this.btn(busy === "kind" ? T("Cambiando…") : T`Cambiar a ${to[1]}`, "tv-btn--primary", () => { this.drafts.delete(key); act("kind", { kind: pick }); }, { disabled: !!busy || working }),
        this.btn(T("Cancelar"), "", () => { this.drafts.delete(key); this.render(); })) : null);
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
      const tok = h("input.tv-input", { "data-keep": `token:${slug}`, type: "password", placeholder: repo.token ? T("•••••••• (guardado)") : T("Pegá el token"), autocomplete: "off", spellcheck: "false" });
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
    let tab = this.projectTab.get(s.id) || "home";
    if (tab === "settings" && !can("team_project_action")) tab = "home";
    const top = MORE_TABS.has(tab) ? "more" : tab;
    const mine = this.projectTasks(s.id);
    const st = this.projectStats(s.id);
    const seg = h("div.tv-seg.tv-seg--fit.pj-tabs", { role: "tablist" }, [["home", "folder", T("Resumen")], ["tasks", "tasks", T("Tareas"), mine.filter((t) => ACTIVE.has(t.status)).length], ["history", "clock", T("Historial")], ["code", "code", T("Código")], ["more", "dots", T("Más")]]
      .map(([id, icon, label, n]) => h("button", { type: "button", role: "tab", "aria-selected": String(top === id), on: { click: () => { this.projectTab.set(s.id, id); this.renderTab(); } } },
        h("span.tv-seg__i", { "aria-hidden": "true", html: svg(icon) }), h("span", label), n ? h("small", String(n)) : null)));
    let content;
    if (tab === "home") content = this.projectHome(s, p, st, mine);
    else if (tab === "more") content = this.projectMore(s.id, p);
    else if (tab === "tasks") {
      const act = mine.filter((t) => ACTIVE.has(t.status)), rest = mine.filter((t) => !ACTIVE.has(t.status));
      content = mine.length ? [act.length ? h("div.tv-list", taskChains(act).map((g) => this.chainBlock(g, { showProject: false }))) : null,
        rest.length ? this.section(T`Terminadas · ${rest.length}`, this.paged(rest, `proj:${s.id}`, 10, (t) => this.taskRow(t, { showProject: false }))) : null]
        : this.empty(T("Este proyecto todavía no tiene tareas."));
    } else if (tab === "notes") {
      content = !this.projects.has(s.id) ? skeleton("text", 9)
        : p.notes ? h("div.tv-md", { html: renderMarkdown(p.notes) }) : this.empty(T("Sin NOTAS.md todavía: cada agente lo completa al terminar una tarea."));
    } else if (tab === "usage") {
      content = this.usageBoard({ slug: s.id });
    } else if (tab === "code") {
      content = [this.codeBrowser(s.id), h("p.tv-hint", T("Carpeta:"), " ", h("code", `~/equipo/proyectos/${s.id}`))];
    } else if (tab === "settings") {
      content = this.projectSettings(s.id, p);
    } else {
      content = !this.projects.has(s.id) ? skeleton("items", 6) : p.history?.length ? h("div.tv-list", p.history.map((c) => this.commitRow(s.id, c))) : this.empty(T("Todavía no hay cambios guardados."));
    }
    return {
      title: p.name, sub: `${p.imported ? T("Importado") : projectKinds().find(([id]) => id === p.kind)?.[1] || T("Proyecto")}${p.archived ? T(" · archivado") : ""}`,
      action: p.archived ? null : this.toolsButton(s),
      body: [
        seg,
        p.archived ? null : this.toolsMenu(s),
        this.renameBox(s.id, p),
        ["home", "history", "code"].includes(tab) ? this.unsaved(s.id, p, st) : null,
        MORE_TABS.has(tab) ? h("button.tv-link.pj-back", { type: "button", on: { click: () => { this.projectTab.set(s.id, "more"); this.renderTab(); } } }, h("span", { html: svg("back") }), MORE_TABS.get(tab)()) : null,
        h("div.tv-tabpanel", content),
      ],
      bar: !["home", "tasks"].includes(tab) || p.archived ? null : this.newTaskBtn({ project: s.id, lockProject: true }),
    };
  }

  commitRow(slug, c) {
    // "t_7ce5f465: Documentar decisiones (dev, hecha)" → título limpio; quién y el código del cambio, abajo
    const m = c.by ? [] : c.subject.match(/^(?:t_[0-9a-f]+:\s*)?(.*?)(?:\s*\(([\w-]+), [^)]*\))?$/) || [];
    const who = m[2] ? display(this.person(m[2]) || { id: m[2] }) : c.by || "";
    return h("button.tv-row.tv-row--commit", { type: "button", on: { click: () => this.push({ kind: "diff", id: slug, hash: c.hash }) } },
      h("span.tv-row__main", h("span.tv-row__title", m[1] || c.subject),
        h("span.tv-row__meta", [who, ago(c.ts)].filter(Boolean).join(" · "), " · ", h("code.tv-hash", c.hash))),
      h("span.tv-chev", { html: svg("chev") }));
  }

  /** Resumen: lo que hace falta al entrar. Qué es y cómo está, la aplicación, lo que quedó abierto y lo que se está haciendo. */
  projectHome(s, p, st, mine) {
    const slug = s.id, go = (tab) => () => { this.projectTab.set(slug, tab); this.renderTab(); };
    const now = mine.filter((t) => ACTIVE.has(t.status)), first = [...now].sort((a, b) => needsYou(b) - needsYou(a) || WORKING.has(b.status) - WORKING.has(a.status)).slice(0, 3);
    const last = (p.history || [])[0];
    return h("div.pj-home",
      h("div.pj-home__a", this.meetingCard(slug), this.projectHead(slug, p, st),
        p.finished && !st.active ? h("div.tv-card.tv-finished",
          h("p", h("b", T("Terminado")), ` · ${p.finished.why || T("el equipo no ve nada más para hacer.")}`),
          h("p.tv-hint", T("No hay reuniones automáticas mientras esté terminado. Para seguir, pedile algo nuevo (una tarea o un cambio de rumbo) y se reabre solo.")),
          h("div.tv-actions", this.btn(T("Ver el balance"), "tv-btn--sm", go("usage")),
            this.btn(T("Reabrir"), "tv-btn--sm", () => this.d.send({ type: "team_project_action", slug, action: "reopen" }), { needs: "team_project_action" }))) : null),
      h("div.pj-home__b", this.appCards(slug, p), p.archived ? null : this.openTools(slug)),
      h("div.pj-home__c",
        first.length ? this.section(T("Ahora"), h("div.tv-list", first.map((t) => this.taskRow(t, { showProject: false })))) : last ? this.section(T("Último cambio"), h("div.tv-list", this.commitRow(slug, last))) : null,
        mine.length > first.length ? h("button.tv-link.pj-all", { type: "button", on: { click: go("tasks") } }, mine.length === 1 ? T("Ver la tarea") : T`Ver las ${mine.length} tareas`) : null));
  }

  /** La aplicación, en una sola tarjeta principal: la que se usa todos los días o, si no se publicó, la de prueba. */
  appCards(slug, p) {
    if (!this._csApp(slug)?.versions.length || p.archived) return [this.previewCard(slug, p), p.archived ? null : this.inUseCard(slug, p)];
    const fresh = this._csFresh(slug, p), draft = this.workshopCard(slug, p, fresh), use = this.inUseCard(slug, p, !!draft);
    return fresh ? [draft, use] : [use, draft];
  }

  /** La de prueba de una aplicación ya publicada: lo nuevo se ve acá y recién después se publica. */
  workshopCard(slug, p, fresh) {
    const pv = p.preview, server = pv?.kind === "server";
    if (!server && pv?.kind !== "static") return null;
    const on = server && pv.running, starting = this.starting || pv.preparing;
    const open = () => this.push({ kind: "preview", id: slug, version: "" });
    const run = () => { this._tryOpen = slug; this.starting = true; this.render(); this.d.send({ type: "preview_start", slug }); };
    const ready = !server || (on && !pv.old);
    return h(`div.tv-card.tv-pv.pj-shop${fresh ? ".is-new" : ""}`,
      h("div.tv-pv__head", h(`span.tv-pv__dot${on ? ".is-on" : ""}`), h("b", T("En el taller")), h("small", pv.error || (fresh ? T("con cambios para probar") : T("igual a la que usás")))),
      h("p.tv-hint", fresh ? T("El equipo hizo cambios que todavía no están en la que usás. Probalos acá y, si te cierran, publicalos.") : T("Para probar cambios sin tocar la que usás."),
        server ? ` ${T("Tiene sus propios datos de prueba.")}` : ""),
      h("div.tv-actions.tv-actions--wide",
        this.btn(h("span", { html: svg("eye") }, starting ? T("Preparándola…") : fresh ? T("Probar lo nuevo") : T("Abrir la de prueba")), fresh ? "tv-btn--primary" : "", ready ? open : run, { disabled: !!starting }),
        fresh ? this.btn(h("span", { html: svg("upload") }, T("Publicar")), "", () => this._csDo(slug, "publish"), { needs: "casa_do" }) : null),
      server && (on || pv.error) ? h("div.tv-actions", on ? this.btn(T("Apagar"), "tv-btn--sm", () => this.d.send({ type: "preview_stop", slug })) : null, this.btn("Logs", "tv-btn--sm", () => this.push({ kind: "logs", id: slug }))) : null);
  }

  /** Más: lo que se usa de vez en cuando. */
  projectMore(slug, p) {
    const go = (tab) => () => { this.projectTab.set(slug, tab); this.renderTab(); };
    const row = (icon, title, sub, on, tag = "button", props = {}) => h(`${tag}.tv-row.pj-mrow`, { ...(tag === "button" ? { type: "button" } : {}), ...props, on: { click: on } },
      h("span.pj__i", { "aria-hidden": "true", html: svg(icon) }), h("span.tv-row__main", h("span.tv-row__title", title), h("span.tv-row__meta", sub)), h("span.tv-chev", { html: svg("chev") }));
    const acts = can("team_project_action");
    return h("div.tv-list.pj-more", [
      row("note", T("Notas"), T("Lo que el equipo va anotando del proyecto"), go("notes")),
      row("bars", T("Consumo"), T("Cuánto usó cada agente"), go("usage")),
      p.database && can("bases") ? row("dir", T("Datos"), T("Las tablas de su base y lo que tienen"), () => this.projectBase(slug, p.name)) : null,
      p.server ? row("spark", T("Inteligencia artificial"), T("Qué puede usar esta aplicación, y cuánto la usó"), () => this.push({ kind: "projectai", id: slug, name: p.name })) : null,
      row("chat", T("Reuniones anteriores"), T("Qué se habló y qué se decidió"), () => this.push({ kind: "minutes", id: slug })),
      can("project_file") ? row("download", T("Descargar"), T("Todo el proyecto en un ZIP"), () => this.d.toast(T("Armando el ZIP: la descarga empieza sola.")), "a", { href: `/api/project/${encodeURIComponent(slug)}/zip`, download: `${slug}.zip` }) : null,
      acts ? row("pencil", T("Cambiar el nombre"), p.name, () => { this.drafts.set(`name:${slug}`, p.name); this.render(); this.body.scrollTo({ top: 0 }); const i = this.body.querySelector(".pj-name input"); i?.focus(); i?.select(); }) : null,
      acts ? row("sliders", T("Ajustes"), T("Rumbo, reuniones automáticas, repositorio, archivar o eliminar"), go("settings")) : null].filter(Boolean));
  }

  /** Cambiar el nombre: se abre desde Más. */
  renameBox(slug, p) {
    const key = `name:${slug}`;
    if (!this.drafts.has(key) || !can("team_project_action")) return null;
    const saving = this.prjBusy === "rename";
    const close = () => { this.drafts.delete(key); this.render(); };
    const save = () => {
      const name = (this.drafts.get(key) || "").replace(/\s+/g, " ").trim();
      if (this.prjBusy) return;
      if (name.length < 2) return this.d.toast(T("Poné un nombre de proyecto."));
      if (name === p.name) return close();
      this.prjBusy = "rename";
      this.d.send({ type: "team_project_action", slug, action: "rename", name });
      this.render();
    };
    return h("form.tv-card.pj-name", { on: { submit: (e) => { e.preventDefault(); save(); } } },
      h("label.tv-field", h("span.tv-field__label", T("Nombre del proyecto")),
        h("input.tv-input", { type: "text", value: this.drafts.get(key), maxLength: 80, autocomplete: "off", enterkeyhint: "done", disabled: saving,
          on: { input: (e) => this.drafts.set(key, e.target.value), keydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } } } })),
      h("div.tv-actions", this.btn(saving ? T("Guardando…") : T("Guardar"), "tv-btn--primary", save, { disabled: saving }), this.btn(T("Cancelar"), "", close, { disabled: saving })));
  }

  /** La ficha del proyecto: qué es, cómo está, quiénes trabajan y lo que se puede hacer con él. */
  projectHead(slug, p, st) {
    const at = this.projectTasks(slug).filter((t) => WORKING.has(t.status));
    const wait = this.projectTasks(slug).filter(needsYou).length;
    const names = [...new Set(at.map((t) => display(this.person(t.assignee) || { id: t.assignee })))];
    const [tone, state] = p.archived ? ["", T("Archivado")]
      : names.length ? ["is-on", names.length === 1 ? T`${names[0]} trabajando` : T`${names.length} trabajando`]
      : wait ? ["is-wait", wait === 1 ? T("1 tarea te espera") : T`${wait} tareas te esperan`]
      : p.finished && !st.active ? ["is-done", T("Terminado")] : ["", st.active ? T("Con tareas en cola") : T("Sin tareas en curso")];
    const full = p.rumbo?.objetivo || p.description || "";
    const more = (this._pjMore ??= new Set()).has(slug), long = full.length > 95;
    const flip = (set) => () => { set.has(slug) ? set.delete(slug) : set.add(slug); this.render(); };
    const meet = this.subagents.length && !p.archived && can("meeting_start");
    const crew = this.subagents.filter((a) => this.crew(slug).includes(a.id)), open = this._pjCrew?.has(slug);
    const flipCrew = flip(this._pjCrew ??= new Set());
    return h("section.tv-card.pj",
      h("div.pj__top", h(`span.pj__state${tone ? `.${tone}` : ""}`, state),
        crew.length ? h("button.pj__faces", { type: "button", "aria-expanded": String(!!open), "aria-label": T`Equipo: ${crew.map(display).join(", ")}`, title: crew.map(display).join(", "), on: { click: flipCrew } },
          crew.slice(0, 4).map((a) => this.avatar(a, "sm")), crew.length > 4 ? h("small", `+${crew.length - 4}`) : null, h("span.tv-chev", { html: svg("chev") })) : null),
      open || (!crew.length && this.subagents.length) ? this.crewSection(slug, flipCrew) : null,
      full ? h(`p.pj__desc${long && !more ? ".is-cut" : ""}`, full) : null,
      long ? h("button.tv-link.pj__more", { type: "button", "aria-expanded": String(more), on: { click: flip(this._pjMore) } }, more ? T("Ver menos") : T("Ver más")) : null,
      meet ? h("div.tv-actions", this.btn(h("span", { html: svg("people") }, T("Reunir al equipo")), "tv-btn--sm", () => { this._mtForm = null; this.push({ kind: "meeting", project: slug, fresh: true }); })) : null);
  }

  /** Equipo del proyecto. Con «Cambiar», tocar una cara la suma o la saca: solo ellos reciben sus tareas y van a sus reuniones. */
  crewSection(slug, flip) {
    const crew = new Set(this.crew(slug)), edit = this._pjCrew.has(slug) && can("team_project_action");
    const busy = (id) => this.projectTasks(slug).some((t) => t.assignee === id && WORKING.has(t.status));
    const chip = (a) => h("button.tv-fchip", { type: "button", ...(edit ? { "aria-pressed": String(crew.has(a.id)), title: crew.has(a.id) ? T`Sacar a ${display(a)}` : T`Sumar a ${display(a)}` } : {}),
      on: { click: () => edit ? this.toggleMember(slug, a.id) : this.push({ kind: "agent", id: a.id }) } },
    this.avatar(a, "sm"), display(a), busy(a.id) ? h("span.tv-crew__run", T("trabajando")) : null);
    const show = edit ? this.subagents : this.subagents.filter((a) => crew.has(a.id));
    return h("div.pj__crew",
      h("div.pj__label", h("h3.tv-label", T`Equipo · ${crew.size}`),
        can("team_project_action") ? h("button.tv-link", { type: "button", "aria-expanded": String(edit), on: { click: flip } }, edit ? T("Listo") : crew.size ? T("Cambiar") : T("Sumar a alguien")) : null),
      show.length ? h(`div.tv-crew${edit ? "" : ".is-set"}`, show.map(chip)) : null,
      edit ? h("p.tv-hint", T("Tocá una cara para sumarla o sacarla. Solo el equipo recibe las tareas del proyecto y va a sus reuniones; ") + T("si sacás a alguien, termina lo que tenía empezado."))
        : crew.size ? null : h("p.tv-hint", T("No hay nadie: sumá a alguien para poder darle tareas.")));
  }

  // ------------------------------------------------------------ vista previa
  previewCard(slug, p) {
    const pv = p.preview;
    if (!pv) return null;
    if (!pv.kind && ["docs", "cad", "house"].includes(p.kind)) return this.outputsCard(slug, p);
    if (pv.kind === "console") return this.consoleCard(slug, pv);
    const open = (version = "") => this.push({ kind: "preview", id: slug, version });
    if (pv.kind === "static") {
      return h("div.tv-actions.tv-pvrow",
        this.btn(h("span", { html: svg("eye") }, T("Abrir la app")), "", () => open()),
        this.btn(h("span", { html: svg("ext") }), "tv-pvrow__out", () => this.external(slug), { "aria-label": T("Abrir en el navegador"), title: T("Abrir en el navegador") }));
    }
    if (pv.kind === "server") {
      const on = pv.running;
      return h(`div.tv-card.tv-pv${on ? ".is-on" : ""}`,
        h("div.tv-pv__head", h(`span.tv-pv__dot${on ? ".is-on" : ""}`), h("b", on ? T("App prendida") : T("App apagada")),
          h("small", on ? T`desde ${ago(pv.since)}` : pv.error || T("se prende cuando la necesites"))),
        h("div.tv-actions.tv-actions--wide",
          on ? this.btn(h("span", { html: T`${svg("eye")} Abrir` }), "tv-btn--primary", () => open())
            : this.btn(h("span", { html: `${svg("power")} ${this.starting ? T("Prendiendo…") : T("Prender")}` }), "tv-btn--primary",
              () => { this.starting = true; this.render(); this.d.send({ type: "preview_start", slug }); }, { disabled: this.starting }),
          on ? this.btn(h("span", { html: T`${svg("power")} Apagar` }), "tv-btn--danger", () => this.d.send({ type: "preview_stop", slug })) : null,
          this.btn("Logs", "", () => this.push({ kind: "logs", id: slug }))),
        h("p.tv-hint", T("Se apaga sola después de 30 minutos sin uso.")));
    }
    return h("div.tv-card.tv-card--quiet.tv-pv", h("p.tv-hint", { title: T("Si es una web estática, alcanza con un index.html en la raíz. Si tiene servidor (Flask, Node…), un hmi-preview.json con el comando.") },
      T("Todavía no hay nada para abrir: aparece acá cuando el equipo haga la primera versión.")));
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
      return { title: p.name, sub: T("vista previa"), full: false, body: trust === null ? skeleton("box", 1) : h("div.tv-card.tv-certcard",
        h("p", h("b", T("Tu navegador todavía no confía en el certificado de la HMI"))),
        h("p.tv-hint", T("Por eso no puede mostrar la app acá adentro. Instalá el certificado una vez en este dispositivo (sirve para la HMI y para todas las vistas previas) y tocá «Probar de nuevo».")),
        h("div.tv-actions.tv-actions--wide",
          this.btn(T("Instalar el certificado"), "tv-btn--primary", () => window.open("/ca.html", "_blank")),
          this.btn(T("Probar de nuevo"), "", () => { this._cert?.delete(origin); this.render(); })),
        h("p.tv-hint", T("¿Apurado? «Abrir igual» la abre en otra pestaña: el navegador avisa del certificado; aceptalo, volvé y probá de nuevo.")),
        this.btn(h("span", { html: T`${svg("ext")} Abrir igual` }), "tv-btn--sm", () => window.open(pv.url, "_blank"))) };
    }
    const frame = pv ? h("iframe.tv-frame", { src: pv.url, title: T`Vista previa de ${p.name}`,
      sandbox: "allow-scripts allow-same-origin allow-forms allow-modals allow-popups allow-downloads", allow: "fullscreen; clipboard-write" }) : skeleton("box", 1);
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
      title: T("Logs de la app"), sub: this.projects.get(s.id)?.preview?.command || s.id,
      action: h("button.tv-icon", { type: "button", "aria-label": T("Actualizar"), html: svg("reload"), on: { click: () => this.d.send({ type: "preview_logs", slug: s.id }) } }),
      body: text == null ? skeleton("text", 12) : text ? h("pre.tv-code.tv-code--log", text) : this.empty(T("Todavía no hay logs: prendé la app.")),
    };
  }

  // ------------------------------------------------------------ visor de código
  /** Lo que entrega un proyecto de documentos o de piezas: se toca y se ve; desde ahí se descarga. */
  outputsCard(slug, p) {
    const cad = p.kind === "cad", house = p.kind === "house", items = p.outputs || [];
    return h("div.tv-card.tv-pv",
      h("div.tv-pv__head", h(`span.tv-pv__dot${items.length ? ".is-on" : ""}`), h("b", house ? T("Planos y maqueta") : cad ? T("Piezas y planos") : T("Informes"))),
      items.length ? h("div.tv-list.tv-files", items.slice(0, 30).map((f) => h("button.tv-file", { type: "button", on: { click: () => {
        this.files.delete(`${slug}:${f.path}@`);
        this.push({ kind: "file", id: slug, path: f.path });
      } } }, h("span.tv-file__name", { html: svg("file") }, f.name), h("span.tv-file__size", size(f.size)))))
        : h("small", house ? T("Pedile los planos a alguien del equipo: qué ambientes, con qué medidas y cuántas plantas. Cuando termine, aparecen acá.") : cad ? T("Pedile una pieza a alguien del equipo, con sus medidas. Cuando termine, aparece acá.")
          : T("Pedile un informe a alguien del equipo. Cuando termine, aparece acá.")),
      cad ? this.photosBox(slug, p) : null);
  }

  /** Fotos de referencia: el agente las mira antes de hacer la pieza. */
  photosBox(slug, p) {
    const list = p.photos || [], busy = this.photoBusy === slug;
    const input = h("input", { type: "file", accept: "image/*", hidden: true, on: { change: async (e) => {
      const f = e.target.files[0];
      e.target.value = "";
      if (!f) return;
      this.photoBusy = slug;
      this.render();
      try {
        this.d.send({ type: "project_photo", slug, data: (await this.d.shrink(f, 1600)).split(",")[1] });
      } catch { this.photoBusy = null; this.render(); this.d.toast(T("No pude abrir esa imagen.")); }
    } } });
    return [list.length ? h("div.tv-photos", list.map((path) => h("button", { type: "button", "aria-label": path.split("/").pop(), on: { click: () => this.push({ kind: "file", id: slug, path }) } },
      h("img", { src: this.blobSrc(slug, path), alt: "" })))) : null,
    h("p.tv-hint", list.length ? T("El agente mira estas fotos antes de empezar. En el pedido poné al menos una medida real.")
      : T("¿Tenés una foto de lo que querés? Sumala y en el pedido poné al menos una medida real.")),
    can("project_photo") ? h("div.tv-actions", input, this.btn(busy ? T("Subiendo…") : T("Sumar foto"), "", () => input.click(), { disabled: busy })) : null];
  }

  /** Una imagen del proyecto para un <img>: se baja una vez (el servidor la manda como descarga, no como página). */
  blobSrc(slug, path) {
    const key = `${slug}:${path}`, got = (this.blobs ??= new Map()).get(key);
    if (got) return got;
    this.blobs.set(key, "");
    fetch(fileUrl(slug, path)).then((r) => { if (!r.ok) throw new Error(r.status); return r.blob(); }).then((b) => {
      this.blobs.set(key, URL.createObjectURL(new Blob([b], { type: mimeOf(path) })));
      this.render();
    }).catch(() => {});
    return "";
  }

  /** Las imágenes de un informe, en su lugar. */
  docView(slug, path, text) {
    const box = h("div.tv-md.tv-md--doc", { html: renderMarkdownDoc(text) }), dir = path.split("/").slice(0, -1);
    for (const s of box.querySelectorAll(".md-img[data-src]")) {
      const parts = [...dir];
      for (const x of s.dataset.src.split("/")) if (x === "..") parts.pop(); else if (x && x !== ".") parts.push(x);
      const src = IMAGE.test(s.dataset.src) && this.blobSrc(slug, parts.join("/"));
      if (src) s.replaceWith(h("img", { src, alt: s.textContent.slice(2).trim() }));
    }
    return box;
  }

  /** Descargar y compartir. Compartir abre lo que tenga el teléfono (WhatsApp, correo…); si no acepta ese tipo de archivo, se avisa. */
  fileActions(slug, path) {
    const name = path.split("/").pop(), isDoc = /\.(md|markdown)$/i.test(name);
    const out = isDoc ? { name: name.replace(/\.\w+$/, ".pdf"), type: "application/pdf", url: `/api/project/${encodeURIComponent(slug)}/pdf?path=${encodeURIComponent(path)}` }
      : { name, type: mimeOf(name), url: fileUrl(slug, path) };
    const get = async () => {
      const r = await fetch(out.url);
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
      return new File([await r.blob()], out.name, { type: out.type });
    };
    const during = (b, label, run) => async () => {
      const el = b(), was = el.textContent;
      el.disabled = true;
      el.textContent = label;
      try { await run(el); } catch (e) { this.d.toast(T`No se pudo: ${e.message}`, 6000); }
      el.disabled = false;
      if (el.textContent === label) el.textContent = was;
    };
    const main = isDoc ? this.btn(T("Descargar PDF"), "tv-btn--primary", during(() => main, T("Armando el PDF…"), async () => {
      const url = URL.createObjectURL(await get());
      h("a", { href: url, download: out.name }).click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    })) : h("a.tv-btn.tv-btn--primary", { href: out.url, download: name }, T`Descargar ${name.split(".").pop().toUpperCase()}`);
    const files = this.readyFiles ??= new Map();            // sobrevive a los repintados mientras se arma
    let ok = false;
    try { ok = !!navigator.canShare?.({ files: [new File(["x"], out.name, { type: out.type })] }); } catch { /* no comparte archivos */ }
    const share = ok ? this.btn(files.has(out.url) ? T("Listo: tocá para compartir") : T("Compartir"), "", during(() => share, T("Preparando…"), async (el) => {
      if (!files.has(out.url)) files.set(out.url, await get());
      try { await navigator.share({ files: [files.get(out.url)], title: out.name }); } catch (e) {
        if (e.name === "NotAllowedError") el.textContent = T("Listo: tocá para compartir");      // tardó en armarse: el teléfono pide otro toque
        else if (e.name !== "AbortError") throw e;
      }
      if (el.textContent === T("Preparando…")) el.textContent = T("Compartir");
    })) : null;
    const photo = path.startsWith("fotos/") && can("project_photo");
    return [h("div.tv-actions.tv-noprint", main, share,
      isDoc ? h("a.tv-btn", { href: fileUrl(slug, path), download: name }, T("Descargar el texto (.md)")) : null,
      photo ? this.btn(T("Quitar foto"), "", () => { this.d.send({ type: "project_photo", slug, remove: path }); this.back(); }) : null),
    !ok && navigator.share ? h("p.tv-hint.tv-noprint", T("Este navegador no comparte este tipo de archivo directamente: descargalo y adjuntalo en WhatsApp o en un correo.")) : null];
  }

  /** Un STL o un plano: se baja una vez y se dibuja. El lienzo se conserva entre repintados. */
  pieceView(slug, path) {
    const key = `${slug}:${path}`;
    if (this._piece?.key === key) return this._piece.box;
    this._piece?.stop?.();
    const box = h("div.tv-piece", skeleton("box", 1));
    const mine = this._piece = { key, box, stop: null };
    fetch(fileUrl(slug, path)).then((r) => { if (!r.ok) throw new Error(r.status); return r.blob(); }).then(async (blob) => {
      if (this._piece !== mine) return;
      if (IMAGE.test(path)) {
        const url = URL.createObjectURL(new Blob([blob], { type: mimeOf(path) }));      // como imagen: no corre código
        mine.stop = () => URL.revokeObjectURL(url);
        return box.replaceChildren(h("img", { src: url, alt: path.split("/").pop() }));
      }
      const { showStl } = await import("./stl.js");
      const data = await blob.arrayBuffer();
      if (this._piece === mine) mine.stop = showStl(box, data);
    }).catch(() => { if (this._piece === mine) { box.replaceChildren(this.empty(T("No se pudo mostrar. Probá descargarlo."))); this._piece = null; } });
    return box;
  }

  /** Un PDF, hoja por hoja como imagen: los teléfonos no lo muestran adentro de una página. Tocar una hoja la agranda. */
  pdfView(slug, path) {
    const key = `${slug}:${path}`;
    if (this._piece?.key === key) return this._piece.box;
    this._piece?.stop?.();
    const urls = [], list = h("div.tv-pdf__list"), wait = skeleton("box", 1);
    const box = h("div.tv-pdf", h("p.tv-hint", T("Tocá una hoja para agrandarla.")), list, wait);
    const mine = this._piece = { key, box, stop: () => urls.forEach((u) => URL.revokeObjectURL(u)) };
    const step = 10;
    const load = async (n) => {
      const r = await fetch(`/api/project/${encodeURIComponent(slug)}/page?path=${encodeURIComponent(path)}&n=${n}`);
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
      const total = Number(r.headers.get("X-Pages")) || n, blob = await r.blob();
      if (this._piece !== mine) return;
      const url = URL.createObjectURL(blob);
      urls.push(url);
      const sheet = h("button.tv-pdf__page", { type: "button", "aria-label": T`Hoja ${n} de ${total}: agrandar o achicar`, on: { click: (e) => {
        const at = sheet.getBoundingClientRect(), x = e.detail ? (e.clientX - at.left) / at.width : 0.4, y = e.detail ? (e.clientY - at.top) / at.height : 0.4;
        if (!sheet.classList.toggle("is-big")) return;
        sheet.scrollTo(x * sheet.scrollWidth - sheet.clientWidth / 2, y * sheet.scrollHeight - sheet.clientHeight / 2);      // queda a la vista donde se tocó
      } } }, h("img", { src: url, alt: T`Hoja ${n} de ${total}` }));
      list.append(sheet);
      if (n >= total) return wait.remove();
      if (n % step) return load(n + 1);
      wait.replaceWith(h("button.tv-btn.tv-btn--wide", { type: "button", on: { click: (e) => { e.currentTarget.replaceWith(wait); load(n + 1).catch(fail); } } }, T`Ver más hojas (${total - n})`));
    };
    const fail = (e) => { if (this._piece === mine) { wait.replaceWith(this.empty(T`No se pudo mostrar: ${e.message}`)); this._piece = null; } };
    load(1).catch(fail);
    return box;
  }

  codeBrowser(slug) {
    const path = this.codePath.get(slug) || "";
    const key = `${slug}:${path}`;
    if (!this.trees.has(key)) {
      this.d.send({ type: "project_tree", slug, path });
      return skeleton("items", 6);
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
    if (/\.(stl|svg|png|jpe?g|webp|gif)$/i.test(s.path) && !s.version && !f?.blocked) body = this.pieceView(s.id, s.path);
    else if (/\.pdf$/i.test(s.path) && !s.version && !f?.blocked) body = this.pdfView(s.id, s.path);
    else if (!f) body = skeleton("text", 14);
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
          : (s.version ? h("div.tv-md.tv-md--doc", { html: renderMarkdownDoc(f.text) }) : this.docView(s.id, s.path, f.text)),
        f.truncated ? h("p.tv-hint", T("Archivo largo: se muestra el principio.")) : null];
    }
    if (!s.version && f && !f.blocked) {
      body = [...this.fileActions(s.id, s.path), ...[body].flat()];
    }
    return { title: s.path.split("/").pop(), sub: `${s.id}/${s.path}${s.version ? ` @ ${s.version}` : ""}`, body, full: "code" };
  }

  vDiff(s) {
    const d = this.diffs.get(`${s.id}:${s.hash}`);
    if (!d) return { title: T("Cambios"), sub: s.hash, body: skeleton("text", 14) };
    const task = (d.subject.match(/^(t_[A-Za-z0-9]+)/) || [])[1];
    const lines = d.patch.split("\n").map((ln) => {
      const cls = ln.startsWith("+++") || ln.startsWith("---") ? "meta" : ln.startsWith("+") ? "add" : ln.startsWith("-") ? "del"
        : ln.startsWith("@@") ? "hunk" : ln.startsWith("diff ") ? "file" : "";
      return h(`span.tv-dl${cls ? `.tv-dl--${cls}` : ""}`, ln + "\n");
    });
    const isStatic = this.projects.get(s.id)?.preview?.kind === "static";
    return {
      title: T("Qué cambió"), sub: d.hash === "ahora" ? T("todavía sin guardar") : `${d.hash} · ${ago(d.ts)}`,
      body: [
        h("h1.tv-h1", d.subject),
        d.body ? h("p.tv-hint", d.body) : null,
        h("div.tv-list.tv-files", d.files.map((f) => h("div.tv-file", h("span.tv-file__name", f.path),
          h("span.tv-file__size", f.add == null ? T("binario") : h("span", h("b.tv-plus", `+${f.add}`), " ", h("b.tv-minus", `−${f.del}`)))))),
        h("div.tv-actions",
          task ? this.btn(T("Ver la tarea"), "", () => this.push({ kind: "task", id: task })) : null,
          isStatic && d.hash !== "ahora" ? this.btn(h("span", { html: T`${svg("eye")} Ver esta versión` }), "tv-btn--primary", () => this.push({ kind: "preview", id: s.id, version: d.hash })) : null),
        h("pre.tv-code.tv-diff", h("code", lines)),
        d.truncated ? h("p.tv-hint", T("El cambio es muy grande: se muestra el principio.")) : null,
      ],
      full: "code",
    };
  }

  // ------------------------------------------------------------ Tareas
  vTasks() {
    if (!this.data) return { title: T("Tareas"), body: skeleton("tabs", 1, "items", 6) };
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
          // cada tarea bajo el nombre de su proyecto; en las que están en curso, las del mismo proyecto van juntas
          const prj = (g) => g[0].t.project || "";
          const together = (list) => {
            if (["done", "all"].includes(f.status)) return list;
            const order = [...new Set(list.map(prj))];
            return order.flatMap((slug) => list.filter((g) => prj(g) === slug));
          };
          const block = () => {
            let last = null;
            return (g) => {
              const slug = prj(g), head = slug === last ? null : slug ? this.projectLink(slug) : last ? h("p.tv-inprj.is-none", T("Sin proyecto")) : null;
              last = slug;
              return [head, this.chainBlock(g, { inProject: g[0].t.project, showProject: false })];
            };
          };
          return [
            wait.length ? this.section(T`Esperan tu decisión · ${nWait}`, h("div.tv-list", together(wait).map(block()))) : null,
            rest.length ? (wait.length ? this.section(T("En marcha"), this.paged(together(rest), `tasks:${f.status}:${f.agent}`, 20, block()))
              : this.paged(together(rest), `tasks:${f.status}:${f.agent}`, 20, block()))
              : wait.length ? null : this.empty(f.status === "active" ? T("No hay tareas activas.") : T("No hay tareas acá.")),
          ];
        })()],
      bar: this.newTaskBtn(f.agent ? { agent: f.agent, manual: true } : {}),
    };
  }

  vTask(s) {
    const base = this.allTasks.find((t) => t.id === s.id);
    const o = this.optim.get(s.id);
    const t = { ...(base || {}), ...(this.tasks.get(s.id) || {}), ...(o?.patch || {}) };
    if (o?.comment) t.comments = [...(t.comments || []).filter((c) => !(c.author === "usuario" && c.body === o.comment.body)), o.comment];
    if (!t.id) return { title: T("Tarea"), body: this.tasks.has(s.id) ? this.empty(T("Esa tarea ya no existe.")) : skeleton("cards", 2, "text", 6) };
    const p = this.person(t.assignee);
    const took = t.started && t.completed ? t.completed - t.started : null;
    const meta = h("dl.tv-meta",
      t.project ? [h("dt", T("Proyecto")), h("dd", h("button.tv-link", { type: "button", title: T("Ir al proyecto"), on: { click: () => this.push({ kind: "project", id: t.project }) } },
        h("span.tv-inprj__i", { html: svg("folder") }), this.projectName(t.project)))] : null,
      h("dt", T("Agente")), h("dd", h("button.tv-link", { type: "button", on: { click: () => p && this.push({ kind: "agent", id: p.id }) } }, this.avatar(p || { id: t.assignee }, "xs"), ` ${display(p || { id: t.assignee || "?" })}`)),
      h("dt", T("Pedida")), h("dd", `${ago(t.created)}${t.created_by ? T` · por ${creator(t.created_by)}` : ""}`),
      took != null ? [h("dt", T("Tardó")), h("dd", dur(took))] : WORKING.has(t.status) ? [h("dt", T("Trabajando")), h("dd", [ago(t.started), t.now?.usual ? T`suele tardar unos ${t.now.usual} min` : null].filter(Boolean).join(" · "))] : null,
      waitText(t) ? [h("dt", T("Ahora")), h("dd", waitText(t))] : null,
      t.workspace && !t.project ? [h("dt", T("Carpeta")), h("dd.tv-mono", t.workspace.replace(/^\/home\/[^/]+/, "~"))] : null);
    const comments = t.comments || [];
    const key = `task:${t.id}`;
    const ta = h("textarea.tv-input", { rows: 1, maxLength: 2000, placeholder: T("Comentario, o qué cambiar…"), value: this.drafts.get(key) || "",
      on: { input: (e) => { this.drafts.set(key, e.target.value); grow(e.target); } } });
    const act = (label, action, cls, needsText) => this.btn(label, cls, (e) => {
      const text = ta.value.trim();
      if (needsText && !text) { this.d.toast(needsText); ta.focus(); return; }
      if (action === "followup") { this.form("task", { agent: t.assignee, project: t.project || "", parent: t.id, title: T`Cambios: ${t.title}`.slice(0, 140), body: text }); return; }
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
    if (t.status === "blocked") btns.push(act(T("Desbloquear"), "unblock", "tv-btn--primary"));
    if (t.status === "triage") btns.push(act(T("Volver a la cola"), "unblock", "tv-btn--primary"));
    if (WORKING.has(t.status)) btns.push(this.stopBtn(t.id, () => ta.value.trim()));
    if (t.status === "done" && p && !p.main) btns.push(act(T("Pedir cambios"), "followup", "tv-btn--warn", T("Contá qué hay que cambiar.")));
    btns.push(act(T("Comentar"), "comment", "", T("Escribí el comentario.")));
    // reasignar: solo si no está trabajando (en cola, pausada, frenada o bloqueada) y hay a quién
    const targets = this.reassignTargets(t);
    if (REASSIGNABLE.has(t.status) && targets.length) btns.push(this.btn(T("⇄ Reasignar"), "", () => { this.reassign = t.id; this.render(); },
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
        t.paused ? h("p.tv-hint", T("Pausada: no se ejecuta hasta que la reanudes. Al reanudarla vuelve a la cola.")) : null,
        t.status === "triage" ? h("p.tv-hint", T("Se trabó dos veces por lo mismo, así que quedó apartada y nadie la va a tomar sola ")
          + T("(ni las tareas que dependen de ella). Mirá el problema y tocá «Volver a la cola»; si querés, escribí antes qué tiene que hacer distinto.")) : null,
        meta,
        WORKING.has(t.status) ? this.btn(h("span", { html: T`${svg("eye")} Ver en vivo qué está haciendo` }), "tv-btn--add tv-btn--wide tv-live-btn",
          () => this.push({ kind: "live", id: t.id }))
          : t.started ? this.btn(h("span", { html: T`${svg("eye")} Ver paso a paso qué hizo` }), "tv-btn--wide", () => this.push({ kind: "live", id: t.id })) : null,
        // trabada: qué pasó y qué hacer, en simple; lo que dijo el sistema queda a un toque
        t.plain ? this.section(T("Qué pasó"), h("div.tv-block.tv-why", h("b", t.plain.what), h("p", t.plain.do),
          h("details.tv-more", h("summary", T("Detalle técnico")), h("p.tv-mono", [...new Set([t.error, t.summary].filter(Boolean))].join("\n\n"))))) : null,
        t.error && !t.plain ? this.section(T("Problema"), h("div.tv-block.tv-block--bad", t.error)) : null,
        t.summary && !t.plain ? this.section(t.status === "done" ? T("Resultado") : T("Último avance"), h("div.tv-md.tv-block", { html: renderMarkdown(t.summary) })) : null,
        this.section(T("Pedido"), t.body == null && !this.tasks.has(t.id) ? skeleton("text", 4) : h("div.tv-md.tv-block", { html: renderMarkdown(t.body || T("(sin descripción)")) })),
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
    Object.assign(f, { found: m.found, finished: m.finished, status: m.status, agent: m.agent, title: m.title, has_session: m.has_session });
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
        t.project ? this.projectLink(t.project) : null,
        h("div.tv-live__bar", h(`span.tv-live__dot${live ? ".is-on" : ""}`),
          h("span", live ? f.now?.kind === "wait" ? T`${f.now.text} · sigue sola` : T`${display({ id: f.agent || t.assignee || "?" })} está trabajando · se actualiza solo` : f ? T`Terminó (${STATUS[f.status]?.[0] || f.status})` : ""),
          rows.length ? h("small", T`${f.items.filter((x) => x.kind !== "say").length} pasos`) : null),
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
      p.trouble && !p.trouble.with ? h("p.tv-hint.tv-hint--err", T`Su modelo no puede trabajar ahora: ${p.trouble.why}. Elegile otro en Ajustes.`) : null,
      h("div.tv-actions.tv-actions--wide",
        p.main ? null : this.btn(h("span", { html: T`${svg("plus")} Asignar tarea` }), "tv-btn--add", () => this.form("task", { agent: p.id }), { needs: "team_assign" })),
    ];
    if (p.main) return { title: display(p), sub: T("Agente principal"), body: [...top, voice, this.section(T("Consumo"), ...this.usageBoard({ agent: "default" }))] };

    this.agentTab ??= new Map();
    let tab = this.agentTab.get(p.id) || "summary";
    if (tab === "settings" && !can("team_role")) tab = "summary";
    const open = mine.filter((t) => ACTIVE.has(t.status)), done = mine.filter((t) => !ACTIVE.has(t.status));
    const tabs = h("div.tv-seg.tv-seg--agent", { role: "tablist", "aria-label": T`Secciones de ${display(p)}` },
      [["summary", T("Resumen")], ["tasks", T`Tareas${open.length ? ` ${open.length}` : ""}`], ["usage", T("Consumo")], ["models", T("Seguimiento")], ["settings", T("Ajustes")]]
        .filter(([id]) => ["summary", "tasks", "usage", "models"].includes(id) || can("team_role"))
        .map(([id, label]) => h("button", { type: "button", role: "tab", "aria-selected": String(tab === id),
          on: { click: () => { this.agentTab.set(p.id, id); this.renderTab(); } } }, label)));
    let content;
    if (tab === "summary") {
      const needs = mine.filter((t) => needsYou(t));
      const now = p.current ? this.allTasks.find((t) => t.id === p.current.id) : null;
      content = [
        now ? this.section(T("Ahora"), this.taskRow(now, { showAgent: false })) : null,
        needs.length ? this.section(T`Esperan tu decisión · ${needs.length}`, h("div.tv-list", needs.map((t) => this.taskRow(t, { showAgent: false })))) : null,
      ];
      if (!content.some(Boolean)) content = [this.empty(T("Está libre y no hay nada esperando tu decisión."))];
    } else if (tab === "tasks") {
      content = mine.length ? [
        open.length ? this.section(T`En marcha · ${open.length}`, h("div.tv-list", taskChains(open).map((g) => this.chainBlock(g, { showAgent: false })))) : null,
        done.length ? this.section(T`Terminadas · ${done.length}`, this.paged(done, `agent:${p.id}`, 10, (t) => this.taskRow(t, { showAgent: false }))) : null,
      ] : [this.empty(T("Todavía no tiene tareas."))];
    } else if (tab === "usage") {
      content = this.usageBoard({ agent: p.id });
    } else if (tab === "models") {
      content = this.modelTrack(p);
    } else {
      content = [this.agentRole(p), this.agentModel(p), this.agentCoder(p), this.agentEffort(p), this.agentEyes(p), voice, this.dangerZone(p)];   // Programa con · Mira con
    }
    return { title: display(p), sub: p.runs?.model || p.model, body: [...top, tabs, ...[content].flat(Infinity)] };
  }

  // ------------------------------------------------------------ Cuentas y permisos (users.py)
  // La lista; cada cosa se hace en su propia pantalla (vAccount), que guarda lo escrito aunque se redibuje.
  _askUsers() { if (!this.accounts && !this._usersAsked) { this._usersAsked = true; this.d.send({ type: "users" }); } }

  usersSection() {
    this._askUsers();
    const a = this.accounts;
    if (!a) return [skeleton("rows", 3)];
    const me = a.me || {};
    const go = (id, user) => () => this.openAccount(id, user);
    const item = (icon, title, sub, on) => h("button.tv-row.tv-acct", { type: "button", on: { click: on } },
      h("span.tv-acct__i", { html: svg(icon) }), h("span.tv-row__main", h("span.tv-row__title", title), h("span.tv-row__meta", sub)), h("span.tv-chev", { html: svg("chev") }));
    const person = (u) => {
      const self = u.username === me.username;
      const av = h("span.tv-av.tv-av--sm", { "aria-hidden": "true" }, (u.name || u.username)[0].toUpperCase());
      av.style.setProperty("--h", hue(u.username));
      return h("button.tv-row.tv-acct", { type: "button", on: { click: self ? go("password") : go("user", u.username) } }, av,
        h("span.tv-row__main", h("span.tv-row__title", u.name, self ? h("small.tv-acct__me", T("vos")) : null), h("span.tv-row__meta", u.username, u.two_factor === "on" ? ` · ${T("doble factor")}` : "")),
        h("span.tv-user__role", u.role_label), h("span.tv-chev", { html: svg("chev") }));
    };
    const users = a.users || [];
    const notes = (a.my_notes || []).length, keys = (a.mcp_keys || []).length;
    return [
      me.role === "dueno" ? this.section(T`Personas · ${users.length}`,
        h("div.tv-list", users.map(person)),
        this.btn(h("span", { html: T`${svg("plus")} Sumar a alguien` }), "tv-btn--add tv-btn--wide", go("add")),
        h("p.tv-hint", T`Cada persona entra con su usuario y tiene su propia charla con ${mainName()}, que comparte lo del equipo y los proyectos.`)) : null,
      me.role === "dueno" ? this.section(T("Terminal de los proyectos"),
        h("label.tv-field", h("span.tv-field__label", T("Quién puede escribir comandos")),
          h("select.tv-input", { on: { change: (e) => this.d.send({ type: "term_who", who: e.target.value }) } },
            [["dev", T("Desarrolladores, Líderes y Dueños")], ["lider", T("Líderes y Dueños")], ["dueno", T("Solo Dueños")], ["off", T("Nadie")]].map(([k, v]) => h("option", { value: k, selected: k === terminalWho() }, v)))),
        h("p.tv-hint", T("Los demás igual ejecutan los programas y les contestan. Al cambiarlo se cierran las terminales de quien ya no puede."))) : null,
      this.section(T("Mi cuenta"),
        me.role === "dueno" ? null : h("p.tv-hint", h("b", me.name || me.username || ""), ` · ${me.role_label || ""}: ${ROLE_HINT[me.role] || ""}.`),
        h("div.tv-list",
          item("lock", T("Cambiar mi contraseña"), me.username || "", go("password")),
          item("lock", T("Doble factor"), a.tfa?.on ? T`Activado · ${a.tfa.left} códigos de respaldo` : T("Sin activar: pedí también un código de tu teléfono"), go("tfa")),
          item("people", T`Lo que ${mainName()} sabe de vos`, notes ? `${notes} ${notes === 1 ? T("cosa") : T("cosas")}` : T("todavía nada"), go("notes")),
          item("link", T("Conectar un asistente (MCP)"), keys ? `${keys} ${keys === 1 ? T("clave") : T("claves")}` : T("Hermes, Claude, OpenCode…"), go("mcp"))),
        me.username ? h("label.tv-field", h("span.tv-field__label", T("Idioma de la app")),
          h("select.tv-input", { "aria-label": T("Idioma de la app"), on: { change: (e) => this.d.send({ type: "ui_lang", lang: e.target.value }) } },
            Object.entries(LANGS).map(([k, v]) => h("option", { value: k, selected: k === LANG }, v))),
          me.role === "dueno" ? h("p.tv-hint", T("El de quien instaló HMI es también el de los agentes y el de quienes no eligieron otro.")) : null) : null),
    ];
  }

  openAccount(id, user = "") {
    if (this.accounts) this.accounts.new_key = this.accounts.backups = "";              // una clave nueva se ve una sola vez
    this.acct = { id, user, busy: false, error: "", role: id === "add" ? "dev" : (this.accounts?.users || []).find((u) => u.username === user)?.role, show: false };
    this.push({ kind: "account", id: user ? `${id}:${user}` : id });
  }

  vAccount() {
    this._askUsers();
    const a = this.accounts, st = this.acct;
    if (!a || !st) return { title: T("Cuentas y permisos"), body: [skeleton("rows", 3)] };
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
    if (st.id === "tfa") {
      const t = a.tfa || {}, title = T("Doble factor"), sub = me.username;
      const code = () => text("code", codeAttrs()), pass = () => h("div.tv-field", h("span.tv-field__label", T("Tu contraseña")), secret("cur", { autocomplete: "current-password", "aria-label": T("Tu contraseña") }));
      if (a.backups?.length) return { title: T("Tus códigos de respaldo"), sub, body: [backupsView(a.backups)],
        bar: this.btn(T("Ya los guardé"), "tv-btn--primary tv-btn--wide", () => { a.backups = null; this.acct = null; this.stack.pop(); this.render(); }) };
      if (t.on) return { title, sub, body: [err,
        h("p.tv-hint", T`Está activado: para entrar hacen falta tu contraseña y el código de tu teléfono. Te quedan ${t.left} códigos de respaldo.`),
        h("p.tv-hint", T("Para cambiar de teléfono o tener códigos de respaldo nuevos, desactivalo y volvé a activarlo.")),
        pass(), field(T("Código de tu app, o uno de respaldo"), code())],
      bar: this.btn(st.busy ? T("Desactivando…") : T("Desactivar"), "tv-btn--danger tv-btn--wide", () => send({ type: "tfa_off", current: st.cur || "", code: st.code || "" }), { disabled: !!st.busy }) };
      if (st.setup) return { title: T("Asociá tu teléfono"), sub, body: [err, setupView(st.setup),
        field(T("Después, escribí el código de 6 números que muestra:"), code())],
      bar: this.btn(st.busy ? T("Comprobando…") : T("Activar"), "tv-btn--primary tv-btn--wide", () => send({ type: "tfa_on", code: st.code || "" }), { disabled: !!st.busy }) };
      return { title, sub, body: [err,
        h("p.tv-hint", T("Además de tu contraseña, HMI te va a pedir un código de 6 números que cambia cada 30 segundos y solo está en tu teléfono. Si alguien descubre tu contraseña, no le alcanza para entrar.")),
        me.username && (a.users?.length || me.role !== "dueno") ? pass() : h("p.tv-hint", T("Primero creá tu cuenta de Dueño."))],
      bar: this.btn(st.busy ? T("Preparando…") : T("Empezar"), "tv-btn--primary tv-btn--wide", () => send({ type: "tfa_begin", current: st.cur || "" }), { disabled: !!st.busy }) };
    }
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
    const opts = [{ v: "", label: T`Lo mismo que ${mainName()}` }, ...seeing];
    if (now && !opts.some((o) => o.v === now)) opts.push({ v: now, label: `${cur.url.replace(/^https?:\/\//, "")} · ${short(cur.model)}` });
    const chosen = this.drafts.get(key) ?? now;
    const sel = h("select.tv-input", { "aria-label": T`Con qué mira ${display(p)}`,
      on: { change: (e) => { this.drafts.set(key, e.target.value); this.render(); } } },
      opts.map((o) => h("option", { value: o.v, selected: o.v === chosen }, o.label)));
    return this.section(T("Mira con"),
      h("p.tv-hint", seeing.length
        ? T("El modelo de visión al que le pasa las imágenes (capturas, fotos) con la herramienta «mirar». Programa con su modelo y mira con este, aunque tenga poco contexto.")
        : T("Ningún servidor tiene un modelo que vea imágenes. Sumá uno en Más → Servidores.")),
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
    if (!this.oc) return this.section(T("Programa con"), skeleton("items", 1));
    const key = `agentmodel:${p.id}`;
    const chosen = this.drafts.has(key) ? this.drafts.get(key) : p.opencode;
    const sel = this.modelSelect(chosen, { withDefault: true, label: T`Modelo de OpenCode de ${display(p)}` });
    sel.addEventListener("change", (e) => { this.drafts.set(key, e.target.value); this.render(); });
    const changed = (chosen || "") !== (p.opencode || "");
    const effective = chosen || this.oc.model;
    return this.section(T("Programa con"),
      h("p.tv-hint", (p.opencode ? T`Elegido: ${p.opencode}.` : T`Ahora usa el predeterminado (${this.oc.model || T("sin definir")}).`)
        + T(" De tus servidores, gratis de OpenCode o de tus cuentas (Más → Servidores).")),
      !changed && p.runs?.state === "sub" ? h("div.tv-swap", { role: "status" },
        h("p", h("b", T`Ahora trabaja con ${p.runs.model}.`), " ", T`El que elegiste, ${p.runs.wants}, no puede: ${p.runs.why}. Cuando pueda, vuelve solo.`),
        p.runs.id ? this.btn(T`Dejar ${p.runs.model}`, "", () => this.d.send({ type: "agent_opencode", agent: p.id, model: p.runs.id })) : null) : null,
      sel,
      h("div.tv-actions",
        this.btn(this.ocTesting === effective ? T("Probando…") : T("Probar"), "", () => this.test(effective), { disabled: this.ocTesting === effective }),
        changed ? this.btn(T("Guardar"), "tv-btn--primary", () => { this.d.send({ type: "agent_opencode", agent: p.id, model: chosen || "" }); this.drafts.delete(key); }) : null),
      this.testResult(effective));
  }

  /** El programa con que escribe el código. El modelo se elige aparte. */
  agentCoder(p) {
    const list = this.data?.coders || [], now = list.find((c) => c.id === p.coder);
    if (list.length < 2 || !now) return null;
    if (now.id === "syndicoder") this._askNodes();
    const uses = this._programs(p), at = (this.nodes || []).flatMap((n) => (n.models || []).filter((m) => this._ocId(n, m) === uses).map((m) => `${n.url}|${m}`))[0];
    return this.section(T("Herramienta para programar"),
      h("div.tv-filter", { role: "group", "aria-label": T`Con qué herramienta programa ${display(p)}` },
        list.map((c) => h("button.tv-fchip", { type: "button", "aria-pressed": String(c.id === p.coder), disabled: !can("agent_coder") || (!c.ok && c.id !== p.coder),
          on: { click: () => { if (c.id !== p.coder) { p.coder = c.id; this.d.send({ type: "agent_coder", agent: p.id, coder: c.id }); this.render(); } } } }, c.label))),
      now.id === "opencode"
        ? h("p.tv-hint", T("OpenCode es la de siempre: usa todas las herramientas de HMI."))
        : [h("p.tv-hint", T("Syndicoder es liviano y está hecho para modelos que corren en tu casa. Es experimental: no mira imágenes, no saca capturas, no usa la base de datos ni los planos."), " ",
            T("Si no puede con una tarea, por el modelo o por el tipo de proyecto, la hace OpenCode y te avisa.")),
          at ? h("div.tv-actions", this.btn(T("Ver con qué valores trabaja"), "", () => this.push({ kind: "model", id: at }))) : null,
          h("p.tv-hint", T("Lo creó S4MPL3BI4S y es de código abierto (MIT):"), " ", h("a", { href: now.url, target: "_blank", rel: "noopener" }, "github.com/SampleBias/Syndicoder"))]);
  }

  /** Cambiarle el rol: con qué instrucciones trabaja y si puede modificar archivos. */
  agentRole(p) {
    const roles = this.data?.roles || [];
    if (!can("team_role") || !roles.length) return null;
    const ask = this.roleAsk?.id === p.id ? roles.find((r) => r.id === this.roleAsk.role) : null;
    const waiting = this.allTasks.filter((t) => t.assignee === p.id && ["todo", "ready", "scheduled", "blocked", "triage"].includes(t.status)).length;
    const pick = (role) => { this.roleAsk = role ? { id: p.id, role } : null; this.render(); };
    return this.section(T("Rol"),
      h("div.tv-filter.tv-roles", roles.map((r) => h("button.tv-fchip", { type: "button", "aria-pressed": String((ask?.id || p.class) === r.id), disabled: !!p.current || !!this.roleBusy,
        on: { click: () => pick(r.id === p.class ? null : r.id) } }, h("span.tv-rolei", { html: r.id === "custom" && p.class === "custom" ? iconOf(p) : roleIcon(r.id) }), AGENT_ROLE[r.id] || r.label))),
      p.current ? h("p.tv-hint", T("Está trabajando: se puede cambiar cuando termine.")) : null,
      ask ? h("div.tv-card",
        h("p", h("b", T`${display(p)} pasa a ${AGENT_ROLE[ask.id] || ask.label}`)),
        ask.description ? h("p", ask.description) : null,
        h("p.tv-hint", ["security", "research"].includes(ask.id) ? T("En el código solo va a leer e informar: no modifica archivos.") : T("Va a poder modificar los archivos de sus proyectos."),
          " ", T("Conserva su nombre, voz, modelo, proyectos e historial.")),
        p.own_soul ? h("p.tv-hint", T("Tiene instrucciones propias o de una versión anterior: se reemplazan por las del rol nuevo (queda una copia).")) : null,
        waiting ? h("p.tv-hint", T`Tiene ${waiting} tareas pendientes de su rol actual: si no van con el nuevo, pasáselas a otro.`) : null,
        h("div.tv-actions", this.btn(T("Cambiar el rol"), "tv-btn--primary", () => { this.roleBusy = true; this.d.send({ type: "team_role", agent: p.id, role: ask.id }); this.render(); }, { disabled: !!this.roleBusy }),
          this.btn(T("Cancelar"), "", () => pick(null)))) : p.class === "custom" ? this.agentLook(p) : null);
  }

  /** Rol propio («Especial»): cómo se llama y con qué ícono se lo reconoce. `st`: {label, icon}. */
  rolePicker(st, changed = () => {}) {
    const now = st.icon || "spark";
    return [
      field(T("¿Cómo se llama su rol?"), h("input.tv-input", { value: st.label || "", maxLength: 24, placeholder: T("ej. Contabilidad"), autocomplete: "off",
        on: { input: (e) => { st.label = e.target.value; changed(); } } })),
      field(T("Ícono"), h("div.tv-icons", { role: "group", "aria-label": T("Ícono") }, PICK_ICONS.map(([id, name]) => h("button.tv-icons__b", { type: "button", title: name, "aria-label": name,
        "aria-pressed": String(id === now), html: roleSvg(id), on: { click: () => { st.icon = id; this.render(); } } })))),
    ];
  }

  /** Cambiarle el nombre y el ícono a un rol propio que ya existe. */
  agentLook(p) {
    const key = `look:${p.id}`, was = { label: p.look?.label || "", icon: p.look?.icon || "" };
    if (!this.drafts.has(key)) this.drafts.set(key, { ...was });
    const st = this.drafts.get(key);
    const save = this.btn(T("Guardar"), "tv-btn--primary", () => { this.d.send({ type: "team_role", look: true, agent: p.id, icon: st.icon, label: st.label.trim() });
      p.look = { icon: st.icon, label: st.label.trim() }; this._dirty(); this.drafts.delete(key); this.render(); });
    const sync = () => { save.disabled = st.label.trim() === was.label && (st.icon || "spark") === (was.icon || "spark"); };
    sync();
    return h("div.tv-look", this.rolePicker(st, sync), h("div.tv-actions", save));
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
    const tidy = (id) => (/\.gguf$/i.test(id) ? id.split("/").pop().replace(/(-0000\d-of-0000\d)?\.gguf$/i, "") : id);     // el archivo, sin la ruta
    const names = new Map([...(m.providers || []), ...(m.accounts || [])].map((p) => [p.id, p.name]));
    const groups = new Map();
    for (const id of m.models || []) { const g = id.split("/")[0]; if (!groups.has(g)) groups.set(g, []); groups.get(g).push(id); }
    const order = [...OC_GROUPS.map(([k]) => k), ...[...groups.keys()].filter((k) => !OC_GROUPS.some(([g]) => g === k))];
    return h("select.tv-input", { "aria-label": label },
      withDefault ? h("option", { value: "", selected: !value }, T`El predeterminado${m.model ? ` (${tidy(m.model)})` : ""}`) : null,
      order.filter((g) => groups.has(g)).map((g) => h("optgroup", { label: (OC_GROUPS.find(([k]) => k === g) || [g, names.get(g) || g])[1] },
        groups.get(g).filter((id, i, all) => id === value || !all.some((x, j) => x !== id && tidy(x) === tidy(id) && (x === value || j < i))).map((id) => h("option", { value: id, selected: id === value }, tidy(id.slice(g.length + 1)))))));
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
    clearTimeout(this._ocTimer);              // el servidor corta a los 120 s: si no llegó nada, no queda trabado
    this._ocTimer = setTimeout(() => this.ocTested({ model, ok: false, error: T("no llegó la respuesta: probá de nuevo") }), 140000);
    this.render();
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
    if (!this.help) return { title: T("Ayuda"), body: [skeleton("tabs", 1, "items", 6)] };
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
    if (!this.help) return { title: T("Ayuda"), body: [skeleton("text", 14)] };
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
    if (kind === "task") return this.taskForm(preset);
    const key = `form:${kind}`;
    if (Object.keys(preset).length || !this.drafts.has(key)) {
      this.drafts.set(key, { agent: "", project: "", title: "", body: "", model: "", parent: "", name: "", description: "", role: "dev", soul: "", ...preset });
    }
    this.push({ kind: "form", form: kind });
  }

  /** Nueva tarea. Lo que quedó a medio armar para ese mismo lugar (proyecto o agente) se retoma: no se pisa. */
  taskForm(preset = {}) {
    const key = `form:task:${preset.parent || (preset.lockProject ? preset.project : preset.agent ? `@${preset.agent}` : "")}`;
    const resumed = !preset.parent && this._hasTask(this.drafts.get(key));
    if (!resumed) this._newTask(key, preset);
    this.push({ kind: "form", form: "task", id: key, key, preset, resumed });
  }

  _newTask(key, preset) {
    this.drafts.set(key, { agent: "", project: this.lastProject || "", title: "", body: "", model: "", parent: "", then: [], say: "", ...preset });
  }

  _hasTask(st) {
    return !!st && ([st.say, st.title, st.body].some((x) => (x || "").trim()) || !!st.then?.length || (!!this.drafting && this.draftFor === st));
  }

  /** Guarda en este dispositivo las tareas a medio armar. */
  _keepTasks() {
    clearTimeout(this._keepTimer);
    this._keepTimer = setTimeout(() => {
      const out = {};
      for (const [k, st] of this.drafts) if (k.startsWith("form:task") && this._hasTask(st)) out[k] = { ...st, at: (st.at ||= Date.now()) };
      this.d.store?.set("taskDrafts", out);
    }, 300);
  }

  /** Al salir del formulario mientras se dicta: se cierra el micrófono y lo dicho se procesa igual. */
  _leaveTask() {
    if (this.drafting === "listening" && this.draftFor) this.dictate(this.draftFor);
  }

  forgetTasks() { for (const k of [...this.drafts.keys()]) if (k.startsWith("form:task")) this._dropTask(k); }

  _dropTask(key) {
    const st = this.drafts.get(key);
    if (st && this.draftFor === st) {
      if (this.drafting === "listening") this.d.dictation?.stop();
      this.drafting = this.draftFor = null;
    }
    this.drafts.delete(key);
    this._keepTasks();
  }

  /** Tareas a medio armar: una tarjeta para volver a cada una, en las pantallas del equipo. */
  pendingTasks() {
    if (!can("team_assign")) return null;
    const list = [...this.drafts].filter(([k, st]) => k.startsWith("form:task") && !(this.busy && k === this.sentTask) && this._hasTask(st));
    if (!list.length) return null;
    return h("div.tv-list.tv-pend", list.map(([key, st]) => {
      const busy = this.drafting && this.draftFor === st, steps = 1 + (st.then?.length || 0);
      const meta = [busy ? T("Armando…") : T("Sin asignar"), steps > 1 ? T`${steps} pasos` : null, st.project ? this.projectName(st.project) : null].filter(Boolean).join(" · ");
      return h("div.tv-pend__row",
        h("button.tv-row.tv-row--wait", { type: "button", on: { click: () => this.push({ kind: "form", form: "task", id: key, key, preset: this._presetOf(st), resumed: true }) } },
          h("span.tv-row__main", h("span.tv-row__title", (st.title || "").trim() || titleFrom(st.body || st.say) || T("Nueva tarea")), h("span.tv-row__meta", meta)),
          h("span.tv-chev", { html: svg("chev") })),
        this.btn(T("Descartar"), "tv-btn--sm", (e) => {
          const b = e.currentTarget;                 // dos toques: no tiene vuelta atrás
          if (!b.classList.contains("is-confirm")) { b.classList.add("is-confirm", "tv-btn--danger"); b.textContent = T("¿Seguro?"); setTimeout(() => b.isConnected && this._soft(), 4000); return; }
          this._dropTask(key); this.render();
        }));
    }));
  }

  _presetOf(st) {
    if (st.parent) return { agent: st.agent, project: st.project, parent: st.parent };
    return st.lockProject ? { project: st.project, lockProject: true } : {};
  }

  vForm(s) {
    const st = this.drafts.get(s.key || `form:${s.form}`) || {};
    const bind = (field) => (e) => { st[field] = e.target.value; if (e.target.tagName === "TEXTAREA") grow(e.target); };
    if (s.form === "import") return this.vImport(s);
    if (s.form === "project") return this.vProjectForm(s, st);
    if (s.form === "agent") {
      const roles = this.data?.roles || [];
      const role = roles.find((r) => r.id === st.role) || roles[0] || {};
      return {
        title: T("Nuevo subagente"),
        body: [
          field(T("Nombre"), h("input.tv-input", { value: st.name, maxLength: 24, placeholder: T("ej. lucia"), autocomplete: "off", autocapitalize: "none", on: { input: bind("name") } }),
            T("Minúsculas, sin acentos ni espacios.")),
          field(T("Rol"), h("div.tv-pick.tv-pick--col", roles.map((r) => h("button.tv-option.tv-option--role", { type: "button", "aria-pressed": String(r.id === st.role),
            on: { click: () => { st.role = r.id; st.description = r.description; st.soul = ""; this.render(); } } },
          h("span.tv-rolei", { html: r.id === "custom" ? roleSvg(st.icon || "spark") : roleIcon(r.id) }),
          h("span.tv-option__txt", h("b", r.label), h("small", r.description || T("Un rol tuyo: le ponés nombre, ícono y qué hace."))))))),
          st.role === "custom" ? this.rolePicker(st) : null,
          field(T`Qué hace (para que ${mainName()} sepa qué encargarle)`, h("textarea.tv-input", { rows: 3, maxLength: 400, value: st.description ?? role.description ?? "", on: { input: bind("description") } })),
          h("details.tv-more", h("summary", T("Personalidad (avanzado)")),
            h("textarea.tv-input", { rows: 8, maxLength: 6000, value: st.soul || (role.soul || "").replaceAll("{name}", st.name || "{name}"), on: { input: bind("soul") } })),
          h("p.tv-hint", T`Nace con memoria propia y limpia (sin la de ${mainName()}) y su carpeta en ~/equipo.`),
        ],
        bar: this.btn(this.busy ? T("Creando…") : h("span", { html: T`${svg("plus")} Crear subagente` }), "tv-btn--add tv-btn--wide", () => {
          const name = (st.name || "").trim().toLowerCase();
          if (!/^[a-z][a-z0-9-]{1,23}$/.test(name)) return this.d.toast(T("Nombre: minúsculas, números y guiones; empieza con letra (2 a 24)."));
          this.busy = true; this.render();
          this.d.send({ type: "team_create", name, role: st.role, description: st.description ?? role.description, icon: st.icon || "", label: (st.label || "").trim(), soul: (st.soul || "").replaceAll("{name}", name) });
        }, { disabled: this.busy }),
      };
    }
    return this.vTaskForm(s, st, bind);
  }

  /** Quién toma un paso que era para alguien de afuera: uno con su mismo rol; si no, quien programa; si no, el primero. */
  bestFor(id, subs) {
    const cls = this.person(id)?.class;
    return (subs.find((p) => cls && cls !== "custom" && p.class === cls) || subs.find((p) => p.class === "dev") || subs[0])?.id || "";
  }

  /** Nueva tarea, en dos momentos: contarla (hablando o escribiendo) y revisar quién hace cada parte antes de asignar. */
  vTaskForm(s, st, bind) {
    this._keepTasks();
    const all = this.subagents;
    if (!all.length) return { title: T("Nueva tarea"), body: this.empty(T("Todavía no hay subagentes. Creá uno primero."), this.btn(h("span", { html: T`${svg("plus")} Nuevo subagente` }), "tv-btn--add", () => { this.stack.pop(); this.form("agent"); })) };
    st.then ??= [];
    const crew = st.project ? new Set(this.crew(st.project)) : null;             // en un proyecto, solo su equipo
    const subs = crew ? all.filter((p) => crew.has(p.id)) : all;
    const steps = [st, ...st.then];
    if (subs.length) for (const x of steps) if (!subs.some((p) => p.id === x.agent)) x.agent = this.bestFor(x.agent, subs);
    const projects = this.data?.projects || [];
    const parent = st.parent ? this.allTasks.find((t) => t.id === st.parent) : null;
    const fixedProject = st.lockProject && st.project ? projects.find((p) => p.slug === st.project) : null;
    const d = this.draftFor === st ? this.drafting : null;
    const ready = !d && !!(st.manual || st.parent || (st.body || "").trim() || (st.title || "").trim());
    const nobody = subs.length ? null : h("p.tv-hint.tv-hint--err", T("Este proyecto no tiene a nadie en su equipo: sumalos desde su ficha."));
    const top = [
      parent ? h("p.tv-hint", T`Sigue a la tarea «${parent.title}»: el agente ve lo que entregó.`) : null,
      s.resumed ? h("div.tv-resumed", h("span.tv-hint", T("Seguís con la tarea que habías dejado sin asignar.")),
        h("button.tv-link", { type: "button", on: { click: () => { this._dropTask(s.key); this._newTask(s.key, s.preset); s.resumed = false; this.render(true); } } }, T("Empezar de cero"))) : null,
    ];
    const title = st.parent ? T("Pedir cambios") : T("Nueva tarea"), sub = fixedProject ? T`en ${fixedProject.name}` : null;

    if (!ready) {                                    // 1. contarla
      return { title, sub, body: [...top, this.sayBox(st, d, true), nobody,
        subs.length ? h("div.tv-share", h("span.tv-share__faces", subs.slice(0, 5).map((p) => this.avatar(p, "sm"))),
          h("p.tv-hint", !crew ? T("Se elige sola a quién le toca cada parte, según lo que sabe hacer cada uno. Lo revisás antes de asignar.")
            : subs.length === 1 ? T`La hace ${display(subs[0])}, que es quien trabaja en este proyecto. La revisás antes de asignar.`
            : T("Se reparte sola entre el equipo del proyecto, según lo que sabe hacer cada uno. Lo revisás antes de asignar."))) : null,
        d ? null : h("button.tv-link.tv-say__manual", { type: "button", on: { click: () => { st.manual = true; this.render(true); } } }, T("Prefiero completarla a mano"))],
      bar: !subs.length ? null : d === "listening" ? this.btn(T("Terminé de hablar"), "tv-btn--add tv-btn--wide", () => this.dictate(st))
        : this.btn(d ? T("Armando…") : T("Armar la tarea"), "tv-btn--add tv-btn--wide", () => this.draftFrom(st), { disabled: !!this.drafting }) };
    }

    // 2. revisar y asignar
    const many = steps.length > 1;
    const step = (x, i) => {
      const p = this.person(x.agent) || { id: x.agent }, picking = this._picking?.st === st && this._picking.i === i;
      const set = (id) => { x.agent = id; this._picking = null; this.render(); };
      return h("section.tv-then",
        many ? h("div.tv-then__head", h("b", i ? T`${i + 1}. Cuando termine lo anterior` : T("1. Primero")),
          i ? h("button.tv-icon", { type: "button", "aria-label": T("Quitar este paso"), title: T("Quitar"), html: svg("close"),
            on: { click: () => { st.then.splice(i - 1, 1); this._picking = null; this.render(); } } }) : null) : null,
        subs.length ? h("div.tv-who", this.avatar(p, "sm"),
          h("span.tv-who__txt", h("b", T`La hace ${display(p)}`), h("small", [p.class ? roleOf(p) : null, p.current ? T("trabajando") : T("libre"), p.runs?.model || p.runs?.note].filter(Boolean).join(" · "))),
          subs.length > 1 ? h("button.tv-link", { type: "button", "aria-expanded": String(picking), "aria-label": T`Cambiar quién hace el paso ${i + 1}`,
            on: { click: () => { this._picking = picking ? null : { st, i }; this.render(); } } }, picking ? T("Listo") : T("Cambiar")) : null) : null,
        picking ? h("div.tv-pick.tv-pick--sm", subs.map((q) => h("button.tv-option.tv-option--agent", { type: "button", "aria-pressed": String(q.id === x.agent), on: { click: () => set(q.id) } },
          this.avatar(q, "xs"), h("span", h("b", display(q)), h("small", [q.class ? roleOf(q) : null, q.runs?.model].filter(Boolean).join(" · ")))))) : null,
        h("input.tv-input", { value: x.title || "", maxLength: 140, "aria-label": T("Título"), placeholder: i ? T("Título") : T("Título (si lo dejás vacío, sale del pedido)"), autocomplete: "off", on: { input: (e) => { x.title = e.target.value; } } }),
        h(`textarea.tv-input${many ? "" : ".tv-input--long"}`, { rows: many ? 3 : 6, value: x.body || "", maxLength: 6000, "aria-label": T("¿Qué tiene que hacer?"),
          placeholder: i ? T("¿Qué tiene que hacer con lo que entregó el paso anterior?") : T("Explicalo como a una persona: qué querés, con qué datos y cómo se verifica."),
          on: { input: (e) => { x.body = e.target.value; grow(e.target); } } }));
    };
    const addThen = st.then.length < 3 && !st.parent && subs.length ? h("button.tv-link.tv-then__add", { type: "button",
      on: { click: () => { st.then.push({ agent: subs.find((p) => p.id !== st.agent)?.id || st.agent, title: "", body: "" }); this.render(); } } },
      h("span", { html: svg("plus") }), T("Agregar un paso para cuando termine")) : null;
    const models = this.oc?.models || [];
    const at = this.assignAt;
    return {
      title, sub,
      body: [...top,
        st.parent ? null : h("details.tv-more.tv-said", { "data-fold": "said" }, h("summary", (st.say || "").trim() ? T("Lo que pediste") : T("Contarla con tus palabras")), this.sayBox(st, d)),
        st.outside?.length ? h("p.tv-note", T`${st.outside.map((id) => display(this.person(id) || { id })).join(", ")} no trabaja en este proyecto: esa parte quedó para alguien del equipo. Si querés que participe, sumalo desde la ficha del proyecto.`) : null,
        nobody,
        fixedProject || st.parent ? null : field(T("Proyecto"), h("div.tv-pick", h("button.tv-option", { type: "button", "aria-pressed": String(!st.project), on: { click: () => { st.project = ""; this.render(); } } }, h("b", T("Suelta")), h("small", T("carpeta propia"))),
          projects.map((p) => h("button.tv-option", { type: "button", "aria-pressed": String(p.slug === st.project), on: { click: () => { st.project = p.slug; this.render(); } } }, h("b", p.name), h("small", T`${p.commits} cambios`))))),
        h("div.tv-thens", steps.map(step)),
        addThen,
        models.length ? h("details.tv-more", h("summary", T("Modelo para programar (avanzado)")),
          h("select.tv-input", { on: { change: bind("model") } }, h("option", { value: "" }, T`El predeterminado${this.oc?.model ? ` (${this.oc.model})` : ""}`),
            models.filter((x) => x !== this.oc?.model).map((x) => h("option", { value: x, selected: x === st.model }, x)))) : null,
      ],
      bar: !subs.length ? null : this.btn(this.busy ? (at?.total > 1 ? T`Creando la tarea ${at.n} de ${at.total}…` : T("Asignando…"))
        : h("span", { html: svg("plus") }, many ? T`Asignar las ${steps.length} tareas` : T`Asignar a ${display(this.person(st.agent) || { id: st.agent })}`), "tv-btn--add tv-btn--wide", () => {
        if (this.busy) return;
        const body = (st.body || "").trim();
        if (!body) return this.d.toast(T("Contá qué tiene que hacer (escribiendo arriba o con el micrófono)."));
        const then = st.then.map((x) => ({ agent: x.agent, title: (x.title || "").trim() || titleFrom(x.body || ""), body: (x.body || "").trim() }));
        if (then.some((x) => !x.body || !x.agent)) return this.d.toast(T("Completá a quién y qué tiene que hacer en cada paso que sigue (o quitalo)."));
        this.sentTask = s.key;
        this.busy = true; this.assignAt = null; this._picking = null;
        this.lastProject = st.project || "";
        // la clave identifica el pedido: si se corta la conexión y se manda otra vez, el servidor no lo repite
        this.assigning = { type: "team_assign", key: `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`, agent: st.agent, title: (st.title || "").trim() || titleFrom(body), body,
          model: st.model || "", parent: st.parent || "", project: st.project || "", then };
        this.render();
        this.d.send(this.assigning);
      }, { disabled: this.busy }),
    };
  }

  /** El cuadro para contar la tarea (o el proyecto: `st.what`): micrófono y texto. Grande cuando es lo único que hay en pantalla. */
  sayBox(st, d, big = false) {
    const prj = st.what === "project";
    const say = h("textarea.tv-input.tv-say__text", { rows: big ? 4 : 3, maxLength: 3000, value: st.say || "", "aria-label": prj ? T("Contá el proyecto") : T("Contá la tarea"),
      placeholder: prj ? T("ej. «Una app para anotar los gastos de casa entre los cuatro, que se use desde el celular»") : st.lockProject ? T("ej. «Agregar modo oscuro y que después alguien revise cómo se ve en el celular»") : T("ej. «Que Atlas agregue modo oscuro a la app y cuando termine que Cipher revise la seguridad»"),
      on: { input: (e) => { st.say = e.target.value; grow(e.target); } } });
    const on = d === "listening", label = on ? T("Terminar de hablar") : T("Dictar");
    const mic = h(`button.tv-say__mic${on ? ".is-on" : ""}`, { type: "button", "aria-label": label, title: label, disabled: this.drafting === "thinking",
      html: on ? svg("stop") : '<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
      on: { click: () => this.dictate(st) } });
    const status = voiceStatus(d, { level: this.d.dictation?.level, since: this.dictSince, heard: this.dictHeard,
      thinking: this.dictVoice ? T("Procesando lo que dijiste…") : prj ? T`${mainName()} está armando el proyecto…` : T`${mainName()} está armando la tarea…` });
    if (big) return h("section.tv-say.tv-say--big", h("b.tv-say__ask", prj ? T("¿Qué proyecto querés hacer?") : T("¿Qué querés que hagan?")), mic, d ? null : h("small", T("Tocá y contalo hablando, o escribilo acá")), status, say);
    return h("section.tv-say", h("div.tv-say__row", say, mic), status,
      this.btn(d === "thinking" ? T("Armando…") : prj ? T("Volver a armarlo") : T("Volver a armarla"), "tv-btn--sm", () => this.draftFrom(st), { disabled: !!this.drafting }));
  }

  // ------------------------------------------------------------ tarea dictada
  /** Micrófono del formulario: primer toque graba, segundo toque manda el audio para armar el borrador. */
  async dictate(st) {
    if (this.drafting === "listening") {
      this.drafting = "thinking";          // ya: salir de la pantalla puede llamar otra vez antes de que cierre el micrófono
      const rec = await this.d.dictation?.stop();
      if (!rec) { this.drafting = null; return this.render(); }
      if (rec.duration < 0.6) { this.drafting = null; this.d.toast(T("Muy corto: hablá un poco más.")); return this.render(); }
      if (this.draftFor !== st) return;    // la descartó mientras tanto
      this.dictVoice = true; this.dictHeard = "";
      this.render();
      this.d.send({ type: st.what === "project" ? "project_draft" : "task_draft", data: rec.data, mime: rec.mime, project: st.lockProject ? st.project : "" });
      return;
    }
    if (this.drafting) return;
    try { await this.d.dictation.start(); }
    catch (e) { return this.d.toast(e?.name === "NotAllowedError" ? T("Permiso de micrófono denegado.") : T("No pude abrir el micrófono.")); }
    this.drafting = "listening";
    this.draftFor = st;
    this.dictSince = Date.now(); this.dictHeard = "";
    this.render();
  }

  draftFrom(st) {
    const text = (st.say || "").trim();
    if (this.drafting) return;
    if (!text) return this.d.toast(st.what === "project" ? T("Contá de qué se trata, escribiendo o con el micrófono.") : T("Escribí arriba qué querés que haga el equipo, o tocá el micrófono."));
    this.drafting = "thinking"; this.dictVoice = false; this.dictHeard = "";
    this.draftFor = st;
    this.render();
    this.d.send({ type: st.what === "project" ? "project_draft" : "task_draft", text, project: st.lockProject ? st.project : "" });
  }

  /** Respuesta del servidor: lo que entendió (heard), y después el borrador o el error. */
  onDraft(m) {
    const st = this.draftFor;
    if (!st) return;
    if (m.heard != null) { st.say = m.heard; this.dictHeard = m.heard; this._keepTasks(); return this._soft(); }
    this.drafting = null;
    const show = () => (this.screen.form === (st.what || "task") ? this.render() : this._soft());      // en otra pantalla, sin interrumpir lo que se escribe
    this._keepTasks();
    if (m.error) { this.d.toast(m.error, 6000); return show(); }
    if (st.what === "project") { this.onProjectDraft(st, m); return this.screen.form === "project" ? this.render(true) : this._soft(); }
    const [first, ...rest] = m.draft?.steps || [];
    if (first) {
      Object.assign(st, { agent: first.agent || st.agent, title: first.title, body: first.body, outside: m.draft.outside || [] });
      st.then = rest.map((x) => ({ ...x }));
      if (!st.lockProject && m.draft.project) st.project = m.draft.project;
      this.d.toast(rest.length ? T`Listo: ${rest.length + 1} pasos. Revisalos y asigná.` : T("Listo: revisalo y asigná."));
      if (this.screen.form === "task") return this.render(true);          // cambia de momento: desde arriba
    }
    show();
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
installMinutes(TeamView, { h, svg, display });
installInUse(TeamView, { h, svg, ago, field });
installData(TeamView, { h, svg });
installIdeas(TeamView, { h, svg, display, mainName, grow });
installVoices(TeamView, { h, svg, display, mainName, field });
installUsage(TeamView, { h, svg, display });
installCrew(TeamView, { h, svg, display, ago });
installProjects(TeamView, { h, svg, display, ago, mainName, field, grow, projectKinds, kindOf, needsYou });
installModelTrack(TeamView, { h, svg });
installTerminal(TeamView, { h, svg });
installSettings(TeamView, { h, svg, display, mainName, field, kib, ago });
installConfig(TeamView, { h, svg, display, mainName });
installLocalModel(TeamView, { h });
installBackups(TeamView, { h });
installSkills(TeamView, { h, svg, mainName, field, size, grow });
installProjectAuto(TeamView, { h, svg, display, grow, mainName });
