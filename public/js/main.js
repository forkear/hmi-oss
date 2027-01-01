/* ============================================================
   HMI — app
   ============================================================ */

import { initLook } from "./look.js";
import { backupsView, codeAttrs, setupView } from "./twofactor.js";
import { T, LANG, LOCALE, translateMessage, translatePage } from "./i18n.js";
import { PARENT } from "./config.js";
import { Avatar, STYLES } from "./avatar.js";
import { VoicePlayer, Recorder, unlockAudio, resumeAudio, tapAudio, onAudioBlocked, micSupported, blobToBase64 } from "./audio.js";
import { VoiceLoop } from "./conversation.js";
import { renderMarkdown } from "./markdown.js";
import { Monitor, splitMonitorBlocks, toolName } from "./monitor.js";
import { gallery } from "./gallery.js";
import { Camera, cameraSupported } from "./camera.js";
import { TeamView } from "./team.js";
import { skeleton } from "./skeleton.js";
import { SystemView } from "./system.js";
import { setPerms, can, applyNeeds } from "./perms.js";
import { Notifier } from "./notify.js";
import { swipeBack } from "./swipeback.js";
import { APP_NAME, names, mainName } from "./names.js";
import { Welcome } from "./welcome.js";

let pulseView = null, pulseLoad = null;        // panel Estado (pulse-dash.js), se carga al abrirlo

const $ = (id) => document.getElementById(id);
const el = {
  app: $("app"), stage: $("stage"), log: $("log"), jump: $("jump"),
  input: $("input"), action: $("actionBtn"), talkBtn: $("talkBtn"),
  composeRow: $("composeRow"), recorder: $("recorder"), recCancel: $("recCancel"), recSend: $("recSend"),
  recWave: $("recWave"), recTime: $("recTime"),
  status: $("status"), statusText: $("statusText"),
  voiceBtn: $("voiceBtn"), menuBtn: $("menuBtn"), menu: $("menu"), menuBackdrop: $("menuBackdrop"),
  moods: $("moods"), logout: $("logoutBtn"), ctxVal: $("ctxVal"), ctxFill: $("ctxFill"),
  ctxLine: $("ctxLine"), ctxLineFill: $("ctxLineFill"), ctxLineVal: $("ctxLineVal"),
  login: $("login"), loginForm: $("loginForm"), password: $("password"), loginBtn: $("loginBtn"), loginError: $("loginError"),
  caption: $("caption"), talkPill: $("talkPill"), talkPillText: $("talkPillText"),
  talkMute: $("talkMute"), talkEnd: $("talkEnd"),
  convBtn: $("convBtn"), convTitle: $("convTitle"), convDrawer: $("convDrawer"), convBackdrop: $("convBackdrop"),
  convClose: $("convClose"), convNew: $("convNew"), convSearch: $("convSearch"), convList: $("convList"),
  clearChat: $("clearChatBtn"), summarize: $("summarizeBtn"),
  previewBar: $("previewBar"), previewTitle: $("previewTitle"), previewMeta: $("previewMeta"),
  previewResume: $("previewResume"), previewBack: $("previewBack"), chat: document.querySelector(".chat"),
  composer: $("composer"),
};

const store = {
  get(k, d) { try { const v = localStorage.getItem("hmi." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("hmi." + k, JSON.stringify(v)); } catch { /* sin almacenamiento */ } },
};

// Esta pestaña, para que el servidor la reconozca al reconectar (la reunión sigue sonando acá).
const deviceId = (() => {
  const make = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");
  try {
    const id = sessionStorage.getItem("hmi.device") || make();
    sessionStorage.setItem("hmi.device", id);
    return id;
  } catch { return make(); }
})();

const state = {
  ws: null,
  connected: false,
  reconnectDelay: 1000,
  busy: false,
  turn: null,          // { id, el, body, text, tools: Map, renderQueued }
  tts: store.get("tts", true),
  talk: false,
  recording: false,
  stageManual: null,
  greeted: false,
  speakTarget: null,
  fakeTalkUntil: 0,
  attach: null,        // foto de la galería esperando el próximo mensaje
};

translatePage();

// Estilo del agente principal (por dispositivo): "robot" = el robotito 3D; los demás ahorran batería.
const avatar = new Avatar($("avatar"), store.get("avatarStyle", "robot"));
document.documentElement.dataset.avatar = avatar.style;
const monitor = new Monitor({ root: $("monitor"), body: $("monitorBody"), title: $("monitorTitle") }, {
  onActivity: (turn, kind) => termActivity(turn, kind),
  onReveal: () => setPanel("term"),
});
gallery.init();

/* ============================================================ layout */

const MOOD_LABELS = { neutral: T("CALMA"), joy: T("ALEGRÍA"), love: T("CARIÑO"), sad: T("TRISTEZA"), tired: T("CANSANCIO"),
  angry: T("ENOJO"), surprised: T("SORPRESA") };
const ACT_LABELS = { idle: T("EN ESPERA"), listening: T("ESCUCHANDO"), thinking: T("PROCESANDO"), working: T("EJECUTANDO"),
  speaking: T("HABLANDO"), sleeping: T("DURMIENDO") };
{
  const setMood = avatar.setMood.bind(avatar);
  const setActivity = avatar.setActivity.bind(avatar);
  avatar.setMood = (m) => { setMood(m); $("moodReadout").textContent = T`ÁNIMO // ${MOOD_LABELS[m] || String(m).toUpperCase()}`; };
  avatar.setActivity = (a) => {
    setActivity(a);
    const label = ACT_LABELS[a] || String(a).toUpperCase();
    $("actReadout").textContent = label;
    $("miniAct").textContent = label.charAt(0) + label.slice(1).toLowerCase();
    el.app.dataset.act = a;
    document.documentElement.dataset.act = a;
    pulseView?.setMainActivity(a);
  };
}

/* El robotito se duerme si nadie toca nada por un rato, y se despierta apenas volvés. */
const NAP_AFTER = 120_000;
let lastTouch = performance.now(), napping = false;
{
  const setActivity = avatar.setActivity;
  avatar.setActivity = (a) => { napping = false; lastTouch = performance.now(); setActivity(a); };
  const touch = () => {
    lastTouch = performance.now();
    if (napping) { avatar.setActivity("idle"); idleStatus(); }
  };
  for (const ev of ["pointerdown", "pointermove", "keydown", "wheel"]) window.addEventListener(ev, touch, { passive: true, capture: true });
  document.addEventListener("visibilitychange", () => !document.hidden && touch());
  setInterval(() => {
    if (napping || avatar.style !== "robot" || el.app.dataset.act !== "idle" || !state.connected || state.busy || state.talk || state.recording || player.playing) return;
    if (performance.now() - lastTouch < NAP_AFTER) return;
    setActivity("sleeping");
    napping = true;
  }, 5000);
}

/** La app mide lo que mide la pantalla visible. En iOS el teclado no achica la página: sin esto el
    dock queda tapado o, al cerrar el teclado, la página queda corrida y el botón fuera de la vista. */
// App instalada en el iPhone (pantalla de inicio, status bar "black-translucent"): iOS le da una
// ventana que empieza arriba de todo pero termina antes del borde de abajo (alto = pantalla − barra
// de estado; medido en un iPhone: pantalla 874, ventana 812, safe-top 62). Esa franja de abajo NO es
// de la página: lo que se dibuja ahí se corta (probado). Lo que sí se puede: como la ventana ya
// termina lejos del indicador de inicio, el dock no necesita su margen (safe-area-inset-bottom).
const iosStandalone = navigator.standalone === true;
function screenHeight() {
  const landscape = matchMedia("(orientation: landscape)").matches;
  return landscape ? Math.min(screen.width, screen.height) : Math.max(screen.width, screen.height);
}

let safeTopPx = null;
function safeTop() {
  if (safeTopPx === null) {
    const p = document.createElement("div");
    p.style.cssText = "position:fixed;visibility:hidden;pointer-events:none;padding-top:env(safe-area-inset-top)";
    document.documentElement.appendChild(p);
    safeTopPx = parseFloat(getComputedStyle(p).paddingTop) || 0;
    p.remove();
  }
  return safeTopPx;
}
window.addEventListener("orientationchange", () => { safeTopPx = null; });

/** Medidas de la pantalla para el registro del servidor (diagnóstico de la app instalada). */
function viewportInfo() {
  const probe = document.createElement("div");
  probe.style.cssText = "position:fixed;left:0;top:0;width:1px;visibility:hidden;pointer-events:none;" +
    "padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom);height:100lvh";
  document.body.appendChild(probe);
  const cs = getComputedStyle(probe);
  const r = (x) => Math.round(x);
  const info = {
    standalone: iosStandalone || matchMedia("(display-mode: standalone)").matches,
    screen: [screen.width, screen.height], inner: [innerWidth, innerHeight],
    vv: window.visualViewport ? [r(visualViewport.width), r(visualViewport.height), r(visualViewport.offsetTop)] : null,
    client: document.documentElement.clientHeight, lvh: r(probe.getBoundingClientRect().height) - r(parseFloat(cs.paddingTop)) - r(parseFloat(cs.paddingBottom)),
    safe: [r(parseFloat(cs.paddingTop)), r(parseFloat(cs.paddingBottom))],
    app: r(el.app.getBoundingClientRect().bottom), dock: r(el.composer.getBoundingClientRect().bottom), dpr: devicePixelRatio,
  };
  probe.remove();
  return info;
}

function fitViewport() {
  const vv = window.visualViewport;
  const h = Math.round(vv ? vv.height : window.innerHeight);
  const top = Math.max(0, Math.round(vv ? vv.offsetTop : 0));
  const root = document.documentElement.style;
  // Solo con el teclado abierto. Sin teclado la app ocupa toda la pantalla por CSS (top/bottom 0):
  // en la app instalada en el iPhone visualViewport.height viene más chico que la pantalla y
  // dejaba una franja vacía abajo.
  const a = document.activeElement;
  const editing = a && (a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName));
  const keyboard = !!(editing && vv && h < screen.height * 0.75);
  // Con el teclado abierto la barra de navegación se esconde (deja lugar para escribir).
  document.documentElement.toggleAttribute("data-editing", keyboard && innerWidth < 900);
  if (keyboard) {
    root.setProperty("--app-h", `${h}px`);
    root.setProperty("--app-top", `${top}px`);
  } else {
    root.removeProperty("--app-h");
    root.removeProperty("--app-top");
  }
  // Ventana recortada abajo (ver arriba): sin el margen del indicador de inicio. Solo si la página
  // empieza arriba de todo (safe-top > 0, barra translúcida): con la barra "black" la página empieza
  // debajo de la barra de estado, llega al borde y ahí el indicador sí la tapa.
  const short = iosStandalone && !editing && window.innerHeight < screenHeight() - 20 && safeTop() > 20;
  document.documentElement.toggleAttribute("data-vp-short", short);
  if (!document.activeElement || document.activeElement === document.body) {
    if (window.scrollY || document.documentElement.scrollTop) window.scrollTo(0, 0);
  }
}
window.visualViewport?.addEventListener("resize", fitViewport);
window.visualViewport?.addEventListener("scroll", fitViewport);
window.addEventListener("resize", fitViewport);
window.addEventListener("orientationchange", () => setTimeout(fitViewport, 250));
document.addEventListener("focusout", () => setTimeout(() => { window.scrollTo(0, 0); fitViewport(); }, 60));
fitViewport();

/** Dock: "type" (escribir), "record" (micrófono del chat) o "talk" (modo conversación). Nunca se oculta. */
function setDock(mode) {
  el.composer.dataset.mode = mode;
}

/* ---------- pestañas CHAT / TERMINAL (en el teléfono; en escritorio se ven las dos) ---------- */

let termUnseen = 0;
const autoShown = new Set();
function setPanel(name) {
  el.app.dataset.panel = name;
  for (const t of document.querySelectorAll(".tab[data-panel]")) t.setAttribute("aria-selected", String(t.dataset.panel === name));
  if (name === "term") {
    termUnseen = 0;
    $("termBadge").hidden = true;
    requestAnimationFrame(() => ($("monitorBody").scrollTop = $("monitorBody").scrollHeight));
  } else {
    requestAnimationFrame(() => stickToBottom && (el.log.scrollTop = el.log.scrollHeight));
  }
}
for (const t of document.querySelectorAll(".tab[data-panel]")) t.addEventListener("click", () => setPanel(t.dataset.panel));

/** Actividad en la terminal: en modo conversación (o si el agente principal te muestra algo) se abre sola,
    una vez por turno; si no, se marca con un contador en la pestaña. */
function termActivity(turn, kind) {
  if (el.app.dataset.stage === "full") {             // avatar a pantalla completa: aviso sobre el escenario
    if (kind === "tool" || kind === "show") {
      fullUnseen++;
      $("stageTermCount").textContent = fullUnseen > 9 ? "9+" : String(fullUnseen);
      $("stageTerm").hidden = false;
    }
    return;
  }
  if (isDesktop() || el.app.dataset.panel === "term") return;
  const key = `${turn}:${kind}`;
  if ((state.talk || kind === "show") && !autoShown.has(key)) {
    autoShown.add(key);
    setPanel("term");
    return;
  }
  if (kind === "tool") {
    termUnseen++;
    $("termBadge").textContent = termUnseen > 9 ? "9+" : String(termUnseen);
    $("termBadge").hidden = false;
  }
}

/** Terminal vacía: sin salidas de la conversación anterior ni avisos pendientes. */
function resetTerminal() {
  monitor.reset();
  autoShown.clear();
  termUnseen = 0;
  $("termBadge").hidden = true;
  fullUnseen = 0;
  $("stageTerm").hidden = true;
}

function expandTerminal(on) {
  $("monitor").classList.toggle("is-expanded", on);
  const b = $("monitorExpand");
  b.setAttribute("aria-label", on ? T("Salir de pantalla completa") : T("Pantalla completa"));
  b.title = b.getAttribute("aria-label");
  if (on && !isDesktop()) setPanel("term");
}
$("monitorExpand").addEventListener("click", () => expandTerminal(!$("monitor").classList.contains("is-expanded")));
// Limpiar la terminal: queda limpia también al recargar (se recuerda hasta cuándo, por conversación).
const TERM_CLEARED = "hmi.termCleared";
function termClearedAt(sessionId) {
  try { return (JSON.parse(localStorage.getItem(TERM_CLEARED) || "{}"))[sessionId] || 0; } catch { return 0; }
}
$("monitorClear").addEventListener("click", () => {
  monitor.clear();
  termUnseen = 0;
  $("termBadge").hidden = true;
  fullUnseen = 0;
  $("stageTerm").hidden = true;
  const id = state.session?.id;
  if (!id) return;
  try {
    const all = JSON.parse(localStorage.getItem(TERM_CLEARED) || "{}");
    all[id] = Date.now() / 1000;
    const keep = Object.entries(all).sort((a, b) => b[1] - a[1]).slice(0, 30);     // solo las últimas conversaciones
    localStorage.setItem(TERM_CLEARED, JSON.stringify(Object.fromEntries(keep)));
  } catch { /* sin almacenamiento: queda limpia hasta recargar */ }
});
$("monitorAll").addEventListener("click", () => {
  const opened = monitor.toggleAll();
  const b = $("monitorAll");
  b.classList.toggle("is-on", opened);
  b.setAttribute("aria-label", opened ? T("Plegar todo") : T("Desplegar todo"));
  b.title = b.getAttribute("aria-label");
});
$("monitorClose").addEventListener("click", () => {
  const b = $("monitorBody");
  b.scrollTo({ top: b.scrollHeight, behavior: "smooth" });
});
const player = new VoicePlayer();
const recorder = new Recorder();
const loop = new VoiceLoop();
const isDesktop = () => matchMedia("(min-width: 900px)").matches;

/* ============================================================ utilidades */

const notifier = new Notifier();
function toast(msg, ms = 3800) {
  notifier.toast(msg, Math.max(ms, 3000));
}
const notify = (opts) => notifier.notify(opts);

/** Ir a una tarea del equipo desde una notificación. */
function openTask(id) {
  setSection("tasks");
  teamView.push({ kind: "task", id });
}

/** Ver una reunión guardada (una automática que quedó lista), o escucharla de una. */
function openMinute(project, id, opts) {
  setSection("team");
  teamView.openMinute(project, id, opts);
}

// ---------------------------------------------------------------- avisos en el teléfono (Web Push)
const pushState = { supported: "serviceWorker" in navigator && "PushManager" in window, on: false, devices: 0, key: "" };
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").then(async (reg) => {
    pushState.on = !!(await reg.pushManager?.getSubscription());
  }).catch(() => {});
  navigator.serviceWorker.addEventListener("message", (e) => openFromNotice(e.data || {}));
}
function openFromNotice(d) {
  if (d.kind === "system") { openServer("hmi"); return; }
  if (d.kind === "meeting" && d.id) openMinute(d.project || "", d.id);
  else if (d.task) openTask(d.task);
}
function b64urlToBytes(s) {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}
async function pushToggle() {
  if (!pushState.supported) return toast(T("Este navegador no recibe avisos. En iPhone: instalá la app en la pantalla de inicio (Compartir → Agregar)."), 7000);
  const reg = await navigator.serviceWorker.ready;
  const cur = await reg.pushManager.getSubscription();
  if (cur) {
    await cur.unsubscribe().catch(() => {});
    send({ type: "push_unsubscribe", endpoint: cur.endpoint });
    pushState.on = false;
    return teamView.render();
  }
  if ((await Notification.requestPermission()) !== "granted") return toast(T("Sin permiso para avisos: habilitalo en los ajustes del navegador."), 6000);
  if (!pushState.key) { send({ type: "push_key" }); pushState.wantOn = true; return; }
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64urlToBytes(pushState.key) });
  send({ type: "push_subscribe", sub: sub.toJSON() });
  pushState.on = true;
  teamView.render();
}

function setStatus(kind, text) {
  el.status.dataset.state = kind;
  el.statusText.textContent = text;
}

function idleStatus() {
  if (!state.connected) return setStatus("offline", T("Sin conexión"));
  if (state.recording) return setStatus("listening", T("Escuchando…"));
  if (state.busy) return;
  if (player.playing) return setStatus("busy", T("Hablando…"));
  setStatus("online", T("En línea"));
}

const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
const fmtDay = (ts) => {
  const d = new Date(ts * 1000);
  const today = new Date();
  const yesterday = new Date(Date.now() - 86400000);
  if (d.toDateString() === today.toDateString()) return T("Hoy");
  if (d.toDateString() === yesterday.toDateString()) return T("Ayer");
  return d.toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long" });
};

const ICONS = {
  play: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16.5 8.5a5 5 0 0 1 0 7"/></svg>',
  copy: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>',
  mic: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21"/></svg>',
};

/* ============================================================ log / mensajes */

function nearBottom() {
  const l = el.log;
  return l.scrollHeight - l.scrollTop - l.clientHeight < 80;
}

function scrollToBottom(force = false) {
  if (force || nearBottom()) {
    el.log.scrollTop = el.log.scrollHeight;
  }
}

// Si el usuario estaba al final, mantenerlo ahí cuando cambia el alto (teclado, avatar).
let stickToBottom = true;
el.log.addEventListener("scroll", () => {
  stickToBottom = nearBottom();
  el.jump.hidden = stickToBottom;
}, { passive: true });
new ResizeObserver(() => {
  if (stickToBottom) el.log.scrollTop = el.log.scrollHeight;
}).observe(el.log);
el.jump.addEventListener("click", () => {
  el.log.scrollTo({ top: el.log.scrollHeight, behavior: "smooth" });
});

let lastDay = null;
function maybeDay(ts) {
  if (!ts) return;
  const day = new Date(ts * 1000).toDateString();
  if (day === lastDay) return;
  lastDay = day;
  const d = document.createElement("div");
  d.className = "day";
  d.textContent = fmtDay(ts);
  el.log.appendChild(d);
}

function showEmpty() {
  el.log.replaceChildren();
  lastDay = null;
  const e = document.createElement("div");
  e.className = "empty";
  e.id = "empty";
  e.innerHTML = T("<strong>Te escucho</strong>Escribime o tocá el micrófono para hablar.");
  el.log.appendChild(e);
}

function clearEmpty() {
  $("empty")?.remove();
}

function markLast() {
  el.log.querySelectorAll(".msg.is-last").forEach((m) => m.classList.remove("is-last"));
  const all = el.log.querySelectorAll(".msg--agent");
  all[all.length - 1]?.classList.add("is-last");
}

/** Resumen de la foto (lo único que queda de ella en la charla): desplegable bajo el mensaje. */
function addPhotoNote(m, text) {
  if (!m || !text || m.querySelector(".msg__photo")) return;
  const d = document.createElement("details");
  d.className = "msg__photo";
  const s = document.createElement("summary");
  s.textContent = T`Lo que vio ${mainName()}`;
  const p = document.createElement("p");
  p.textContent = text;
  d.append(s, p);
  m.appendChild(d);
}

const NOTICE = "[Aviso del equipo]";
/** Un aviso automático del equipo (no lo escribiste vos): se muestra como aviso, sin la instrucción para el agente principal. */
function addNotice(text, ts) {
  clearEmpty();
  maybeDay(ts);
  const lines = text.slice(NOTICE.length).split(/\n\n\[Para vos:/)[0].trim().split("\n").filter(Boolean);
  const n = document.createElement("div");
  n.className = "notice";
  const h = document.createElement("p");
  h.className = "notice__title";
  h.textContent = T("Aviso del equipo");
  n.append(h, ...lines.map((ln) => Object.assign(document.createElement("p"), { className: "notice__line", textContent: ln })));
  n.addEventListener("click", () => openTeam(true));
  el.log.appendChild(n);
  return n;
}

function addUser(text, { source = "text", ts = Date.now() / 1000, image = null, photo = null } = {}) {
  if (source === "notice" || text.startsWith(NOTICE)) return addNotice(text, ts);
  clearEmpty();
  maybeDay(ts);
  const m = document.createElement("div");
  m.className = "msg msg--user";
  if (source === "voice") {
    const v = document.createElement("span");
    v.className = "msg__voice";
    v.innerHTML = ICONS.mic;
    m.appendChild(v);
  }
  if (typeof image === "string") {          // captura de la cámara (se amplía al tocarla)
    const img = document.createElement("img");
    img.className = "msg__img";
    img.src = image;
    img.alt = T`Lo que vio ${mainName()}`;
    img.addEventListener("click", () => gallery.open({ type: "image", src: image, title: T("Cámara") }));
    img.addEventListener("load", () => scrollToBottom(false));
    m.appendChild(img);
  } else if (image) {                         // del historial: solo la marca
    const tag = document.createElement("span");
    tag.className = "msg__imgtag";
    tag.textContent = T("▣ IMAGEN");
    m.appendChild(tag);
  }
  m.appendChild(document.createTextNode(text));
  addPhotoNote(m, photo);
  el.log.appendChild(m);
  scrollToBottom(true);
  return m;
}

const monBlocks = new Map();     // clave del mensaje → bloques ```monitor
let historyKey = 0;

/** Las líneas "MEDIA:/ruta" (adjuntos de Hermes) no se muestran: el archivo aparece debajo del mensaje. */
const MEDIA_LINE = /^[ \t]*[`*_]*MEDIA:[ \t]*\S*[`*_]*[ \t]*$/gim;
const stripMedia = (text) => text.replace(MEDIA_LINE, "").replace(/\n{3,}/g, "\n\n").trim();

const fmtSize = (n) => n >= 1048576 ? `${num(n / 1048576)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
const MEDIA_ACTION = { pdf: T("Abrir PDF"), text: T("Ver texto"), file: T("Descargar") };

/** Adjuntos de un mensaje del agente principal: imagen, audio, video, PDF, texto o descarga. */
function addAttachments(msgEl, files) {
  if (!files?.length) return;
  msgEl.querySelector(".attachments")?.remove();
  const box = document.createElement("div");
  box.className = "attachments";
  for (const f of files) {
    if (f.error || !f.token) {
      const d = document.createElement("div");
      d.className = "att att--error";
      d.textContent = `📎 ${f.name}: ${f.error || T("no disponible")}`;
      box.appendChild(d);
      continue;
    }
    const url = `/api/media/${encodeURIComponent(f.token)}/${encodeURIComponent(f.name)}`;
    if (f.kind === "image") {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "att att--image";
      b.setAttribute("aria-label", T`Ver ${f.name}`);
      const img = Object.assign(document.createElement("img"), { src: url, alt: f.name, loading: "lazy" });
      img.addEventListener("load", () => { if (nearBottom()) scrollToBottom(true); }, { once: true });
      b.appendChild(img);
      b.addEventListener("click", () => gallery.open({ title: f.name, type: "image", src: url, alt: f.name }));
      box.appendChild(b);
    } else if (f.kind === "audio" || f.kind === "video") {
      const d = document.createElement("div");
      d.className = `att att--${f.kind}`;
      const label = Object.assign(document.createElement("span"), { className: "att__name", textContent: `${f.kind === "audio" ? "🎧" : "🎬"} ${f.name} · ${fmtSize(f.size)}` });
      const player = document.createElement(f.kind);
      Object.assign(player, { src: url, controls: true, preload: "metadata" });
      player.setAttribute("playsinline", "");
      d.append(label, player);
      box.appendChild(d);
    } else {
      const a = document.createElement("a");
      a.className = "att att--file";
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener";
      if (f.kind === "file") a.download = f.name;
      const icon = { pdf: "📄", text: "📝" }[f.kind] || "📦";
      a.append(Object.assign(document.createElement("span"), { className: "att__icon", textContent: icon }),
        Object.assign(document.createElement("span"), { className: "att__name", textContent: f.name }),
        Object.assign(document.createElement("small"), { textContent: `${MEDIA_ACTION[f.kind] || T("Abrir")} · ${fmtSize(f.size)}` }));
      box.appendChild(a);
    }
  }
  const meta = msgEl.querySelector(".msg__meta");
  msgEl.insertBefore(box, meta);
}

function renderAssistant(body, text, key, { live = false, onBlock } = {}) {
  const { chat, blocks } = splitMonitorBlocks(stripMedia(text));
  monBlocks.set(key, blocks);
  body.innerHTML = renderMarkdown(chat).replace(/(?:<p>)?\u0001MON(\d+)\u0001(?:<\/p>)?/g,
    (_, i) => T`<button type="button" class="mon-chip" data-mon="${key}" data-i="${i}">▤ Ver en terminal</button>`);
  blocks.forEach((b, i) => {
    monitor.markdown(key, i, b.content, { reveal: live });
    if (live) onBlock?.(i);
  });
}

el.log.addEventListener("click", (e) => {
  const chip = e.target.closest(".mon-chip");
  if (!chip) return;
  // Chip de galería multimedia
  if (chip.dataset.gallery) {
    gallery.open({
      type: chip.dataset.gallery,
      src: chip.dataset.src,
      title: chip.dataset.title,
    });
    return;
  }
  const key = chip.dataset.mon;
  if (chip.dataset.i !== undefined) {
    const block = (monBlocks.get(key) || [])[+chip.dataset.i];
    if (block) monitor.markdown(key, chip.dataset.i, block.content);
    monitor.show(key);
  } else {
    monitor.show(key);
  }
});

// También capturar clics en chips de galería dentro del monitor
$("monitorBody").addEventListener("click", (e) => {
  const chip = e.target.closest(".mon-chip");
  if (!chip || !chip.dataset.gallery) return;
  gallery.open({
    type: chip.dataset.gallery,
    src: chip.dataset.src,
    title: chip.dataset.title,
  });
});

/** Con quién se está hablando (El agente principal o el subagente elegido). */
// Nombres: la app es "HMI"; el agente principal se llama como diga Hermes (display_name de su perfil).
// Si todavía no tiene, se muestra "Aurora" y él lo acuerda en la conversación (`equipo nombre`).
const who = () => state.agent?.name || mainName();
/** Pone el nombre del agente principal en todo lo que lo muestra fijo (data-main-name). */
function setMainName(name) {
  names.main = String(name || "").trim();
  const n = mainName();
  for (const e of document.querySelectorAll("[data-main-name]")) {
    const tpl = e.dataset.mainName;
    const text = tpl ? tpl.replace("{n}", n) : n;
    if (e.hasAttribute("data-main-name-attr")) e.setAttribute(e.dataset.mainNameAttr, text);
    else e.textContent = text;
  }
  document.title = APP_NAME;
}

function agentMessage({ ts = Date.now() / 1000, text = "", typing = false } = {}) {
  clearEmpty();
  maybeDay(ts);
  const m = document.createElement("div");
  m.className = "msg msg--agent";
  m.dataset.who = who().toUpperCase();
  const tools = document.createElement("div");
  tools.className = "tools";
  tools.hidden = true;
  const body = document.createElement("div");
  body.className = "msg__body";
  if (typing) body.innerHTML = T`<span class="typing" aria-label="${who()} está pensando"><i></i><i></i><i></i></span>`;
  const key = typing ? null : `h${++historyKey}`;
  if (key) renderAssistant(body, text, key);
  m.append(tools, body);
  m.dataset.ts = ts;
  el.log.appendChild(m);
  return { el: m, body, tools, text, key };
}

const num = (v, d = 1) => Number(v).toLocaleString(LOCALE, { maximumFractionDigits: d });

function addMeta(msg, text, ts, stats = null) {
  if (!text.trim()) return;
  const meta = document.createElement("div");
  meta.className = "msg__meta";
  const play = document.createElement("button");
  play.type = "button";
  play.innerHTML = ICONS.play;
  play.setAttribute("aria-label", T("Escuchar"));
  play.title = T("Escuchar");
  play.addEventListener("click", () => speakText(text, play));
  const copy = document.createElement("button");
  copy.type = "button";
  copy.innerHTML = ICONS.copy;
  copy.setAttribute("aria-label", T("Copiar"));
  copy.title = T("Copiar");
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      toast(T("Copiado"));
    } catch {
      toast(T("No se pudo copiar"));
    }
  });
  const time = document.createElement("span");
  time.className = "msg__time";
  time.textContent = fmtTime(ts);
  meta.append(play, copy, time);
  if (stats) {
    const st = document.createElement("span");
    st.className = "msg__stats";
    const parts = [`${num(stats.ttft)} s`];
    if (stats.tps) parts.push(`${num(stats.tps, 0)} tok/s`);
    else if (stats.tools) parts.push(T`${num(stats.total)} s con herramientas`);
    st.textContent = parts.join(" · ");
    st.title = T("Tiempo hasta la primera palabra") + (stats.tps ? T` · velocidad (${stats.tokens} tokens)` : "");
    meta.appendChild(st);
  }
  msg.appendChild(meta);
}

function renderHistory(items) {
  monitor.reset();
  autoShown.clear();
  el.log.replaceChildren();
  lastDay = null;
  if (!items.length) return showEmpty();
  const cleared = termClearedAt(state.session?.id);
  for (const m of items) {
    if (m.role === "user") addUser(m.text, { ts: m.ts, image: m.image, photo: m.photo });
    else {
      const msg = agentMessage({ ts: m.ts, text: m.text });
      addAttachments(msg.el, m.media);
      if (m.tools?.length) {          // lo que hizo en el monitor, para volver a abrirlo
        monitor.load(msg.key, m.tools, !(cleared && m.ts && m.ts <= cleared));
        msg.tools.hidden = false;
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "mon-chip";
        chip.dataset.mon = msg.key;
        chip.textContent = `🖥 ${[...new Set(m.tools.map((x) => toolName(x.tool)))].join(" · ")}`;
        msg.tools.appendChild(chip);
      }
      if (m.text) addMeta(msg.el, m.text, m.ts);
    }
  }
  markLast();
  requestAnimationFrame(() => scrollToBottom(true));
  const lastMood = [...items].reverse().find((m) => m.role === "assistant")?.mood;
  if (lastMood) avatar.setMood(lastMood);
}

/* ---------- turno en curso ---------- */

function renderTurnText() {
  const t = state.turn;
  if (!t) return;
  t.renderQueued = false;
  const stick = nearBottom();
  renderAssistant(t.body, t.text, t.id, { live: true, onBlock: (i) => {
    if (t.presented.has(i)) return;
    t.presented.add(i);
    avatar.play("present");     // "mirá, te lo dejo en el monitor"
  } });
  t.body.classList.add("cursor");
  if (stick) scrollToBottom(true);
}

function toolSummary(t, ev) {
  t.toolNames.add(toolName(ev.tool));
  t.tools.hidden = false;
  if (!t.summary) {
    t.summary = document.createElement("button");
    t.summary.type = "button";
    t.summary.className = "mon-chip";
    t.summary.dataset.mon = t.id;
    t.tools.appendChild(t.summary);
  }
  t.summary.textContent = `🖥 ${[...t.toolNames].join(" · ")}`;
}

const CHOICE_LABELS = { once: T("Permitir"), session: T("Permitir en esta sesión"), always: T("Siempre"), deny: T("Denegar") };

function approvalCard(t, ev) {
  const card = document.createElement("div");
  card.className = "approval";
  card.dataset.run = ev.run_id;
  const title = document.createElement("p");
  title.className = "approval__title";
  title.textContent = T`${who()} pide permiso para ejecutar:`;
  card.appendChild(title);
  if (ev.description) {
    const d = document.createElement("p");
    d.className = "approval__desc";
    d.textContent = ev.description;
    card.appendChild(d);
  }
  if (ev.command) {
    const pre = document.createElement("pre");
    pre.textContent = ev.command;
    card.appendChild(pre);
  }
  const actions = document.createElement("div");
  actions.className = "approval__actions";
  for (const choice of ev.choices || ["once", "deny"]) {
    if (choice === "always") continue; // permisos permanentes: mejor desde Hermes
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.choice = choice;
    b.textContent = CHOICE_LABELS[choice] || choice;
    b.addEventListener("click", () => {
      send({ type: "approve", run_id: ev.run_id, choice });
      actions.querySelectorAll("button").forEach((x) => (x.disabled = true));
    });
    actions.appendChild(b);
  }
  card.appendChild(actions);
  t.el.insertBefore(card, t.body);
  scrollToBottom(true);
  setStatus("busy", T("Esperando tu permiso"));
  avatar.setActivity("idle");
  avatar.setMood("surprised");
  if (state.tts) speakText(T("Necesito tu permiso para continuar."));
}

function startTurn(id) {
  state.busy = true;
  const t = agentMessage({ typing: true });
  state.turn = { id, ...t, text: "", toolNames: new Set(), presented: new Set(), renderQueued: false, started: false };
  state.lastTurn = id;
  scrollToBottom(true);
  setStatus("busy", T("Pensando…"));
  avatar.setActivity("thinking");
  updateAction();
  if (state.talk) updatePill();
}

function endTurn(ev) {
  const t = state.turn;
  state.busy = false;
  state.turn = null;
  if (t) {
    monitor.finish(t.id);
    el.app.classList.remove("is-working");
    t.body.classList.remove("cursor");
    const text = ev.text || t.text;
    if (text) renderAssistant(t.body, text, t.id, { live: true, onBlock: (i) => t.presented.add(i) });
    else if (ev.error) {
      t.el.classList.add("msg--error");
      t.body.textContent = ev.error;
    } else if (ev.stopped) {
      t.body.innerHTML = '<p class="md-h">Respuesta detenida.</p>';
    } else t.body.textContent = "…";
    if (ev.error && text) toast(ev.error);
    addAttachments(t.el, ev.media);
    addMeta(t.el, text, Date.now() / 1000, ev.stats);
    markLast();
    scrollToBottom();
  }
  setContext(ev.context, ev.context_info);
  if (!player.playing) {
    if (t) monitor.settle(t.id);
    avatar.setActivity("idle");
    idleStatus();
  }
  updateAction();
  if (state.talk) updatePill();
}

/* ============================================================ WebSocket */

/* Fotos: viajan en binario (sin el +33% del base64) y el teléfono las muestra desde su copia. */
const shots = new Map();     // id → data URL de la foto, hasta que vuelve el user_message
const userNodes = new Map(); // turno → mensaje, para colgarle el resumen de la foto

function photoFrame(msg) {
  const { image, ...head } = msg;
  head.shot = Math.random().toString(36).slice(2, 12);
  shots.set(head.shot, image);
  if (shots.size > 8) shots.delete(shots.keys().next().value);
  const bin = atob(image.slice(image.indexOf(",") + 1));
  const header = new TextEncoder().encode(JSON.stringify(head));
  const buf = new Uint8Array(4 + header.length + bin.length);
  new DataView(buf.buffer).setUint32(0, header.length);
  buf.set(header, 4);
  for (let i = 0; i < bin.length; i++) buf[4 + header.length + i] = bin.charCodeAt(i);
  return buf.buffer;
}

function send(msg) {
  if (state.ws?.readyState === WebSocket.OPEN) {
    state.ws.send(msg.image ? photoFrame(msg) : JSON.stringify(msg));
    return true;
  }
  toast(T("Sin conexión con el servidor. Reintentando…"));
  return false;
}

let pingTimer = 0;
let offlineTimer = 0;
let reconnectTimer = 0;

function connect() {
  clearTimeout(offlineTimer);
  clearTimeout(reconnectTimer);
  // Nunca dos sockets a la vez (el timer de reconexión y la vuelta a la app pueden coincidir).
  if (state.ws && state.ws.readyState <= WebSocket.OPEN) return;
  const ws = new WebSocket(`wss://${location.host}/ws`);
  state.ws = ws;
  setStatus("connecting", T("Conectando…"));

  ws.onopen = () => {
    state.connected = true;
    state.reconnectDelay = 1000;
    ws.send(JSON.stringify({ type: "hello", tts: state.tts, device: deviceId, viewport: viewportInfo() }));
    state.lastPong = performance.now();
    clearInterval(pingTimer);
    pingTimer = setInterval(() => ws.readyState === 1 && ws.send('{"type":"ping"}'), 25000);
    teamView.online();
  };

  ws.onclose = (e) => {
    clearInterval(pingTimer);
    const was = state.connected;
    state.connected = false;
    if (state.ws !== ws) return;
    if (e.code === 4401 || e.code === 4403) {
      // Se cerró la sesión con la app ya abierta (baja, clave nueva, cerrar sesión en otro lado): recargar entera
      // para que el ingreso aparezca limpio, sin restos de las pantallas de antes.
      if (was || state.me) { location.reload(); return; }
      showLogin();
      return;
    }
    setStatus("offline", T("Sin conexión — reintentando"));
    offlineTimer = setTimeout(() => !state.connected && avatar.setActivity("sleeping"), 6000);
    if (state.busy) endTurn({ error: T("Se cortó la conexión.") });
    clearTimeout(reconnectTimer);
    reconnectTimer = setTimeout(connect, state.reconnectDelay);
    state.reconnectDelay = Math.min(state.reconnectDelay * 1.8, 12000);
  };

  ws.onmessage = (e) => {
    let m;
    try { m = JSON.parse(e.data); } catch { return; }
    handlers[m.type]?.(translateMessage(m));
  };
}

const handlers = {
  push(m) {
    if (m.error) return toast(T`No se pudo: ${m.error}`);
    if (m.key) pushState.key = m.key;
    if (m.devices != null) pushState.devices = m.devices;
    if (m.message) toast(m.message);
    if (pushState.wantOn && m.key) { pushState.wantOn = false; pushToggle(); }
    teamView.render();
  },
  meeting_ready(m) {
    notify({ kind: "team", title: T`La reunión de ${m.project_name || T("el equipo")} está lista`,
      body: `${m.made ? T`${m.made} tareas creadas solas. ` : ""}${m.pending ? T`${m.pending} propuestas para decidir.` : ""}`.trim() || T("Escuchala cuando quieras."),
      action: { label: T("Escuchar"), run: () => openMinute(m.project, m.id, { play: true }) }, ms: 15000 });
  },
  meeting_voice(m) { toast(m.message, 5000); teamView.onMeeting(m); },
  // Un Dueño le cambió el rol: vale ya, sin volver a entrar.
  role(m) {
    state.me = m.user || state.me;
    setPerms(m.user?.role, m.perms);
    teamView.render(true);
    toast(T`Tu rol ahora es ${m.user?.role_label || m.user?.role}.`, 4000);
  },
  ready(m) {
    teamView.langs?.clear();                  // lo que se estaba instalando se vuelve a avisar solo
    // ¿Se actualizó la HMI mientras esta pantalla estaba abierta? Recargar para no seguir con la versión vieja
    // (la app instalada en el teléfono no se recarga sola). Si está grabando o hablando, cuando termine.
    if (m.build) {
      if (state.build && state.build !== m.build) return reloadWhenIdle();
      state.build = m.build;
    }
    exitPreview();
    if ("main_name" in m) setMainName(m.main_name);
    if (pulseView?.open) send({ type: "pulse_watch", on: true });     // reconexión con el mapa abierto
    send({ type: "meeting_get" });                                   // reunión del equipo en curso (si hay)
    if (m.agent) applyAgent(m.agent);
    setSession(m.session);
    renderHistory(m.history || []);
    setContext(m.context, m.context_info);
    if (!m.voice) el.voiceBtn.hidden = true;
    if (m.hermes === false) toast(T`${mainName()} no está disponible: Hermes no responde.`, 6000);
    state.busy = !!m.busy;
    if (m.busy) startTurn(null);
    else {
      avatar.setActivity("idle");
      idleStatus();
    }
    updateAction();
    if (!teamView.data) setTimeout(() => !teamView.data && send({ type: "team" }), 1200);     // así la primera vez que se entra a Equipo o Proyectos ya está
    if (!state.greeted) {
      state.greeted = true;
      avatar.setMood("surprised");
      setTimeout(() => avatar.setMood(m.history?.length ? "neutral" : "joy"), 1600);
    }
  },
  pong() { state.lastPong = performance.now(); },
  health(m) {
    if (m.hermes) {
      toast(T`${mainName()} volvió a estar disponible.`, 2500);
      if (!state.busy) idleStatus();
    } else {
      setStatus("offline", T("Hermes no responde"));
      toast(T`${mainName()} no está disponible: Hermes no responde.`, 6000);
    }
  },
  user_message(m) {
    $("pendingVoice")?.remove();
    const image = (m.shot && shots.get(m.shot)) || m.image;
    if (m.shot) shots.delete(m.shot);
    userNodes.set(m.turn, addUser(m.text, { source: m.source, ts: m.ts, image }));
    if (userNodes.size > 20) userNodes.delete(userNodes.keys().next().value);
    if (m.source !== "notice") avatar.play("nod");   // "te escuché"
  },
  looking() {
    setStatus("busy", T("Mirando la foto…"));
  },
  photo(m) {
    addPhotoNote(userNodes.get(m.turn), m.text);
  },
  turn_start(m) {
    player.stop();
    monitor.beginTurn(m.turn);
    startTurn(m.turn);
  },
  thinking() {
    if (state.turn && !state.turn.text) setStatus("busy", T("Pensando…"));
  },
  tool(m) {
    if (!state.turn) return;
    toolSummary(state.turn, m);
    monitor.step(m.turn, m);
    el.app.classList.toggle("is-working", (monitor.feeds.get(m.turn) || []).some((x) => x.status === "running"));
    if (m.status === "running") {
      setStatus("busy", `${toolName(m.tool)}…`);
      avatar.setActivity("working");          // trabaja en el monitor
    } else if (!(monitor.feeds.get(m.turn) || []).some((x) => x.status === "running")) {
      avatar.setActivity("thinking");
    }
  },
  tool_detail(m) {
    monitor.detail(m.turn, m);
  },
  approval(m) {
    if (state.turn) approvalCard(state.turn, m);
  },
  approval_done(m) {
    const card = el.log.querySelector(`.approval[data-run="${CSS.escape(m.run_id)}"]`);
    if (!card) return;
    let r = card.querySelector(".approval__result");
    if (!r) {
      r = document.createElement("p");
      r.className = "approval__result";
      card.appendChild(r);
    }
    if (!m.ok) {
      // Que se pueda reintentar: la tarjeta no se cierra y se ve por qué falló.
      r.textContent = T`No se pudo enviar la respuesta${m.error ? `: ${m.error}` : ""}. Probá de nuevo.`;
      r.classList.add("is-error");
      card.querySelectorAll(".approval__actions button").forEach((x) => (x.disabled = false));
      return;
    }
    card.classList.add("is-done");
    r.classList.remove("is-error");
    r.textContent = m.choice === "deny" ? T("Denegado.") : T("Permitido.");
    setStatus("busy", T("Pensando…"));
    avatar.setActivity("thinking");
  },
  cue(m) {
    applyCues([m]);
  },
  delta(m) {
    const t = state.turn;
    if (!t) return;
    t.text += m.text;
    if (!t.started) {
      t.started = true;
      setStatus("busy", state.tts ? T("Hablando…") : T("Escribiendo…"));
      if (state.tts && !player.playing) avatar.setActivity("idle");
    }
    if (!state.tts) avatar.setActivity("speaking");
    state.fakeTalkUntil = performance.now() + 450;
    if (!t.renderQueued) {
      t.renderQueued = true;
      requestAnimationFrame(renderTurnText);
    }
  },
  // dijo que lo había hecho y no era cierto: se borra, y contesta de nuevo después de hacerlo
  retract() {
    if (!state.turn) return;
    state.turn.text = "";
    player.stop();
    setStatus("busy", T("Haciéndolo…"));
    requestAnimationFrame(renderTurnText);
  },
  context(m) { setContext(m.pct, m); },
  summarizing(m) {
    el.summarize.disabled = !!m.on;
    el.summarize.querySelector("b").textContent = m.on ? T("Resumiendo…") : T("Resumir y seguir");
    if (m.on) toast(T`${who()} está resumiendo la conversación…`, 4000);
  },
  audio(m) {
    if (!state.tts) return applyCues(m.cues || []);
    player.enqueue(m.data, m.text, m.cues || []);
  },
  speech(m) {
    if (!m.data) return toast(T("No pude generar la voz."));
    player.stop();
    player.enqueue(m.data, "");
  },
  turn_end(m) {
    endTurn(m);
  },
  system(m) { systemView.setStatus(m); },
  system_clean(m) { systemView.setClean(m); },
  disk_full(m) {
    notify({ kind: "warn", title: m.title, body: m.text, action: { label: T("Ver"), run: () => openServer("hmi") }, ms: 20000 });
  },
  system_config(m) { systemView.setConfig(m.text); },
  model_test(m) { teamView.modelTested(m); },
  main_model(m) { teamView.mainModelDone(m); },
  memory_added(m) { teamView.memoryAdded(m); },
  // Lo que se anotó solo sobre vos: se ve en el momento, y se borra de un toque si entendió mal.
  person_note(m) {
    for (const text of m.notes || []) {
      notify({ title: T`${mainName()} anotó esto sobre vos`, body: text, ms: 12000,
        action: { label: T("Olvidar"), run: () => send({ type: "me_note_forget", text }) } });
    }
  },
  job_done(m) {
    toast(m.ok ? { run: T("Tarea lanzada."), pause: T("Tarea pausada."), resume: T("Tarea reanudada.") }[m.action] || T("Listo.")
      : T("Hermes no aceptó la acción."));
  },
  gateway(m) {
    systemView.setGateway(m.state);
    if (m.state === "restarting") {
      toast(T("Reiniciando el gateway de Hermes…"), 4000);
      return;
    }
    if (m.state === "up") toast(T("Hermes volvió a estar en línea."), 3000);
    else toast(m.state === "failed" ? T`No pude reiniciar: ${m.message || ""}` : T("Hermes no volvió todavía."), 6000);
  },
  transcribing() {
    clearEmpty();
    const p = document.createElement("div");
    p.className = "msg msg--user";
    p.id = "pendingVoice";
    p.innerHTML = `<span class="msg__voice">${ICONS.mic}</span><span class="typing"><i></i><i></i><i></i></span>`;
    el.log.appendChild(p);
    scrollToBottom(true);
    setStatus("busy", T("Transcribiendo…"));
    avatar.setActivity("thinking");
  },
  transcript(m) {
    if (m.text) return;
    $("pendingVoice")?.remove();
    if (m.noise) {               // Whisper no entendió nada útil: era ruido
      avatar.setActivity("idle");
      idleStatus();
      toast(T("No te escuché bien. ¿Lo repetís?"));
      return;
    }
    toast(m.error || T("No te escuché bien. ¿Lo repetís?"));
    avatar.setActivity("idle");
    avatar.setMood("sad");
    setTimeout(() => avatar.setMood("neutral"), 2500);
    idleStatus();
  },
  error(m) {
    toast(m.message || "Error");
  },
  switched(m) {
    exitPreview();
    if (m.agent) applyAgent(m.agent, true);
    resetTerminal();            // otra conversación (o la borrada): la terminal arranca vacía
    if (m.notice) toast(m.notice, 5000);
    setSession(m.session);
    setContext(m.context);
    if (m.memory) {
      // Conversación nueva a partir de un recuerdo del panel Memoria: el agente principal ya lo tiene como contexto.
      el.log.replaceChildren();
      lastDay = null;
      const d = document.createElement("div");
      d.className = "divider";
      d.textContent = T("A partir de un recuerdo");
      const q = document.createElement("blockquote");
      q.className = "memory-seed";
      q.textContent = m.memory.text;
      el.log.append(d, q);
      requestAnimationFrame(() => scrollToBottom(true));
      toast(T`${who()} ya sabe de qué van a hablar. Escribile o hablale cuando quieras.`, 4500);
      if (isDesktop()) el.input.focus({ preventScroll: true });
    } else if (m.resumed) {
      el.log.replaceChildren();
      lastDay = null;
      for (const x of m.previous || []) {
        const node = x.role === "user" ? addUser(x.text, { ts: x.ts, image: x.image, photo: x.photo }) : agentMessage({ ts: x.ts, text: x.text }).el;
        if (x.role !== "user") addAttachments(node, x.media);
        node.classList.add("msg--old");
      }
      const d = document.createElement("div");
      d.className = "divider";
      d.textContent = T`Retomado de ${m.resumed.label}: ${m.resumed.title}`;
      el.log.appendChild(d);
      if (m.summary) {
        const det = document.createElement("details");
        det.className = "summary-seed";
        det.innerHTML = T("<summary>Ver el resumen</summary><div></div>");
        det.querySelector("div").textContent = m.summary;
        el.log.appendChild(det);
      }
      requestAnimationFrame(() => scrollToBottom(true));
      toast(T`${who()} ya tiene el contexto. Seguí cuando quieras.`);
    } else if (m.history?.length) {
      renderHistory(m.history);
    } else {
      showEmpty();
    }
    if (state.drawerOpen) send({ type: "sessions" });
  },
  session_info(m) {
    setSession(m.session);
  },
  sessions(m) {
    state.sessions = m.items || [];
    state.sessionsLoaded = true;
    renderSessions();
  },
  preview(m) {
    enterPreview(m.session, m.history || []);
  },
  deleted_many(m) {
    toast(m.failed ? T`Borré ${m.count}; ${m.failed} no se pudieron borrar` : T`Borré ${m.count} conversaciones`);
  },
  deleted(m) {
    state.sessions = state.sessions.filter((x) => x.id !== m.id);
    if (state.preview?.id === m.id) send({ type: "hello", tts: state.tts, device: deviceId });
    toast(T("Conversación borrada"));
  },
};

/* ============================================================ gestos y ánimo */

function applyCues(cues) {
  for (const c of cues) {
    if (c.kind === "mood") {
      avatar.setMood(c.value);
      syncMoodButtons(c.value);
    } else if (c.kind === "action") {
      avatar.play(c.value);
    }
  }
}

/* ============================================================ voz del agente principal */

player.oncues = applyCues;

player.onstart = () => {
  loop.setPlayback(true);
  avatar.setActivity("speaking");
  if (!state.busy) setStatus("busy", T("Hablando…"));
  if (state.talk) updatePill();
};
player.onend = () => {
  loop.setPlayback(false);
  loop.touch();
  if (!state.busy && state.lastTurn) monitor.settle(state.lastTurn);
  hideCaption();
  if (state.speakTarget) {
    state.speakTarget.classList.remove("is-playing");
    state.speakTarget = null;
  }
  // Pausa entre frases: si la respuesta sigue llegando, mantener la pose de hablar.
  avatar.setActivity(state.busy && state.turn?.started ? "speaking" : state.busy ? "thinking" : "idle");
  idleStatus();
  if (state.talk) updatePill();
};
player.onsentence = (text) => {
  if (!text) return;
  state.spoken = [...(state.spoken || []).slice(-2), text];
  if (state.talk || isDesktop()) showCaption(text);
};

let captionTimer = 0;
function showCaption(text) {
  el.caption.textContent = text;
  el.caption.classList.add("is-on");
  clearTimeout(captionTimer);
}
function hideCaption() {
  clearTimeout(captionTimer);
  captionTimer = setTimeout(() => el.caption.classList.remove("is-on"), 800);
}

function speakText(text, button) {
  unlockAudio();
  if (button && button.classList.contains("is-playing")) {
    player.stop();
    return;
  }
  if (!send({ type: "speak", text })) return;
  if (button) {
    state.speakTarget?.classList.remove("is-playing");
    button.classList.add("is-playing");
    state.speakTarget = button;
  }
}

function setVoice(on, { gesture = true } = {}) {
  state.tts = on;
  store.set("tts", on);
  el.voiceBtn.setAttribute("aria-pressed", String(on));
  el.voiceBtn.title = on ? T`Silenciar a ${who()}` : T`Activar la voz de ${who()}`;
  if (on && gesture) unlockAudio();     // el audio solo se puede abrir en un toque del usuario
  else player.stop();
  if (state.connected) send({ type: "settings", tts: on });
}

el.voiceBtn.addEventListener("click", () => {
  setVoice(!state.tts);
  toast(state.tts ? T("Voz activada") : T("Voz silenciada"), 1600);
});

/* ============================================================ micrófono */

async function listen() {
  if (state.recording || state.busy || state.talk) return;
  if (!micSupported()) {
    toast(window.isSecureContext ? T("Este navegador no permite grabar audio.") : T("El micrófono necesita HTTPS con certificado confiable."));
    return;
  }
  player.stop();
  try {
    await recorder.start();
  } catch (e) {
    console.warn(e);
    toast(e?.name === "NotAllowedError" ? T("Permiso de micrófono denegado. Habilitalo en el navegador.") : T("No pude abrir el micrófono."));
    return;
  }
  state.recording = true;
  setDock("record");
  levels.length = 0;
  avatar.setActivity("listening");
  setStatus("listening", T("Escuchando…"));
}

async function finishRecording(cancel = false) {
  if (!state.recording) return;
  state.recording = false;
  setDock(state.talk ? "talk" : "type");
  avatar.setInputLevel(0);
  const result = await recorder.stop(cancel);
  avatar.setActivity("idle");
  idleStatus();
  if (!result) return;
  if (result.duration < 0.5) {
    toast(T("Muy corto. Mantené el mensaje un poco más."));
    return;
  }
  const data = await blobToBase64(result.blob);
  send({ type: "audio", mime: result.mime, data, image: snapshot() });
}

el.recCancel.addEventListener("click", () => finishRecording(true));
el.recSend.addEventListener("click", () => finishRecording(false));

const levels = [];
function drawWave() {
  const c = el.recWave;
  const dpr = Math.min(devicePixelRatio || 1, 2);
  const w = c.clientWidth, h = c.clientHeight;
  if (c.width !== Math.round(w * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const bar = 3, gap = 2.5;
  const n = Math.floor(w / (bar + gap));
  const data = levels.slice(-n);
  g.fillStyle = "#e3be6a";
  data.forEach((v, i) => {
    const bh = Math.max(3, v * h * 0.95);
    const x = w - (data.length - i) * (bar + gap);
    g.globalAlpha = 0.35 + 0.65 * (i / data.length);
    g.beginPath();
    g.roundRect ? g.roundRect(x, (h - bh) / 2, bar, bh, 1.5) : g.rect(x, (h - bh) / 2, bar, bh);
    g.fill();
  });
}

/* ============================================================ modo conversación */

/*
  Manos libres: el micrófono queda abierto toda la charla (VoiceLoop) y cada frase se manda sola.
  Si el agente principal está hablando o pensando, la frase es una posible interrupción: su voz baja al
  instante y el servidor decide (eco o ruido → sigue; "espera" → se calla; algo con contenido →
  se calla y te responde eso). El botón de micrófono la deja hablar sin escucharte.
*/

let wakeLock = null;
let voiceTimer = 0;
const TALK_IDLE_EXIT = 180;     // segundos sin que nadie hable → se pausa el modo

function updatePill() {
  if (!state.talk) return;
  let kind, text;
  if (loop.muted) {
    kind = "muted";
    text = player.playing ? T`${who()} habla — micrófono silenciado` : T("Micrófono silenciado");
  } else if (state.hearing) {
    kind = "hearing"; text = T("Te escucho…");
  } else if (state.voicePending) {
    kind = "thinking"; text = T("Un momento…");
  } else if (player.playing) {
    kind = "speaking"; text = T`${who()} habla — hablale para interrumpir`;
  } else if (state.busy) {
    kind = "thinking"; text = T("Pensando… (podés interrumpirla)");
  } else {
    kind = "listening"; text = T("Te escucho, hablá cuando quieras");
  }
  el.talkPill.dataset.state = kind;
  el.talkPillText.textContent = text;
  if (!player.playing && !state.busy) avatar.setActivity(state.hearing ? "listening" : "idle");
}

loop.onspeechstart = () => {
  state.hearing = true;
  if (player.playing) player.duck(0.2);      // bajar su voz al instante mientras vemos qué dijiste
  updatePill();
};

loop.onspeechcancel = () => {
  state.hearing = false;
  if (!state.voicePending) player.duck(1);
  updatePill();
};

loop.onutterance = async (blob, mime, meta) => {
  state.hearing = false;
  const during = meta.playback || player.playing || state.busy;
  const data = await blobToBase64(blob);
  // Solo hace falta lo que el agente principal estaba diciendo si estaba hablando (para descartar su eco).
  const spoken = meta.playback || player.playing ? (state.spoken || []).join(" ") : "";
  if (!send({ type: "voice", mime, data, spoken, during, image: snapshot() })) {
    player.duck(1);
    updatePill();
    return;
  }
  state.voicePending = true;
  clearTimeout(voiceTimer);
  voiceTimer = setTimeout(() => {           // el servidor no contestó: no dejarla muda
    state.voicePending = false;
    player.duck(1);
    updatePill();
  }, 15000);
  if (!during) avatar.setActivity("thinking");
  updatePill();
};

handlers.voice_result = (m) => {
  clearTimeout(voiceTimer);
  state.voicePending = false;
  if (m.action === "ignore") {
    player.duck(1);
    if (m.error) toast(m.error);
  } else {                                  // "stop" o "reply": el agente principal se calla
    player.stop();
    hideCaption();
    avatar.play("nod");
  }
  updatePill();
};

function setMuted(muted) {
  loop.setMuted(muted);
  state.hearing = false;
  if (!state.voicePending) player.duck(1);
  el.talkMute.setAttribute("aria-pressed", String(muted));
  el.talkMute.setAttribute("aria-label", muted ? T("Activar micrófono") : T("Silenciar micrófono"));
  el.talkMute.title = muted ? T("Activar micrófono") : T("Silenciar micrófono");
  loop.touch();
  updatePill();
}

async function enterTalk() {
  if (state.noModel) { needModel(); return; }
  if (state.talk) return;
  if (!micSupported()) {
    toast(window.isSecureContext ? T("Este navegador no permite grabar audio.") : T("El micrófono necesita HTTPS con certificado confiable."));
    return;
  }
  unlockAudio();
  if (!state.tts) setVoice(true);
  if (state.recording) await finishRecording(true);
  try {
    await loop.start();
  } catch (e) {
    console.warn(e);
    toast(e?.name === "NotAllowedError" ? T("Permiso de micrófono denegado. Habilitalo en el navegador.") : T("No pude abrir el micrófono."));
    return;
  }
  state.talk = true;
  el.app.dataset.talk = "on";
  document.documentElement.toggleAttribute("data-talk", true);
  state.hearing = state.voicePending = false;
  setMuted(false);
  if (el.app.dataset.stage === "compact") setStage("normal");
  setDock("talk");
  updatePill();
  try { wakeLock = await navigator.wakeLock?.request("screen"); } catch { /* opcional */ }
}

function exitTalk() {
  if (!state.talk) return;
  state.talk = false;
  delete el.app.dataset.talk;
  document.documentElement.toggleAttribute("data-talk", false);
  loop.stop();
  clearTimeout(voiceTimer);
  state.hearing = state.voicePending = false;
  player.duck(1);
  setDock(state.recording ? "record" : "type");
  avatar.setInputLevel(0);
  if (!player.playing && !state.busy) avatar.setActivity("idle");
  hideCaption();
  wakeLock?.release?.().catch(() => {});
  wakeLock = null;
}

el.talkBtn.addEventListener("click", enterTalk);
el.talkEnd.addEventListener("click", exitTalk);
el.talkMute.addEventListener("click", () => setMuted(!loop.muted));
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    if (state.talk) exitTalk();
    camera.stop();                            // iOS la corta igual; se retoma al volver
    return;
  }
  if (state.cam) camera.start().catch(() => closeCam());
  wakeUp();
});
window.addEventListener("pageshow", (e) => e.persisted && wakeUp());
window.addEventListener("online", wakeUp);

/** De vuelta en la app: reanudar el audio y verificar que el socket siga vivo. */
function wakeUp() {
  resumeAudio();
  if (document.body.classList.contains("is-locked")) return;
  const ws = state.ws;
  if (!ws || ws.readyState > WebSocket.OPEN) {
    state.reconnectDelay = 1000;
    connect();
    return;
  }
  if (ws.readyState !== WebSocket.OPEN) return;
  // Un socket "abierto" después de suspender puede estar muerto: si no contesta, se reemplaza.
  const asked = performance.now();
  ws.send('{"type":"ping"}');
  setTimeout(() => {
    if (state.ws !== ws || state.lastPong >= asked) return;
    ws.onclose = null;
    try { ws.close(); } catch { /* ya cerrado */ }
    state.ws = null;
    state.connected = false;
    clearInterval(pingTimer);
    if (state.busy) endTurn({ error: T("Se cortó la conexión.") });
    state.reconnectDelay = 1000;
    connect();
  }, 3000);
}

avatar.onpoke = () => {
  unlockAudio();
  if (state.talk && (player.playing || state.busy)) {   // tocarla también la corta
    player.stop();
    if (state.busy) send({ type: "stop" });
    hideCaption();
    loop.touch();
    updatePill();
  }
};

/* ============================================================ composer */

function updateAction() {
  const hasText = el.input.value.trim().length > 0 || !!state.attach;
  const mode = state.busy ? "stop" : hasText ? "send" : "mic";
  el.action.dataset.mode = mode;
  el.action.setAttribute("aria-label", { stop: T("Detener respuesta"), send: T("Enviar"), mic: T("Grabar mensaje de voz") }[mode]);
}

/** El campo crece con el texto hasta ~40% de la pantalla (lo fija el CSS) y después hace scroll.
    Con más de tres renglones aparece el botón para agrandarlo y editar cómodo. */
function autosize() {
  const ta = el.input;
  const expanded = "expanded" in el.composer.dataset;
  if (!expanded) {
    ta.style.height = "auto";
    const max = parseFloat(getComputedStyle(ta).maxHeight) || 300;
    ta.style.height = Math.min(ta.scrollHeight, max) + "px";
    ta.style.overflowY = ta.scrollHeight > max + 1 ? "auto" : "hidden";
  }
  $("inputExpand").hidden = !expanded && ta.scrollHeight < 96;
  ta.parentElement.classList.toggle("has-expand", !$("inputExpand").hidden);
  const len = ta.value.length, max = ta.maxLength > 0 ? ta.maxLength : 12000;
  const count = $("inputCount");
  count.hidden = len < max * 0.8;
  if (!count.hidden) {
    count.textContent = `${len.toLocaleString(LOCALE)} / ${max.toLocaleString(LOCALE)}`;
    count.classList.toggle("is-full", len >= max);
  }
}

function setExpanded(on) {
  if (on) el.composer.dataset.expanded = "";
  else delete el.composer.dataset.expanded;
  $("inputExpand").setAttribute("aria-pressed", String(on));
  $("inputExpand").setAttribute("aria-label", on ? T("Achicar el texto") : T("Agrandar el texto"));
  $("inputExpand").title = $("inputExpand").getAttribute("aria-label");
  el.input.style.height = "";
  autosize();
}
$("inputExpand").addEventListener("pointerdown", (e) => e.preventDefault());   // que no se cierre el teclado
$("inputExpand").addEventListener("click", () => {
  setExpanded(!("expanded" in el.composer.dataset));
  el.input.focus({ preventScroll: true });
});

// Borrador: lo escrito (o pegado) no se pierde si se recarga la página o se cierra la app.
let draftTimer = 0;
function saveDraft() {
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => store.set("draft", el.input.value), 400);
}

function sendText() {
  const text = el.input.value.trim();
  if ((!text && !state.attach) || state.busy) return;   // foto sola: "¿Qué ves en esta imagen?"
  if (state.noModel) { needModel(); return; }
  unlockAudio();
  if (send({ type: "chat", text, image: snapshot() })) {
    el.input.value = "";
    clearTimeout(draftTimer);
    store.set("draft", "");
    setExpanded(false);
    updateAction();
  }
}

el.input.addEventListener("input", () => {
  autosize();
  updateAction();
  saveDraft();
});
// Enter hace un salto de línea (se envía con el botón). En teclado físico: Ctrl/⌘ + Enter envía.
el.input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !e.isComposing) {
    e.preventDefault();
    sendText();
  }
});
// Pegar un texto más largo que el máximo: el navegador lo corta solo; avisar en vez de callar.
el.input.addEventListener("paste", (e) => {
  const pasted = e.clipboardData?.getData("text") || "";
  const room = el.input.maxLength - (el.input.value.length - (el.input.selectionEnd - el.input.selectionStart));
  if (pasted.length > room) toast(T`El texto pegado se cortó: el máximo son ${el.input.maxLength.toLocaleString(LOCALE)} caracteres.`, 5000);
  requestAnimationFrame(() => { el.input.scrollTop = el.input.scrollHeight; });
});
{
  const draft = store.get("draft", "");
  if (typeof draft === "string" && draft) {
    el.input.value = draft.slice(0, el.input.maxLength);
    requestAnimationFrame(() => { autosize(); updateAction(); });
  }
}

el.action.addEventListener("click", () => {
  unlockAudio();
  const mode = el.action.dataset.mode;
  if (mode === "stop") {
    send({ type: "stop" });
    player.stop();
  } else if (mode === "send") sendText();
  else if (state.noModel) needModel();
  else listen();
});

/* ---------- tamaño del agente principal: mini (oculta, quedan sus controles) · chica · normal · completa ---------- */

let fullUnseen = 0;
const SIZES = ["mini", "compact", "normal", "full"];
// Preferencia por dispositivo. "zen" era el modo sin avatar de antes: ahora es "mini".
state.stageManual = store.get("stageSize", store.get("zen", false) === true ? "mini" : "normal");
if (!SIZES.includes(state.stageManual) || state.stageManual === "full") state.stageManual = "normal";

/** Cambia el tamaño del escenario. `manual`: lo eligió el usuario (se recuerda, salvo pantalla completa). */
function setStage(mode, manual = false) {
  if (state.talk && mode === "compact" && !manual) return;     // en conversación el avatar queda grande
  if (mode === "compact" && isDesktop()) mode = "normal";       // en la compu no hay "chica"
  if (manual && mode !== "full") { state.stageManual = mode; store.set("stageSize", mode); }
  const was = el.app.dataset.stage;
  if (mode === "mini" && state.cam) closeCam();                 // la cámara vive en el escenario
  el.app.dataset.stage = mode;
  avatar.setCompact(mode === "compact");
  syncAvatarPause();
  const i = SIZES.indexOf(mode);
  const down = $("sizeDown"), up = $("sizeUp");
  down.disabled = i === 0;
  up.disabled = i === SIZES.length - 1;
  down.setAttribute("aria-label", mode === "full" ? T("Salir de pantalla completa") : mode === "normal" || mode === "compact" ? T`Achicar a ${who()}` : T("Achicar"));
  up.setAttribute("aria-label", mode === "mini" ? T`Mostrar a ${who()}` : mode === "normal" ? T("Pantalla completa") : T`Agrandar a ${who()}`);
  down.title = down.getAttribute("aria-label");
  up.title = up.getAttribute("aria-label");
  const full = mode === "full";
  document.documentElement.toggleAttribute("data-immersive", full);
  if (full !== (was === "full")) {
    if (!full) {
      fullUnseen = 0;
      $("stageTerm").hidden = true;
    }
    setFullscreen(full);
  }
  if (mode !== was) requestAnimationFrame(() => { if (stickToBottom) el.log.scrollTop = el.log.scrollHeight; autosize(); });
}

function stepStage(dir) {
  let i = SIZES.indexOf(el.app.dataset.stage) + dir;
  if (isDesktop() && SIZES[i] === "compact") i += dir;          // la compu salta la "chica"
  i = Math.max(0, Math.min(SIZES.length - 1, i));
  setStage(SIZES[i], true);
}
$("sizeDown").addEventListener("click", () => stepStage(-1));
$("sizeUp").addEventListener("click", () => stepStage(1));

/** Sin animar lo que no se ve (mini, otra sección o pestaña oculta): ahorra batería. */
function syncAvatarPause() {
  avatar.setPaused(!faceOut && (el.app.dataset.stage === "mini" || (document.documentElement.dataset.section || "chat") !== "chat"));
}

/** Pantalla completa real donde el navegador la permite (Android, escritorio). En iPhone no existe
    para la página: ahí el modo "full" ocupa todo el espacio de la app (sin barras si está instalada). */
function setFullscreen(on) {
  const d = document;
  try {
    if (on && !d.fullscreenElement && d.fullscreenEnabled) d.documentElement.requestFullscreen({ navigationUI: "hide" }).catch(() => {});
    else if (!on && d.fullscreenElement) d.exitFullscreen().catch(() => {});
  } catch { /* opcional */ }
}
document.addEventListener("fullscreenchange", () => {
  // salir con Esc / gesto del sistema también sale del modo avatar
  if (!document.fullscreenElement && el.app.dataset.stage === "full") setStage(state.stageManual, true);
});

$("stageTerm").addEventListener("click", () => {
  setStage(state.stageManual === "mini" ? "normal" : state.stageManual, true);
  setPanel("term");
});
// tocar la barra mini la abre
el.stage.addEventListener("click", (e) => {
  if (el.app.dataset.stage === "mini" && !e.target.closest(".ctl")) setStage("normal", true);
});

// Teclado abierto en el teléfono: el agente principal se achica sola y vuelve al cerrarlo.
el.input.addEventListener("focus", () => {
  if (isDesktop() || state.cam || el.app.dataset.stage !== "normal") return;
  setStage("compact");
});
el.input.addEventListener("blur", () => {
  if (isDesktop() || el.app.dataset.stage !== "compact" || state.stageManual === "compact") return;
  setTimeout(() => el.app.dataset.stage === "compact" && setStage(state.stageManual), 120);
});

/* ---------- controles del widget ---------- */

$("ctlStop").addEventListener("click", () => {
  player.stop();
  hideCaption();
  if (state.talk) updatePill();
});
$("ctlEnd").addEventListener("click", () => exitTalk());
let ctlSpeaking = false;
/** El botón "callar" solo existe mientras habla (lo llama el bucle de cuadros). */
function syncStopButton() {
  const on = player.playing;
  if (on === ctlSpeaking) return;
  ctlSpeaking = on;
  $("ctlStop").hidden = !on;
}

/* ============================================================ cámara: que el agente principal vea lo que ves */

const camera = new Camera($("camVideo"), $("camView"));
state.cam = false;
if (!cameraSupported()) $("stageCam").hidden = true;

async function openCam() {
  unlockAudio();
  try {
    await camera.start("environment");
  } catch (e) {
    console.warn(e);
    toast(e?.name === "NotAllowedError" ? T("Permiso de cámara denegado. Habilitalo en el navegador.") : T("No pude abrir la cámara."));
    return;
  }
  state.cam = true;
  el.app.dataset.cam = "on";
  $("cam").hidden = $("camBar").hidden = false;
  if (el.app.dataset.stage === "compact" || el.app.dataset.stage === "mini") setStage("normal");
  $("stageCam").setAttribute("aria-pressed", "true");
  toast(T`${who()} ve lo que ves: lo que le digas o escribas va con la imagen.`, 3500);
}

function closeCam() {
  camera.stop();
  state.cam = false;
  delete el.app.dataset.cam;
  $("cam").hidden = $("camBar").hidden = true;
  $("cam").classList.remove("is-big");
  $("stageCam").setAttribute("aria-pressed", "false");
}

/* ---------- foto de la galería (o captura de pantalla, o archivo) ---------- */

/** Achica la imagen como las capturas de la cámara: lado mayor ≤ 1280 px, JPEG. */
async function shrinkImage(file, max = 1280, quality = 0.85) {
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();                       // respeta la orientación de la foto (EXIF)
    const k = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(img.naturalWidth * k));
    c.height = Math.max(1, Math.round(img.naturalHeight * k));
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    return c.toDataURL("image/jpeg", quality);
  } finally {
    URL.revokeObjectURL(url);
  }
}

function setAttach(dataUrl) {
  state.attach = dataUrl || null;
  $("attachImg").src = dataUrl || "";
  $("attachPreview").hidden = !dataUrl;
  updateAction();
}
$("attachBtn").addEventListener("click", () => $("attachInput").click());
$("attachClear").addEventListener("click", () => setAttach(null));
$("attachInput").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (!file) return;
  try {
    setAttach(await shrinkImage(file));
    toast(T("Foto lista: escribí o decí tu pregunta, o mandala así."), 3000);
  } catch {
    toast(T("No pude abrir esa imagen."));
  }
});

/** Imagen para el mensaje: la foto adjunta, o una captura si la cámara está abierta. */
function snapshot() {
  if (state.attach) {
    const img = state.attach;
    setAttach(null);
    return img;
  }
  if (!state.cam) return undefined;
  const img = camera.capture();
  if (img) {
    const c = $("cam");
    c.classList.remove("is-flash");
    void c.offsetWidth;
    c.classList.add("is-flash");
  }
  return img || undefined;
}

$("stageCam").addEventListener("click", () => (state.cam ? closeCam() : openCam()));

/* Ventanita: tocar agranda/achica; arrastrar la lleva a la esquina más cercana. El agente principal queda de fondo. */
const camBox = $("cam");
camBox.dataset.corner = store.get("camCorner", "bl");
$("camVideo").addEventListener("loadedmetadata", (e) => {
  const v = e.target;
  if (v.videoWidth && v.videoHeight) camBox.style.setProperty("--cam-ar", `${v.videoWidth} / ${v.videoHeight}`);
});
let camDrag = null;
camBox.addEventListener("pointerdown", (e) => {
  camDrag = { x: e.clientX, y: e.clientY, moved: false };
  camBox.setPointerCapture(e.pointerId);
});
camBox.addEventListener("pointermove", (e) => {
  if (!camDrag) return;
  const dx = e.clientX - camDrag.x, dy = e.clientY - camDrag.y;
  if (!camDrag.moved && Math.hypot(dx, dy) < 8) return;
  camDrag.moved = true;
  camBox.classList.add("is-drag");
  camBox.style.transform = `translate(${dx}px, ${dy}px)`;
});
function camDrop(e, cancel = false) {
  if (!camDrag) return;
  const moved = camDrag.moved;
  camDrag = null;
  if (!moved) {
    camBox.style.transform = "";
    if (!cancel) camBox.classList.toggle("is-big");
    return;
  }
  // FLIP: fijar la esquina nueva y animar desde donde quedó el dedo
  const st = el.stage.getBoundingClientRect(), r = camBox.getBoundingClientRect();
  const cx = r.left + r.width / 2 - st.left, cy = r.top + r.height / 2 - st.top;
  const corner = (cy < st.height / 2 ? "t" : "b") + (cx < st.width / 2 ? "l" : "r");
  camBox.dataset.corner = corner;
  store.set("camCorner", corner);
  camBox.style.transform = "";
  const after = camBox.getBoundingClientRect();
  camBox.style.transform = `translate(${r.left - after.left}px, ${r.top - after.top}px)`;
  requestAnimationFrame(() => {
    camBox.classList.remove("is-drag");
    camBox.style.transform = "";
  });
}
camBox.addEventListener("pointerup", (e) => camDrop(e));
camBox.addEventListener("pointercancel", (e) => camDrop(e, true));
camBox.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    camBox.classList.toggle("is-big");
  }
});
$("camClose").addEventListener("click", closeCam);
$("camFlip").addEventListener("click", () => camera.flip().catch(() => toast(T("No pude cambiar de cámara."))));
$("camShot").addEventListener("click", () => {
  if (state.busy) {
    toast(T`${who()} todavía está respondiendo.`);
    return;
  }
  unlockAudio();
  const text = el.input.value.trim();
  if (send({ type: "chat", text, image: snapshot() })) {   // sin texto: "¿Qué ves en esta imagen?"
    el.input.value = "";
    autosize();
    updateAction();
  }
});

// ---------------------------------------------------------------- Memoria (constelación 3D)
// js/memory.js y Three.js (public/vendor/three/) se cargan recién la primera vez que se abre.
let memView = null;
let memLoading = null;
let memRecall = null;       // lo último que recordó el agente principal, por si se abre el panel justo después

function loadMemView() {
  memLoading ??= import("./memory.js").then(({ MemoryView }) => {
    memView = new MemoryView($("memview"), {
      send,
      onStart: (node) => {
        if (state.busy) { toast(T`Esperá a que ${who()} termine de responder.`); return; }
        if (send({ type: "memory_start", id: node.id })) setSection("chat");
      },
    });
    return memView;
  }).catch((err) => {
    memLoading = null;
    console.error(err);
    toast(T("No pude abrir la memoria: falló la carga."), 5000);
    throw err;
  });
  return memLoading;
}

/* La memoria y la cara del agente principal se muestran en su pantalla (Más → el agente, settings.js). Cada una vive en
   una caja que esa pantalla pone donde va; `sync(a la vista)` la llena, la prende y la devuelve. */
const memBox = Object.assign(document.createElement("div"), { className: "cfg-mem" });
const memRoot = $("memview");
let memShown = false;
memBox.append(memRoot);
memRoot.hidden = false;
async function syncMemory(on) {
  if (on === memShown) return;
  memShown = on;
  if (!on) { memView?.show(false); return; }
  setMainName(names.main);                 // mientras no estaba en la página no se enteró de un cambio de nombre
  applyNeeds(memRoot);
  try {
    const view = await loadMemView();
    if (!memShown) return;
    if (memRecall && performance.now() - memRecall.t < 90_000) view.recall(memRecall.ids, memRecall.query);
    memRecall = null;
    view.show(true);
  } catch { memShown = false; }
}

const faceBox = Object.assign(document.createElement("div"), { className: "cfg-face" });
const faceEl = $("avatar"), faceHome = faceEl.parentElement, faceNext = faceEl.nextElementSibling;
let faceOut = false;
function syncFace(on) {
  if (on === faceOut) return;
  faceOut = on;
  if (on) faceBox.append(faceEl);
  else faceHome.insertBefore(faceEl, faceNext);
  avatar.setCompact(!on && el.app.dataset.stage === "compact");
  syncAvatarPause();
}
const options = (id, key) => [...$(id).querySelectorAll("button")].map((b) => [b.dataset[key], b.textContent.trim()]);

handlers.memory_graph = (m) => memView?.setGraph(m);
handlers.memory_search = (m) => memView?.setHits(m.q, m.hits || [], m.error);
handlers.memory_recall = (m) => {
  if (memView?.open) memView.recall(m.ids || [], m.query || "");
  else memRecall = { ids: m.ids || [], query: m.query || "", t: performance.now() };
};
handlers.memory_traces = (m) => memView?.setTraces(m.id, m.items || []);
handlers.memory_forgotten = (m) => memView?.forgotten(m);
handlers.memory_restored = (m) => memView?.restored(m);
handlers.memory_trash = (m) => memView?.setTrash(m.items || []);
handlers.memory_changed = () => { if (memView?.open) send({ type: "memory_graph" }); };

// ---------------------------------------------------------------- Equipo (pantalla propia: team.js)
function ago(ts) {
  if (!ts) return "";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return T("recién");
  if (s < 3600) return T`hace ${Math.round(s / 60)} min`;
  if (s < 86400) return T`hace ${Math.round(s / 3600)} h`;
  return new Date(ts * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "short" });
}
const mk = (tag, cls, text) => Object.assign(document.createElement(tag), cls ? { className: cls } : {}, text != null ? { textContent: text } : {});

const teamView = new TeamView($("teamApp"), {
  send,
  toast,
  store,
  shrink: (file, max) => shrinkImage(file, max),
  // dictar una tarea: el mismo grabador del chat; el audio va al servidor para armar el borrador
  dictation: {
    start: () => { player.stop(); return recorder.start(); },
    stop: async () => {
      const r = await recorder.stop(false);
      return r ? { duration: r.duration, mime: r.mime, data: await blobToBase64(r.blob) } : null;
    },
    level: () => recorder.level(),          // para animar mientras se dicta
  },
  embedded: true,
  voiceOn: () => state.tts,
  enableVoice: (on = true) => setVoice(on),
  memory: { box: memBox, sync: syncMemory },
  face: { box: faceBox, sync: syncFace, styles: options("avatarStyles", "style"), moods: options("moods", "mood"), gestures: options("gestures", "gesture"),
    style: () => avatar.style, setStyle: (id) => setAvatarStyle(id), mood: (id) => { avatar.setMood(id); syncMoodButtons(id); }, play: (id) => avatar.play(id) },
  push: pushState,
  pushToggle: () => pushToggle(),
  // cajas que se prestan a las pantallas de Más (config.js)
  get system() { return { box: systemView.box, sync: (on) => systemView.sync(on), health: () => systemView.health(), meters: () => systemView.meters(), versions: () => systemView.ver }; },
  look: { box: $("lookBox") },
  openPage: (page) => openPage(page),
  overview: () => drawMore(),
  openStats: () => openPage("stats"),
  onClose: () => {},
  // Atrás desde la portada de una sección del equipo: Ajustes vuelve a Más; el resto, al agente principal.
  onRootBack: () => (teamView.tab === "settings" ? leavePage() : setSection("chat")),
  onTab: (tab) => markNav(TEAM_SECTION[tab] || "more"),
  onCounts: ({ attention, active, waiting }) => {
    const n = $("navTasksN");
    n.hidden = !active;
    n.textContent = active > 9 ? "9+" : String(active);
    n.classList.toggle("is-alert", !!waiting);         // hay tareas esperando tu decisión
    for (const b of document.querySelectorAll(".team-badge")) {
      b.hidden = !attention;
      b.textContent = attention > 9 ? "9+" : String(attention);
    }
  },
});
// Más: una pantalla por tema
for (const b of document.querySelectorAll("#more [data-page]")) b.addEventListener("click", () => openPage(b.dataset.page));
function openPage(page) { setSection("more", `team-settings:${page}`); }
/** Un servidor, con «Servidores» detrás. Sin id, la lista. */
function openServer(id = "") { openPage("servers"); if (id) teamView.push({ kind: "server", id }); }
/** Atrás desde una pantalla de Más: a la entrada de la que cuelga; si es una entrada, a Más. */
function leavePage() { const up = PARENT[teamView.page]; if (up) openPage(up); else setSection("more"); }

/** La portada de Más dice de una cómo está todo; tocar lo que anda mal lleva hasta ahí. */
function drawMore() {
  if ($("more").hidden) return;
  const o = teamView.overview(), box = $("moreState"), [title, text] = box.querySelectorAll("b, small");
  box.hidden = !o.ready;
  box.className = `more__state is-${o.bad.length ? "bad" : "ok"}`;
  title.textContent = !o.bad.length ? T("Todo funciona") : o.bad.length === 1 ? T("Hay 1 cosa para revisar") : T`Hay ${o.bad.length} cosas para revisar`;
  text.textContent = o.bad.length ? o.bad.map((b) => b.text).join(" · ") : "";
  box.onclick = () => openServer(o.bad.length === 1 ? o.bad[0].id : "");
  if (o.servers && !o.bad.length) $("moreServers").textContent = o.servers;
  if (o.backups) { $("moreBackups").textContent = o.backups.text; $("moreBackups").classList.toggle("is-new", o.backups.bad); }
  if (o.updates) { $("moreUpdates").textContent = o.updates; $("moreUpdates").classList.toggle("is-new", !!o.pending); }
}

/* ============================================================ secciones (barra de navegación) */

const TEAM_SECTION = { projects: "projects", tasks: "tasks", home: "team" };
const SECTION_TEAM = { projects: "projects", tasks: "tasks", team: "home" };

let moreSub = null;          // la pantalla de Más que quedó abierta al irse a otra sección
let backToFull = false;      // se fue de la pantalla completa por la barra de secciones

function markNav(name) {
  for (const b of document.querySelectorAll(".nav__btn")) {
    if (b.dataset.section === name) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
}

/** Ir a una sección: chat (El agente principal), projects, tasks, team (agentes) o more (Más). `sub` abre una
    pantalla de Más: team-settings:<página> (config.js y settings.js). `keep`: como había quedado (la barra). */
function setSection(name, sub = null, keep = false) {
  const prev = document.documentElement.dataset.section || "chat";
  if (prev === "more" && name !== "more") moreSub = document.documentElement.dataset.sub || null;
  if (name !== "chat" && el.app.dataset.stage === "full") { setStage(state.stageManual, true); backToFull = true; }   // al volver con la barra, sigue como estaba
  openDrawer(false);
  openMenu(false);
  const teamSettings = (sub || "").startsWith("team-settings");
  if (teamSettings) teamView.page = sub.split(":")[1] || "models";
  const team = SECTION_TEAM[name] || (teamSettings ? "settings" : null);
  if (team) {
    if (teamView.isOpen && teamView.tab === team && prev === name && !sub) teamView.go(team);   // segundo toque: a la portada
    else teamView.open(team, keep);
  } else if (teamView.isOpen) teamView.close();
  openPulse(name === "pulse");
  $("more").hidden = !(name === "more" && !sub);
  document.documentElement.dataset.section = name;
  document.documentElement.dataset.sub = sub || "";
  markNav(name);
  syncAvatarPause();
  if (name === "chat") queueMicrotask(() => { backToFull = false; });
  if (name === "chat" && prev !== "chat") requestAnimationFrame(() => { if (stickToBottom) el.log.scrollTop = el.log.scrollHeight; });
  if (name === "more" && !sub) { $("more").scrollTop = 0; teamView.cfgAsk(); drawMore(); }
}
for (const b of document.querySelectorAll(".nav__btn")) b.addEventListener("click", () => {
  const name = b.dataset.section;
  const cur = document.documentElement.dataset.section || "chat";
  if (name === "chat" && cur === "chat") { scrollToBottom(true); return; }
  if (name === "more" && cur === "more" && document.documentElement.dataset.sub) return setSection("more");
  setSection(name, name === "more" && cur !== "more" ? moreSub : null, true);
  if (name === "chat" && backToFull) setStage("full", true);
});
function openTeam(open, tab = "home") { setSection(open ? TEAM_SECTION[tab] || "team" : "chat"); }

handlers.team_summary = (m) => {
  $("navAlert").hidden = !m.alerts;
  document.querySelector('.nav__btn[data-section="pulse"]').setAttribute("aria-label",
    m.alerts ? T`Estado del sistema: ${m.alerts} tarea${m.alerts > 1 ? "s" : ""} trabada${m.alerts > 1 ? "s" : ""}` : T("Estado del sistema"));
  el.app.classList.toggle("team-working", !!m.working);
  document.documentElement.classList.toggle("team-working", !!m.working);
  for (const b of document.querySelectorAll(".team-badge")) {
    b.hidden = !m.attention;
    b.textContent = m.attention > 9 ? "9+" : String(m.attention);
  }
  const label = T`Equipo${m.working ? T`: ${m.working} trabajando` : ""}${m.attention ? T`, ${m.attention} para revisar` : ""}`;
  document.querySelector('.nav__btn[data-section="team"]').setAttribute("aria-label", label);
};
handlers.team = (m) => teamView.update(m);
handlers.task_draft = handlers.project_draft = (m) => teamView.onDraft(m);

// ---------------------------------------------------------------- Estado del sistema
function openPulse(open) {
  const root = $("pulse");
  if (!open) {
    if (!root.hidden) { root.hidden = true; pulseView?.show(false); }
    return;
  }
  root.hidden = false;
  pulseLoad ??= import("./pulse-dash.js").then((m) => new m.DashView(root, {
    send,
    openTask: (id, live) => { setSection("tasks"); teamView.push({ kind: live ? "live" : "task", id }); },
    stopTask: (id, text) => send({ type: "team_task", id, action: "stop", text }),
    talkTo: () => setSection("chat"),
    openTasks: () => setSection("tasks"),
    openSystem: (id) => openServer(id || "hmi"),
  })).catch((e) => { pulseLoad = null; toast(T`No se pudo abrir Estado: ${e.message}`); });
  pulseLoad.then((v) => {
    if (!v || root.hidden) return;
    pulseView = v;
    v.setMainActivity(document.documentElement.dataset.act || "idle");
    v.show(true);
  });
}
initLook(store);
handlers.pulse = (m) => pulseView?.setData(m);
handlers.team_task_detail = (m) => teamView.setTask(m.id, m.task);
handlers.team_live = (m) => teamView.onLive(m);
for (const t of ["meeting", "meeting_line", "meeting_phase", "meeting_proposals", "meeting_listen", "meeting_error", "meeting_minutes", "meeting_saved"]) {
  handlers[t] = (m) => teamView.onMeeting(m);
}
for (const t of ["meeting_view", "meeting_clip", "meeting_changed"]) handlers[t] = (m) => teamView.onMinutes(m);
for (const t of ["casa", "casa_open", "casa_share", "casa_do", "casa_connect"]) handlers[t] = (m) => teamView.onInUse(m);
handlers.backups = (m) => teamView.onBackups(m);
for (const t of ["local_model", "local_found"]) handlers[t] = (m) => teamView.onLocalModel(m);
handlers.project_ai = (m) => teamView.onProjectAI(m);
for (const t of ["bases", "base_look"]) handlers[t] = (m) => teamView.onBases(m);
for (const t of ["machine", "machine_do"]) handlers[t] = (m) => teamView.onMachine(m);
handlers.guideline = (m) => teamView.onGuideline(m);
handlers.meeting_schedule = (m) => teamView.onProjectAuto(m);
handlers.meeting_schedule_draft = (m) => teamView.onProjectAuto(m);
handlers.project_rumbo = (m) => teamView.onProjectAuto(m);
handlers.team_project_detail = (m) => teamView.setProject(m.slug, m.project);
for (const t of ["preview_open", "preview_start", "preview_stop", "preview_logs", "project_tree", "project_file", "project_diff", "project_photo"]) {
  handlers[t] = (m) => teamView.onProjectMsg(m);
}

// Solicitudes del agente principal (alta / baja de subagentes): tarjeta fija sobre el chat hasta que se responda.
function requestCard(r, compact = false) {
  const card = mk("div", `team-req team-req--${r.kind}`);
  card.dataset.id = r.id;
  card.append(mk("p", "team-req__title", T`${mainName()} pide: ${r.label}`));
  const det = [];
  if (r.kind === "rumbo") {
    card.append(mk("p", "team-req__desc", T`Porque: ${r.motivo}`));
    for (const [key, label] of [["objetivo", T("Objetivo")], ["prioridades", T("Prioridades ahora")], ["fuera", T("Fuera de alcance")], ["terminado", T("Terminado cuando")]]) {
      const a = (r.before || {})[key] || "", b = (r.after || {})[key] || "";
      if (a === b) continue;
      const box = mk("div", "team-req__diff");
      box.append(mk("b", null, label));
      if (a) box.append(mk("p", "is-old", a));
      box.append(mk("p", "is-new", b || T("(vacío)")));
      card.append(box);
    }
  } else if (r.kind === "alta") {
    if (r.description) det.push(r.description);
    det.push(r.model ? T`Modelo: ${r.model.split("/").pop().replace(/(-0000\d-of-0000\d)?\.gguf$/i, "")}` : T("Modelo: el predeterminado"));
    if (r.task_title) det.push(T`Primera tarea: «${r.task_title}»`);
  } else det.push(T("Antes de borrar se guarda una copia 30 días en la papelera del equipo."));
  for (const d of det) card.append(mk("p", "team-req__desc", d));
  if (r.task_body && !compact) {
    const pre = mk("details", "team-req__more");
    pre.append(mk("summary", null, T("Ver el pedido")), mk("p", null, r.task_body));
    card.append(pre);
  }
  const actions = mk("div", "team-req__actions");
  for (const [approve, label] of [[true, r.kind === "alta" ? T("Aprobar alta") : r.kind === "rumbo" ? T("Cambiar el rumbo") : T("Aprobar baja")], [false, T("Rechazar")]]) {
    const b = mk("button", approve ? "is-yes" : "is-no", label);
    b.type = "button";
    b.addEventListener("click", () => {
      actions.querySelectorAll("button").forEach((x) => (x.disabled = true));
      b.textContent = approve ? T("Aprobando…") : T("Rechazando…");
      send({ type: "team_request", id: r.id, approve });
    });
    actions.append(b);
  }
  card.append(actions);
  return card;
}

function renderRequests(items) {
  const pending = (items || []).filter((r) => r.status === "pending");
  const box = $("teamReqs");
  box.hidden = !pending.length;
  box.replaceChildren(...pending.map((r) => requestCard(r)));
  teamView.setRequests(items);
  if (pending.length) scrollToBottom(true);
}
/* Recién instalada: falta un modelo, la contraseña es la que mostró el instalador, o falta decir dónde van las aplicaciones. */
const GB = (n) => (n / 1e9).toFixed(n < 1e10 ? 1 : 0);
function setupCard(title, text, buttons = [], extra = null) {
  const card = document.createElement("article"), head = document.createElement("p"), desc = document.createElement("p"), row = document.createElement("div");
  card.className = "team-req"; head.className = "team-req__title"; desc.className = "team-req__desc"; row.className = "team-req__actions";
  head.textContent = title; desc.textContent = text;
  buttons.forEach(([label, run], i) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = label; if (!i) b.className = "is-yes";
    b.addEventListener("click", () => { if (run(b) !== false) return; b.disabled = true; });
    row.append(b);
  });
  card.append(head, desc, ...(extra ? [extra] : []), ...(buttons.length ? [row] : []));
  return card;
}
const welcome = new Welcome($("welcome"), { send, name: () => mainName(), can, toast, me: () => state.me,
  onMe: (u) => { state.me = u; }, more: () => { openPage("servers"); teamView.push({ kind: "localmodel" }); } });
handlers.started = (m) => welcome.onStarted(m);
handlers.team_started = (m) => welcome.onTeam(m);
handlers.local_model = (m) => { teamView.onLocalModel(m); welcome.onLocal(m); };
/** Sin modelo no hay quién conteste: en vez de mandarlo, se muestra qué falta. Lo escrito queda donde estaba. */
function needModel(text = "") {
  if (text && !el.input.value.trim()) { el.input.value = text; autosize(); updateAction(); }
  if (can("node_add")) welcome.open("model");
  else toast(T("Todavía falta un modelo de IA. Lo conecta quien administra esta HMI."), 6000);
}
handlers.need_model = (m) => needModel(m.text);
handlers.setup = (m) => {
  const out = [], l = m.local || {}, box = $("setupCards");
  state.noModel = !!m.missing;
  welcome.onSetup(m);
  const add = [T("Conectar un servidor"), () => { openPage("servers"); teamView.nodeForm = {}; teamView.push({ kind: "serveradd", what: "models" }); }];
  const get = [T("Elegir el modelo"), () => { openPage("servers"); teamView.push({ kind: "localmodel" }); }];
  teamView._lmState = l; teamView.lmTouch(m.local);
  const going = ["preparando", "bajando", "comprobando", "esperando", "cargando"].includes(l.status);
  if (going || (m.missing && l.status === "listo" && !m.why)) {
    const bar = document.createElement("progress");
    bar.className = "setup-bar"; bar.max = l.total || 1;
    if (l.status === "bajando" || l.status === "esperando") bar.value = l.done;
    const text = { preparando: T("Preparo lo que hace falta para usar la placa de video."), bajando: T`Bajando ${l.model}: ${GB(l.done)} de ${GB(l.total)} GB. Podés cerrar la app: sigue solo.`,
      comprobando: T("Compruebo que haya llegado bien."), esperando: l.message, cargando: T("Ya está en el disco. Lo cargo en la placa de video."), listo: T("Lo pruebo antes de usarlo.") }[l.status];
    out.push(setupCard(T("Preparando el modelo de IA de esta máquina"), text, m.missing ? [add] : [], bar));
  } else if (m.missing && !can("node_add")) {
    out.push(setupCard(T("Falta un modelo de IA"), T("Sin uno no puedo contestar. Lo conecta quien administra esta HMI.")));
  } else if (m.missing && l.status === "disponible") {
    out.push(setupCard(T("Falta un modelo de IA"), T("Sin uno no puedo contestar. Esta máquina tiene una placa de video: te recomiendo uno que le entra, y lo preparo solo. También podés usar el de otra máquina o uno de internet."), [get, add]));
  } else if (m.missing && l.status === "fallo") {
    out.push(setupCard(T("No se pudo poner el modelo"), l.message, [get, add]));
  } else if (m.missing) {
    out.push(setupCard(T("Falta un modelo de IA"), [T("Sin uno no puedo contestar. Conectá el de una máquina con placa de video, o un servicio de internet: el primero que sirva queda puesto solo."),
      l.message, m.why && T`Lo que encontré no alcanza: ${m.why}.`].filter(Boolean).join(" "), [add]));
  }
  if (m.temporary) out.push(setupCard(T("Cambiá tu contraseña"), T("La que usaste se vio en la pantalla de la máquina al instalar."), [[T("Cambiarla"), () => { openPage("users"); teamView.openAccount("password"); }]]));
  if (m.crew && !m.temporary) out.push(setupCard(T("¿Qué te gustaría hacer?"), T("Todavía no hay nadie en el equipo para hacer el trabajo. Contame qué te interesa y lo armo."),
    [[T("Armar el equipo"), () => welcome.open("like")], [T("Ahora no"), () => { send({ type: "team_start", later: true }); return false; }]]));
  if (m.infra) out.push(setupCard(T("¿Dónde van a vivir tus aplicaciones?"), T("Las que te gusten pueden quedar siempre prendidas en Infra: en esta misma máquina o en otra."),
    [[T("Conectar Infra"), () => { openPage("servers"); teamView.push({ kind: "inuseset" }); }], [T("Ahora no"), () => { send({ type: "casa_connect", later: true }); return false; }]]));
  box.hidden = !out.length;
  box.replaceChildren(...out);
  if (out.length && store.get("stageSize", null) === null && el.app.dataset.stage !== "mini") setStage("mini");        // primero, leer lo que falta
};
handlers.toast = (m) => toast(m.message, 7000);
handlers.team_requests = (m) => {
  const before = new Set(state.teamReqs || []);
  state.teamReqs = (m.items || []).filter((r) => r.status === "pending").map((r) => r.id);
  const fresh = (m.items || []).find((r) => r.status === "pending" && !before.has(r.id));
  if (state.reqsSeen && fresh) notify({ kind: "team", title: T`${mainName()} te pide una aprobación`, body: fresh.label || "",
    action: can("team_request") ? { label: T("Ver"), run: () => setSection("team") } : null, ms: 9000 });
  state.reqsSeen = true;
  renderRequests(m.items);
};
handlers.team_event = (m) => {
  if (m.notify !== "off") notify(teamNotice(m));
  teamView.onTeamEvent(m);
};

/** Novedad del equipo → notificación: título según qué pasó, el texto limpio y "Ver tarea". */
function teamNotice(m) {
  const text = String(m.text || "");
  const stuck = /trabad|no pude detenerlo|se detuvo|sin veredicto/i.test(text);
  const [kind, title] = stuck ? ["warn", T("Una tarea necesita atención")]
    : m.status === "done" ? ["ok", T("Terminó una tarea")]
    : m.status === "review" ? ["team", T("Una tarea espera tu revisión")]
    : m.status === "blocked" || m.status === "triage" ? ["warn", T("Una tarea se trabó")]
    : ["team", T("Novedad del equipo")];
  const commit = text.match(/\[commit ([0-9a-f]{5,12})[^\]]*\]/);
  const body = text.replace(/\s*\[commit [^\]]*\]/, "").replace(/\s*\(t_[0-9a-f]+\)/, "").trim();
  const meta = [m.project ? teamView.projectName?.(m.project) || m.project : "", commit ? T`cambio ${commit[1]}` : ""].filter(Boolean).join(" · ");
  return { kind, title, body: body.length > 220 ? `${body.slice(0, 218)}…` : body, meta,
    action: m.task ? { label: T("Ver tarea"), run: () => openTask(m.task) } : null, ms: stuck ? 12000 : 8000 };
}
handlers.team_progress = (m) => teamView.onProgress(m);
handlers.team_done = (m) => {
  if (!teamView.done(m)) toast(m.ok ? m.message : T`No se pudo: ${m.message}`, m.ok ? 3500 : 6000);
};
handlers.opencode = (m) => teamView.setOpenCode(m);
handlers.team_stats = (m) => teamView.setTeamStats(m);
handlers.usage = (m) => teamView.setUsage(m);
handlers.model_log = (m) => teamView.setModelLog(m);
handlers.agent_effort = (m) => teamView.setEffort(m);
handlers.services = (m) => teamView.setServices(m);
handlers.team_context = (m) => teamView.setContext(m);
handlers.nodes = (m) => { if (!(m.error && welcome.busy)) teamView.setNodes(m); welcome.onNodes(m); };     // el error se lee ahí mismo, no dos veces
handlers.users = (m) => teamView.setUsers(m);
handlers.opencode_saved = (m) => { toast(T`OpenCode ahora usa ${m.model}.`); send({ type: "opencode" }); };
handlers.opencode_test = (m) => teamView.ocTested(m);

handlers.help = (m) => teamView.setHelp(m);
for (const k of ["term_open", "term_out", "term_state", "term_error", "term_busy", "term_list"]) handlers[k] = (m) => teamView.onTerm(m);
handlers.lang_state = (m) => teamView.onLang(m);
for (const k of ["import_options", "import_browse", "import_inspect", "import_key", "import_check", "import_step", "import_done"]) handlers[k] = (m) => teamView.onImport(m);
handlers.skills = (m) => teamView.setSkills(m);
handlers.skill_view = (m) => teamView.setSkill(m);
handlers.skill_found = (m) => teamView.skillsFound(m);
handlers.skill_done = (m) => teamView.skillDone(m);
handlers.voices = (m) => teamView.setVoices(m);
handlers.voice_current = () => { el.voiceBtn.hidden = false; if (teamView.vox) send({ type: "voices" }); };
handlers.stt = (m) => teamView.sttDone(m);
handlers.vision = (m) => teamView.visionDone(m);
handlers.voice_service = (m) => teamView.voiceServiceDone(m);
handlers.voice_demo = (m) => {
  teamView.voiceDemoDone();
  if (m.error) return toast(T`No pude reproducir la voz: ${m.error}`);
  player.stop();
  hideCaption();
  player.enqueue(m.data, "", []);
};
handlers.voice_progress = (m) => {
  teamView.voiceProgress(m);
  if (m.error) toast(T`No pude bajar la voz: ${m.error}`, 5000);
  else if (m.done) toast(T("Voz descargada. Elegila en la voz de cada agente."), 4000);
};

/* ============================================================ panel Sistema */

const systemView = new SystemView({ changed: () => { teamView.onSystem(); drawMore(); }, send, toast, name: mainName, busy: () => state.busy });
handlers.ui_lang = () => location.reload();
handlers.versions = (m) => systemView.setVersions(m);
handlers.app_update = (m) => {                       // al conectarse (solo el Dueño): cómo salió o si hay una nueva
  if (systemView.ver?.update?.status === "actualizando" || m.status === "actualizando" || m.hermes?.status === "actualizando") send({ type: "versions" });
  const he = m.hermes || {};
  if ((he.status === "listo" || he.status === "fallo") && Date.now() / 1000 - he.when < 3600 && store.get("upd.hermes", 0) < he.when) {
    store.set("upd.hermes", he.when);
    toast(he.message, 9000);
  }
  if ((m.status === "listo" || m.status === "fallo") && Date.now() / 1000 - m.when < 3600 && store.get("upd.done", 0) < m.when) {
    store.set("upd.done", m.when);
    toast(m.message, 9000);
  }
  if (m.status === "hay" && m.changes[0] && store.get("upd.seen", "") !== m.changes[0]) {
    store.set("upd.seen", m.changes[0]);
    toast(T("Hay una versión nueva de la HMI: Más → Actualizaciones."), 7000);
  }
};
handlers.versions_done = (m) => toast(m.ok ? m.message : T`No se pudo: ${m.message}`, m.ok ? 6000 : 12000);

/* ============================================================ menú */

/* Teléfono: hoja a media altura, justo debajo del agente principal, para ver lo que hacen los botones.
   La manija la agranda/achica (tocar o arrastrar); arrastrar hacia abajo la cierra. */
let menuStage = null;      // escenario que había antes de abrir (si hubo que agrandarlo)
let menuDragEnd = 0;       // al soltar un arrastre, el "click" que lo sigue no cuenta

function menuHalf() {
  const vh = window.visualViewport?.height || innerHeight;
  const below = vh - el.stage.getBoundingClientRect().bottom;
  const h = Math.min(vh * 0.7, Math.max(vh * 0.42, below));
  el.menu.style.setProperty("--sheet-half", `${Math.round(h)}px`);
}

function setMenuSize(size) {
  el.menu.dataset.size = size;
  $("menuGrip").setAttribute("aria-label", size === "full" ? T("Achicar menú") : T("Agrandar menú"));
}

function openMenu(open) {
  if (open === !el.menu.hidden) return;
  if (open) {
    if (!isDesktop() && (el.app.dataset.stage === "compact" || el.app.dataset.stage === "mini")) {   // que el agente principal se vea grande arriba
      menuStage = el.app.dataset.stage;
      setStage("normal");
    }
    setMenuSize("half");
    menuHalf();
    setTimeout(menuHalf, 450);     // el escenario se agranda con una transición
  } else if (menuStage) {
    if (el.app.dataset.stage === "normal" && !state.talk) setStage(menuStage);
    menuStage = null;
  }
  const hadFocus = el.menu.contains(document.activeElement);
  el.menu.hidden = el.menuBackdrop.hidden = !open;
  if (open) $("menuClose").focus({ preventScroll: true });
  else if (hadFocus) el.menuBtn.focus({ preventScroll: true });
}
el.menuBtn.addEventListener("click", () => openMenu(true));
el.menuBackdrop.addEventListener("click", () => openMenu(false));
$("menuClose").addEventListener("click", () => openMenu(false));
$("menuGrip").addEventListener("click", () => {
  if (performance.now() - menuDragEnd < 400) return;
  setMenuSize(el.menu.dataset.size === "full" ? "half" : "full");
});
// Probar un ánimo, gesto o estilo: la hoja baja a media altura para que se vea el resultado.
el.menu.addEventListener("click", (e) => {
  if (e.target.closest("[data-mood], [data-gesture], [data-style]") && el.menu.dataset.size === "full") setMenuSize("half");
});
{
  const head = $("menuHead");
  let drag = null;
  const move = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const dy = e.clientY - drag.y;
    if (!drag.moved && Math.abs(dy) < 6) return;
    if (!drag.moved) {
      drag.moved = true;
      el.menu.classList.add("is-dragging");
    }
    e.preventDefault();
    el.menu.style.height = `${Math.max(60, drag.h - dy)}px`;
  };
  const end = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const d = drag;
    drag = null;
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", end);
    window.removeEventListener("pointercancel", end);
    if (!d.moved) return;                           // fue un toque: lo atiende el click
    menuDragEnd = performance.now();
    const h = el.menu.getBoundingClientRect().height;
    const speed = (e.clientY - d.y) / Math.max(1, performance.now() - d.t);   // px/ms, + hacia abajo
    const vh = window.visualViewport?.height || innerHeight;
    const half = parseFloat(el.menu.style.getPropertyValue("--sheet-half")) || vh * 0.52;
    el.menu.classList.remove("is-dragging");
    el.menu.style.height = "";
    if (speed > 0.5 || h < half * 0.75) openMenu(false);
    else if (speed < -0.5) setMenuSize("full");
    else setMenuSize(h > (half + vh * 0.92) / 2 ? "full" : "half");
  };
  head.addEventListener("pointerdown", (e) => {
    if (isDesktop() || e.target.closest("#menuClose")) return;
    drag = { id: e.pointerId, y: e.clientY, h: el.menu.getBoundingClientRect().height, t: performance.now(), moved: false };
    window.addEventListener("pointermove", move, { passive: false });
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
  });
}
/** Atrás (Esc, deslizar desde el borde): lo más de arriba primero; las pantallas de Más vuelven a Más. */
function goBack() {
  const sec = document.documentElement.dataset.section || "chat";
  const sub = document.documentElement.dataset.sub;
  if (state.drawerOpen) return openDrawer(false);
  if (!el.menu.hidden) return openMenu(false);
  if ($("monitor").classList.contains("is-expanded")) return expandTerminal(false);
  if (teamView.isOpen) return teamView.back();
  if (sec === "more") return setSection("chat");
  if (state.cam) return closeCam();
  if (el.app.dataset.stage === "full") return setStage(state.stageManual, true);
  if (state.talk) return exitTalk();
}
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || e.defaultPrevented) return;
  if (teamView.isOpen && teamView.root.contains(e.target)) return;   // el equipo maneja su propio Esc
  goBack();
});

// Deslizar desde el borde izquierdo = Atrás (solo pantallas que se apilan; el cajón y la hoja, no).
swipeBack(() => {
  if (state.drawerOpen || !el.menu.hidden) return null;
  const sub = document.documentElement.dataset.sub;
  if ($("monitor").classList.contains("is-expanded")) return { els: [$("monitor")], back: () => expandTerminal(false) };
  if (teamView.isOpen && teamView.stack.length) {
    const tv = teamView;
    return { els: [tv.head, tv.body, tv.bar], back: () => tv.back() };
  }
  if (teamView.isOpen && teamView.tab === "settings") return { els: [teamView.root], back: leavePage };
  return null;
});

function syncMoodButtons(mood) {
  el.moods.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mood === mood)));
}
el.moods.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-mood]");
  if (!b) return;
  avatar.setMood(b.dataset.mood);
  syncMoodButtons(b.dataset.mood);
});
syncMoodButtons("neutral");

function syncStyleButtons() {
  $("avatarStyles").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.style === avatar.style)));
}
function setAvatarStyle(id) {
  if (id === avatar.style) return;
  store.set("avatarStyle", id);
  avatar.setStyle(id);
  document.documentElement.dataset.avatar = avatar.style;
  syncStyleButtons();
}
$("avatarStyles").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-style]");
  if (b) setAvatarStyle(b.dataset.style);
});
syncStyleButtons();
$("gestures").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-gesture]");
  if (b) avatar.play(b.dataset.gesture);
});

el.logout.addEventListener("click", async () => {
  openMenu(false);
  try { await fetch("/api/logout", { method: "POST", credentials: "same-origin" }); } catch { /* igual cerramos */ }
  const ws = state.ws;
  state.ws = null;
  ws?.close();
  store.set("taskDrafts", {});          // las tareas a medio armar son de esta cuenta
  teamView.forgetTasks();
  showLogin();
});

state.ctx = { pct: 0, tokens: 0, window: 0 };

function fmtTokens(n) {
  return n >= 1000 ? (n / 1000).toFixed(n >= 10000 ? 0 : 1).replace(".0", "") + "k" : String(n);
}

/** Contexto usado: el medidor del cajón y la línea fina sobre el campo de texto. */
function setContext(pct, info) {
  if (typeof pct !== "number") return;
  const p = Math.max(0, Math.min(100, pct));
  state.ctx = { pct: p, tokens: info ? info.tokens || 0 : (p ? state.ctx.tokens : 0),
                window: (info && info.window) || state.ctx.window };
  el.ctxVal.textContent = Math.round(p) + "%";
  el.ctxFill.style.width = p + "%";
  el.ctxLineFill.style.width = p + "%";
  el.ctxLine.dataset.level = p >= 85 ? "high" : p >= 60 ? "warn" : "ok";
  el.ctxLine.hidden = p <= 0;
  el.ctxLine.setAttribute("aria-label", T`Contexto usado: ${Math.round(p)}%`);
  showContextLabel(false);
}

let ctxTimer = 0;
function showContextLabel(open) {
  clearTimeout(ctxTimer);
  const { pct, tokens, window: w } = state.ctx;
  if (open && tokens && w) {
    el.ctxLineVal.textContent = T`${Math.round(pct)}% · ${fmtTokens(tokens)} de ${fmtTokens(w)} tokens · tocá para resumir`;
    el.ctxLine.dataset.open = "";
    ctxTimer = setTimeout(() => showContextLabel(false), 4000);
  } else {
    el.ctxLineVal.textContent = `${Math.round(pct)}%`;
    delete el.ctxLine.dataset.open;
  }
}
el.ctxLine.addEventListener("click", () => {
  if ("open" in el.ctxLine.dataset) { showContextLabel(false); openDrawer(true); }
  else showContextLabel(true);
});

/* ============================================================ conversaciones */

state.session = null;
state.sessions = [];
state.sessionsLoaded = false;
state.preview = null;
state.drawerOpen = false;

function setSession(sess) {
  if (!sess) return;
  state.session = sess;
  const title = sess.count ? sess.title : T("Conversación nueva");
  el.convTitle.textContent = title;
  document.title = sess.count ? `${title} · ${who()}` : who();
}

const relDate = (ts) => {
  if (!ts) return "";
  const d = new Date(ts * 1000), now = new Date();
  const days = Math.floor((now - d) / 86400000);
  if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
  if (days < 1 || (days < 2 && now.getDate() - d.getDate() === 1)) return T("ayer");
  if (days < 7) return d.toLocaleDateString(LOCALE, { weekday: "long" });
  return d.toLocaleDateString(LOCALE, { day: "numeric", month: "short" });
};

function openDrawer(open) {
  state.drawerOpen = open;
  el.convDrawer.hidden = el.convBackdrop.hidden = !open;
  if (open) {
    openMenu(false);
    renderSessions();
    send({ type: "sessions" });
    setTimeout(() => !isDesktop() || el.convSearch.focus({ preventScroll: true }), 50);
  }
}

function renderSessions() {
  const q = el.convSearch.value.trim().toLowerCase();
  const items = state.sessions.filter((x) => x.own)      // las de otros canales de Hermes no se muestran
    .filter((x) => !q || `${x.title} ${x.preview}`.toLowerCase().includes(q));
  el.convList.replaceChildren();
  if (!state.sessionsLoaded) {
    el.convList.append(skeleton("items", 6));
    return;
  }
  if (!items.length) {
    const e = document.createElement("p");
    e.className = "drawer__empty";
    e.textContent = q ? T("No hay conversaciones con eso.") : T("Todavía no hay conversaciones.");
    el.convList.appendChild(e);
    return;
  }
  for (const x of items) el.convList.appendChild(sessionRow(x));
  const idle = items.filter((x) => !x.current && !x.active && x.id !== state.session?.id).length;
  if (!q && idle) el.convList.appendChild(clearIdleButton(idle));
}

/** "Borrar las N que no están en uso": todas menos la actual. Pide confirmar con un segundo toque. */
function clearIdleButton(n) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "drawer__clear";
  const label = T`Borrar ${n === 1 ? T("la que no está") : T`las ${n} que no están`} en uso`;
  b.textContent = label;
  b.title = T("Todas menos la conversación actual");
  let armed = 0;
  b.addEventListener("click", () => {
    if (state.busy) return toast(T("Esperá a que termine de responder."));
    if (Date.now() - armed > 4000) {
      armed = Date.now();
      b.classList.add("is-confirm");
      b.textContent = T`¿Seguro? Se borran ${n} para siempre. Tocá de nuevo`;
      setTimeout(() => { if (b.isConnected && Date.now() - armed >= 4000) { b.classList.remove("is-confirm"); b.textContent = label; } }, 4100);
      return;
    }
    b.disabled = true;
    b.textContent = T("Borrando…");
    send({ type: "delete_inactive", scope: "own" });
  });
  return b;
}

function sessionRow(x) {
  const row = document.createElement("div");
  row.className = "conv" + (x.id === state.session?.id ? " is-current" : "");
  row.setAttribute("role", "listitem");

  const line = document.createElement("div");
  line.className = "conv__row";
  const main = document.createElement("button");
  main.type = "button";
  main.className = "conv__main";
  const title = document.createElement("span");
  title.className = "conv__title";
  title.textContent = x.title;
  const meta = document.createElement("span");
  meta.className = "conv__meta";
  if (x.id === state.session?.id) {
    const now = document.createElement("span");
    now.className = "conv__badge conv__badge--now";
    now.textContent = T("Actual");
    meta.appendChild(now);
  }
  meta.append(T`${relDate(x.last_active)} · ${x.count} mensajes`);
  const prev = document.createElement("span");
  prev.className = "conv__preview";
  prev.textContent = x.preview;
  main.append(title, meta, prev);
  main.addEventListener("click", () => {
    if (x.id === state.session?.id && !state.preview) return openDrawer(false);
    send({ type: "open_session", id: x.id });
    openDrawer(false);
  });

  const more = document.createElement("button");
  more.type = "button";
  more.className = "conv__more";
  more.setAttribute("aria-label", T("Opciones"));
  more.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg>';
  line.append(main, more);
  row.appendChild(line);

  const actions = document.createElement("div");
  actions.className = "conv__actions";
  actions.hidden = true;
  const btn = (label, fn, cls = "") => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    if (cls) b.className = cls;
    b.addEventListener("click", fn);
    actions.appendChild(b);
    return b;
  };
  btn(T("Renombrar"), () => renameRow(row, x));
  const del = btn(T("Borrar"), () => {
    if (!del.classList.contains("is-confirm")) {
      del.classList.add("is-confirm");
      del.textContent = T("¿Seguro? Tocá de nuevo");
      setTimeout(() => { del.classList.remove("is-confirm"); del.textContent = T("Borrar"); }, 4000);
      return;
    }
    send({ type: "delete_session", id: x.id });
    row.remove();
  }, "is-danger");
  row.appendChild(actions);
  more.addEventListener("click", () => {
    actions.hidden = !actions.hidden;
  });
  return row;
}

function renameRow(row, x) {
  row.querySelector(".conv__actions").hidden = true;
  const form = document.createElement("form");
  form.className = "conv__rename";
  const input = document.createElement("input");
  input.value = x.title;
  input.maxLength = 80;
  input.setAttribute("aria-label", T("Nuevo nombre"));
  const ok = document.createElement("button");
  ok.type = "submit";
  ok.textContent = T("Guardar");
  form.append(input, ok);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const title = input.value.trim();
    if (title) {
      send({ type: "rename_session", id: x.id, title });
      x.title = title;
      row.querySelector(".conv__title").textContent = title;
    }
    form.remove();
  });
  row.appendChild(form);
  input.focus();
  input.select();
}

function enterPreview(sess, history) {
  state.preview = sess;
  el.previewTitle.textContent = sess.title;
  el.previewMeta.textContent = T`${sess.label} · ${sess.count} mensajes · solo lectura`;
  el.previewBar.hidden = false;
  el.chat.classList.add("is-preview");
  el.composer.classList.add("is-disabled");
  renderHistory(history);
}

function exitPreview() {
  if (!state.preview) return;
  state.preview = null;
  el.previewBar.hidden = true;
  el.chat.classList.remove("is-preview");
  el.composer.classList.remove("is-disabled");
}

el.previewBack.addEventListener("click", () => send({ type: "hello", tts: state.tts, device: deviceId }));
const previewDelete = $("previewDelete");
previewDelete.addEventListener("click", () => {
  if (!state.preview) return;
  if (!previewDelete.classList.contains("is-confirm")) {
    previewDelete.classList.add("is-confirm");
    previewDelete.textContent = state.preview.active ? T("¿Seguro? Es la charla activa") : T("¿Seguro?");
    setTimeout(() => { previewDelete.classList.remove("is-confirm"); previewDelete.textContent = T("Borrar"); }, 4000);
    return;
  }
  previewDelete.classList.remove("is-confirm");
  previewDelete.textContent = T("Borrar");
  send({ type: "delete_session", id: state.preview.id });
});
el.previewResume.addEventListener("click", () => state.preview && send({ type: "resume_session", id: state.preview.id }));
el.convBtn.addEventListener("click", () => openDrawer(true));
el.convTitle.addEventListener("click", () => openDrawer(true));
el.convClose.addEventListener("click", () => openDrawer(false));
el.convBackdrop.addEventListener("click", () => openDrawer(false));
el.convNew.addEventListener("click", () => {
  if (state.busy) return toast(T("Esperá a que termine de responder."));
  send({ type: "new_session" });
  openDrawer(false);
});
// Conversación nueva desde la cabecera: segundo toque para confirmar (la actual queda en la lista).
let hudNewArmed = 0;
$("hudNew").addEventListener("click", () => {
  if (state.busy) return toast(T("Esperá a que termine de responder."));
  if (Date.now() - hudNewArmed > 3000) {
    hudNewArmed = Date.now();
    $("hudNew").classList.add("is-armed");
    setTimeout(() => $("hudNew").classList.remove("is-armed"), 3000);
    return toast(T("Tocá de nuevo para empezar una conversación nueva."), 2600);
  }
  hudNewArmed = 0;
  $("hudNew").classList.remove("is-armed");
  send({ type: "new_session" });
});
el.convSearch.addEventListener("input", renderSessions);

let confirmClear = 0;
el.summarize.addEventListener("click", () => {
  if (state.busy) return toast(T("Esperá a que termine de responder."));
  openDrawer(false);
  send({ type: "summarize_session" });
});

el.clearChat.addEventListener("click", () => {
  if (state.busy) return toast(T("Esperá a que termine de responder."));
  const label = el.clearChat.querySelector("span");
  if (Date.now() - confirmClear > 3000) {
    confirmClear = Date.now();
    label.textContent = T("¿Seguro? Se borra para siempre");
    setTimeout(() => (label.textContent = T("Borrar esta conversación")), 3000);
    return;
  }
  confirmClear = 0;
  label.textContent = T("Borrar esta conversación");
  openDrawer(false);
  send({ type: "clear_session" });   // el servidor la borra en Hermes y abre una nueva
});

/* ============================================================ acceso */

function showLogin() {
  exitTalk();
  loginStep();
  document.body.classList.add("is-locked");
  el.login.hidden = false;
  el.login.classList.remove("is-leaving");
  avatar.setActivity("sleeping");
  setStatus("offline", T("Durmiendo"));
  setTimeout(() => el.password.focus(), 50);
}

/** El paso después de la contraseña: "code" pide el código; "enroll" asocia el teléfono; "backups" muestra los de respaldo. */
let loginAt = "";
function loginStep(at = "", data = null) {
  loginAt = at;
  const box = $("loginStep"), field = (id, on) => { $(id).closest(".login__field").hidden = !on; };
  field("password", !at);
  if (state.accounts) field("username", !at);
  box.hidden = !at;
  box.replaceChildren();
  el.loginForm.querySelector(".login__help").hidden = !!at;
  el.loginBtn.textContent = at === "backups" ? T("Ya los guardé") : at ? T("Entrar") : T("Despertar");
  el.loginError.textContent = "";
  if (!at) return;
  const title = mk("h2", "login__h", at === "code" ? T("Código de tu app") : at === "enroll" ? T("Asociá tu teléfono") : T("Tus códigos de respaldo"));
  box.append(title);
  if (at === "backups") { box.append(backupsView(data)); return; }
  if (at === "enroll") box.append(setupView(data));
  const label = mk("label", "login__field"), code = mk("input");
  for (const [k, v] of Object.entries(codeAttrs())) code.setAttribute(k, v);
  code.id = "loginCode";
  label.append(mk("span", at === "code" ? "sr-only" : "tfa-note", at === "code" ? T("Código de 6 números") : T("Después, escribí el código de 6 números que muestra:")), code);
  box.append(label);
  if (at === "code") {
    const lost = mk("details", "tfa-more");
    lost.append(mk("summary", "", T("No tengo mi teléfono")), mk("p", "tfa-note", T("Escribí ahí mismo uno de tus códigos de respaldo. Si no los tenés, en el servidor se puede quitar con: ./hmictl doble-factor quitar USUARIO")));
    box.append(lost);
  }
  const back = mk("button", "login__back", T("Volver"));
  back.type = "button";
  back.addEventListener("click", () => { el.password.value = ""; loginStep(); el.password.focus(); });
  box.append(back);
  if (at === "code") setTimeout(() => code.focus(), 50);
}

function enterApp(lang) {
  if (lang && lang !== LANG) { location.reload(); return; }     // su cuenta usa otro idioma
  el.password.value = "";
  el.login.classList.add("is-leaving");
  document.body.classList.remove("is-locked");
  setTimeout(() => (el.login.hidden = true), 600);
  avatar.setActivity("idle");
  state.greeted = false;
  fetch("/api/me", { credentials: "same-origin" }).then((x) => x.json()).then((me) => {
    state.me = me.user || null;
    setPerms(me.user?.role, me.perms);
  }).catch(() => {});
  connect();
}

let loginLang = "";
el.loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  unlockAudio();
  if (loginAt === "backups") { enterApp(loginLang); return; }
  el.loginError.textContent = "";
  el.loginBtn.disabled = true;
  try {
    const r = await fetch("/api/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: el.password.value, username: $("username").value.trim().toLowerCase(), code: loginAt ? $("loginCode").value : "" }),
    });
    if (r.ok) {
      const { lang, backups } = await r.json().catch(() => ({}));
      if (backups?.length) { loginLang = lang; loginStep("backups", backups); return; }
      enterApp(lang);
      return;
    }
    const body = await r.json().catch(() => ({}));
    if (body.error === "code" || body.error === "enroll") { loginStep(body.error, body.setup); return; }
    if (body.error === "bad_code") $("loginCode").value = "";
    el.loginError.textContent = body.error === "bad_code" ? (body.message ? `${body.message[0].toUpperCase()}${body.message.slice(1)}.` : T("Ese código no es, o ya se usó: esperá el siguiente.")) : r.status === 429
      ? T`Demasiados intentos. Probá en ${Math.ceil((body.retry_after || 60) / 60)} min.`
      : (state.accounts ? T("Usuario o contraseña incorrectos.") : T("Contraseña incorrecta."));
    el.loginForm.classList.remove("is-shaking");
    void el.loginForm.offsetWidth;
    el.loginForm.classList.add("is-shaking");
    avatar.onPoke();
  } catch {
    el.loginError.textContent = T("No pude conectar con el servidor.");
  } finally {
    el.loginBtn.disabled = false;
  }
});

/* ============================================================ loop de UI */

function frame() {
  // Sin voz ni micrófono esto corre 10 veces por segundo en vez de 60.
  const active = state.talk || player.playing || state.recording || performance.now() < state.fakeTalkUntil;
  if (active) requestAnimationFrame(frame);
  else setTimeout(frame, 100);
  if (state.talk) {
    loop.tick();
    if (!player.playing) avatar.setInputLevel(state.hearing ? Math.max(0.25, loop.level()) : loop.level() * 0.5);
    if (!loop.muted && !player.playing && !state.busy && !state.voicePending && loop.quietFor() > TALK_IDLE_EXIT) {
      exitTalk();
      toast(T("Modo conversación pausado: nadie habló en 3 minutos."), 4000);
    }
  }
  avatar.setMouthShape(player.playing ? player.mouthShape() : null);
  syncStopButton();
  if (player.playing) {
    avatar.setMouthLevel(player.level());
  } else if (performance.now() < state.fakeTalkUntil) {
    // Sin voz: la boca acompaña el texto con un ritmo de sílabas (suave, sin saltos al azar)
    const t = performance.now() / 1000;
    avatar.setMouthLevel(0.18 + 0.32 * Math.abs(Math.sin(t * 9.5)) * (0.6 + 0.4 * Math.sin(t * 3.1)));
  } else {
    avatar.setMouthLevel(0);
  }
  if (state.recording) {
    const lvl = recorder.level();
    avatar.setInputLevel(lvl);
    levels.push(lvl);
    if (levels.length > 400) levels.splice(0, levels.length - 400);
    drawWave();
    const s = Math.floor(recorder.elapsed());
    el.recTime.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    if (recorder.elapsed() > 90) finishRecording(false);
  }
}

/* ============================================================ inicio */

async function init() {
  setStage(state.stageManual);
  setSection("chat");
  setVoice(state.tts, { gesture: false });
  updateAction();
  autosize();
  showEmpty();
  requestAnimationFrame(frame);
  if (!window.isSecureContext) toast(T("Conexión no segura: el micrófono no va a funcionar."), 6000);
  try {
    const r = await fetch("/api/me", { credentials: "same-origin" });
    const me = await r.json();
    state.accounts = !!me.accounts;
    state.me = me.user || null;
    setPerms(me.user?.role, me.perms);       // la app oculta lo que el rol no puede (el servidor igual lo frena)
    if (me.accounts) {                       // con cuentas: usuario y contraseña (el campo oculto ya no hace falta)
      $("usernameField").hidden = false;
      $("username").required = true;
      $("usernameHidden").remove();
    }
    const qr = location.hash.match(/^#entrar=([\w-]{10,100})$/)?.[1];      // el QR de la pantalla de la máquina, la primera vez
    if (qr) history.replaceState(null, "", location.pathname);
    let used = false;
    if (qr && !me.authenticated) {
      const r2 = await fetch("/api/enter", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: qr }) });
      if (r2.ok) { location.reload(); return; }
      used = true;
    }
    if (me.authenticated) connect();
    else showLogin();
    if (used) el.loginError.textContent = T("Ese QR ya se usó o venció. En la pantalla de la máquina hay uno nuevo en un momento, o entrá con el usuario y la contraseña que se ven ahí.");
    if (location.hash === "#mas" && me.authenticated) {              // de vuelta de una página suelta (licencias)
      history.replaceState(null, "", location.pathname);
      setSection("more");
    }
    if (location.hash === "#sistema" && me.authenticated) {
      history.replaceState(null, "", location.pathname);
      setTimeout(() => openPage("updates"), 1500);
    }
    // abierta desde un aviso con la app cerrada: #tarea=t_… o #reunion=proyecto:id
    const hm = location.hash.match(/^#(tarea|reunion)=(.+)$/);
    if (hm && me.authenticated) {
      history.replaceState(null, "", location.pathname);
      setTimeout(() => {
        if (hm[1] === "tarea") openTask(decodeURIComponent(hm[2]));
        else { const [p, id] = hm[2].split(":").map(decodeURIComponent); openMinute(p, id); }
      }, 1500);
    }
    if (!me.configured) el.loginError.textContent = T("Falta configurar la contraseña en el servidor.");
  } catch {
    setStatus("offline", T("Servidor inaccesible"));
    avatar.setActivity("sleeping");
    setTimeout(init, 4000);
  }
}

// El audio se habilita con un toque, sea donde sea. En pantallas táctiles vale recién al soltar (pointerdown no
// cuenta), y puede volver a frenarse (una llamada, otra app): por eso se intenta en cada toque hasta que ande.
for (const ev of ["pointerup", "touchend", "click", "keydown"]) {
  document.addEventListener(ev, () => { if (state.tts) tapAudio(); }, { capture: true, passive: true });
}
const soundAsk = mk("button", "sound-ask", T("Tocá para escuchar"));
soundAsk.type = "button";
soundAsk.hidden = true;
soundAsk.addEventListener("click", () => unlockAudio());
document.body.append(soundAsk);
onAudioBlocked((on) => { soundAsk.hidden = !on; });

init();


/* ============================================================ con quién hablar (El agente principal o un subagente) */

// Tono del escenario para cada subagente (El agente principal conserva sus colores).
function agentHue(id) {
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) % 360;
  return 60 + (h % 240);
}

function applyAgent(a, announce = false) {
  const changed = state.agent && state.agent.id !== a.id;
  state.agent = a;
  $("agentName").textContent = a.name;
  el.input.placeholder = T`Escribile a ${a.name}…`;
  $("miniName").textContent = a.name;
  document.querySelector('.nav__btn[data-section="chat"] span').textContent = a.name;
  el.app.dataset.agent = a.main ? "" : a.id;
  el.stage.style.setProperty("--agent-hue", a.main ? "0deg" : `${agentHue(a.id)}deg`);
  // El agente principal tiene su cara; un subagente se ve como el núcleo, con otro color.
  const style = a.main ? store.get("avatarStyle", "robot") : "core";
  avatar.setStyle(STYLES.includes(style) ? style : "robot");
  document.documentElement.dataset.avatar = avatar.style;
  if (changed && announce) toast(T`Ahora hablás con ${a.name}.`, 2500);
}

handlers.identity = (m) => {
  setMainName(m.main_name);
  if (m.agent) applyAgent(m.agent);
  pulseView?.setMainName?.(mainName());
};

function reloadWhenIdle() {
  if (state.recording || state.busy || state.talk) { setTimeout(reloadWhenIdle, 3000); return; }
  location.reload();
}
