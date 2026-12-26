// Panel "Estado": el puente de mando de la flota (Three.js, servido localmente; las piezas están en pulse-fx.js).
//   Centro     el agente principal: un núcleo que se enciende cuando piensa o trabaja. En la mesa, alrededor, una barra por
//              minuto de la última hora (llamadas al modelo), en su lugar del reloj.
//   Naves      un agente cada una; el casco dice el rol. El arco del piso se vacía mientras no da señales: vacío = trabado.
//   Afuera     los modelos: columna si está en casa, portal si está en internet; y los servicios, chicos.
//   Rayos      núcleo ↔ nave cuando trabaja; nave ↔ modelo mientras lo usa. Al crear o terminar una tarea viaja una luz.
//   Consola    abajo: ritmo, tokens, terminadas, máquina, la última hora y todo el equipo a un toque.
// Ese es el estilo "Espacial". El "Simple" (pulse-net.js) cuenta lo mismo con agentes, tarjetas, servidores y mensajes, sin naves
// ni salto de llegada; se elige en Más y se puede cambiar en vivo (setStyle).
// Cada tarea en curso tiene un pulso: ok · quieto · trabado · bucle (ver hmi/pulse.py). Tocar algo vuela hasta ahí y
// abre su ficha. Se carga recién al abrir el panel (import dinámico desde main.js).

import { T, LOCALE } from "./i18n.js";
import {
  WebGLRenderer, Scene, PerspectiveCamera, Group, Mesh, MeshBasicMaterial, OctahedronGeometry, SphereGeometry, BufferGeometry,
  Line, LineSegments, LineBasicMaterial, LineDashedMaterial, EdgesGeometry, Sprite, SpriteMaterial, CanvasTexture,
  Color, Vector3, Vector2, Raycaster, QuadraticBezierCurve3, AdditiveBlending,
} from "/vendor/three/three.module.js";
import { OrbitControls } from "/vendor/three/OrbitControls.js";
import { mainName } from "./names.js";
import { tokens } from "./usage.js";
import { clock as fxClock, Glow, nebula, starfield, jumpLines, holoTable, WAVES, reactor, hourRing, ship, gauge, server, dataBeam, holoMaterial } from "./pulse-fx.js";
import * as net from "./pulse-net.js";

const UP = new Vector3(0, 1, 0);
const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const TAU = Math.PI * 2;

const MAIN_COLORS = { idle: "#00f0ff", listening: "#39ff88", thinking: "#fcee0a", working: "#ff9b3d", speaking: "#b48cff", sleeping: "#4b5873" };
const MAIN_LABELS = { idle: T("en espera"), listening: T("escuchando"), thinking: T("pensando"), working: T("usando herramientas"), speaking: T("hablando"), sleeping: T("durmiendo") };
const STATE = {           // estado del agente → [color fijo o null (usa su tono), brillo, parpadeo Hz, texto]
  libre: [null, 0.35, 0, T("libre")],
  arrancando: [null, 0.75, 0.6, T("arrancando")],
  trabajando: [null, 1, 0.9, T("trabajando")],
  quieto: ["#ffb020", 0.8, 0.35, T("quieto")],
  esperando: ["#4d8dff", 0.6, 0.3, T("espera lugar")],
  trabado: ["#ff2a6d", 1, 1.2, T("sin señales")],
  bucle: ["#ff2a6d", 1.1, 3, T("en bucle")],
  bloqueado: ["#ff5050", 0.55, 0, T("bloqueado")],
};
const TASK_COLORS = { running: null, claimed: null, ready: "#4d8dff", todo: "#4d8dff", triage: "#ff2a6d", scheduled: "#4d8dff",
  blocked: "#ff2a6d", review: "#fcee0a", done: "#39ff88" };
const TASK_LABELS = { running: T("trabajando"), claimed: T("tomada"), ready: T("lista"), todo: T("en cola"), triage: T("por definir (se trabó dos veces)"),
  scheduled: T("programada"), blocked: T("bloqueada"), review: T("a revisar"), done: T("terminada") };
const PULSE_TEXT = { ok: T("avanza"), quieto: T("quieto"), espera: T("espera lugar"), trabado: T("sin señales"), bucle: T("en bucle") };
const TOOL_VERBS = {       // herramienta de Hermes → qué está haciendo, en criollo
  terminal: T("terminal"), read_file: T("lee"), write_file: T("escribe"), patch: T("edita"), search_files: T("busca"),
  execute_code: T("ejecuta código"), browser_exec: T("navegador"), web_search: T("busca en la web"), web_extract: T("lee una página"),
  skill_view: T("consulta una habilidad"), kanban_show: T("mira la tarea"), kanban_list: T("mira el tablero"),
  kanban_create: T("crea una tarea"), kanban_complete: T("termina la tarea"), kanban_block: T("pide ayuda"),
  kanban_unblock: T("desbloquea"), kanban_comment: T("comenta"), kanban_heartbeat: T("avisa que sigue"),
  lancedb_recall: T("recuerda"), lancedb_remember: T("guarda un recuerdo"), lancedb_forget: T("olvida algo"), delegate_task: T("delega"),
};
const verb = (tool) => TOOL_VERBS[tool] || (tool || "").replace(/_/g, " ");
const FOCUS_DIST = { main: 15, agent: 8.5, task: 5.5, svc: 7, srv: 9.5 };   // a qué distancia vuela la cámara al elegir un nodo
const FLOOR = -2.4;        // altura de la mesa
const HULL = { dev: "dev", vision: "eye", security: "guard" };      // rol → casco (los demás, transbordador)
const ENGINE = { trabajando: 1, arrancando: 0.6, bucle: 1, quieto: 0.45, trabado: 0.12, esperando: 0.25 };
const WORKING = ["trabajando", "arrancando", "quieto", "trabado", "bucle"];

function hue(id) {         // el mismo tono por agente que en el Equipo
  let x = 0;
  for (const ch of id || "") x = (x * 31 + ch.charCodeAt(0)) % 360;
  return 60 + (x % 240);
}
const agentColor = (id) => new Color().setHSL(hue(id) / 360, 0.95, 0.6);

function ago(sec) {
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return `${sec} s`;
  if (sec < 3600) return `${Math.floor(sec / 60)} min`;
  return `${Math.floor(sec / 3600)} h ${Math.floor((sec % 3600) / 60)} min`;
}
function clock(ts) {
  return new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}
function mk(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function glowTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d");
  const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grad.addColorStop(0, "rgba(255,255,255,1)");
  grad.addColorStop(0.12, "rgba(255,255,255,0.7)");
  grad.addColorStop(0.32, "rgba(255,255,255,0.12)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  return new CanvasTexture(c);
}

export class PulseView {
  /** @param {HTMLElement} root  #pulse (ya existe en index.html) */
  constructor(root, deps) {
    this.root = root;
    this.d = deps;               // { send, openTask(id, live), stopTask(id, reason), talkTo(id), style: "space" | "net" }
    this.net = deps.style === "net";
    this.canvas = root.querySelector("#pvCanvas");
    this.labels = root.querySelector("#pvLabels");
    this.card = root.querySelector("#pvCard");
    this.feed = root.querySelector("#pvFeed");
    this.strip = root.querySelector("#pvStrip");
    this.sub = root.querySelector("#pvSub");
    this.open = false;
    this.data = null;
    this.nodes = new Map();      // id → nodo (main, agent:<id>, task:<id>, svc:<id>)
    this.links = new Map();
    this.comets = [];
    this.wave = 0;
    this.selected = null;
    this.mainAct = "idle";
    this.seenEvents = null;
    this.t = 0;
    this._v1 = new Vector3();
    this._v2 = new Vector3();
    this._c1 = new Color();
    this._setup();
  }

  // ------------------------------------------------------------ escena
  _setup() {
    const renderer = new WebGLRenderer({ canvas: this.canvas, antialias: false, powerPreference: "high-performance" });
    this.ratio = Math.min(window.devicePixelRatio || 1, 2);
    renderer.setPixelRatio(this.ratio);
    this.renderer = renderer;
    this.scene = new Scene();
    this.glow = new Glow(renderer);
    this.camera = new PerspectiveCamera(50, 1, 0.1, 400);
    this.camera.position.set(0, 14, 22);
    const controls = new OrbitControls(this.camera, this.canvas);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = true;               // dos dedos (o clic derecho) mueven el mapa
    controls.screenSpacePanning = true;
    controls.minDistance = 3;
    controls.maxDistance = 90;
    controls.maxPolarAngle = Math.PI * 0.56;
    this.spin = localStorage.getItem("hmi.pulse.spin") !== "0" && !reduceMotion();
    // carteles: ocultos salvo lo elegido o seguido (y las alertas); se recuerda
    this.showLabels = localStorage.getItem("hmi.pulse.labels") === "1";
    controls.autoRotate = this.spin;
    controls.autoRotateSpeed = 0.35;
    controls.addEventListener("start", () => {
      controls.autoRotate = false;
      clearTimeout(this.spinTimer);
      this.touching = true;
      if (this.aim) this.aim.dist = this.aim.dirT = null;      // el zoom y el ángulo pasan a ser tuyos
      this._tour(false);
    });
    controls.addEventListener("end", () => {
      this.touching = false;
      clearTimeout(this.spinTimer);
      if (this.spin) this.spinTimer = setTimeout(() => { controls.autoRotate = this.spin; }, 7000);
    });
    this.controls = controls;
    this.aim = null;                           // {node | at, dist}: hacia dónde vuela la cámara
    this.ticks = [];                           // pasos que van saliendo de cada agente
    this.steps = new Map();
    this.glowTex = glowTexture();
    this.world = new Group();
    this.scene.add(this.world);
    this.scene.add(this.stars = starfield(), this.jump = jumpLines());
    this.jump.visible = false;
    this.table = holoTable();
    this.table.position.y = FLOOR;
    this.scene.add(this.table);
    this._scenery();
    this.hour = hourRing();
    this.hour.mesh.position.y = FLOOR + 0.03;
    this.world.add(this.hour.mesh);
    this.deck = this.root.querySelector("#pvDeck");
    this.reticle = mk("span", "pv-reticle");
    this.reticle.hidden = true;
    this.labels.append(this.reticle);
    this.deck.addEventListener("click", (e) => {
      const b = e.target.closest("[data-go]");
      if (b) this.select(b.dataset.go);
    });
    this._makeMain();

    this.ray = new Raycaster();
    this.pointer = new Vector2();
    let down = null;
    this.canvas.addEventListener("pointerdown", (e) => { down = { x: e.clientX, y: e.clientY }; });
    this.canvas.addEventListener("pointerup", (e) => {
      if (!down) return;
      const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y);
      down = null;
      if (moved < 8) this._pick(e.clientX, e.clientY);
    });
    this.canvas.addEventListener("dblclick", () => this.home());
    this.nav = this.root.querySelector("#pvNav");
    this.nav?.addEventListener("click", (e) => {
      const b = e.target.closest("[data-nav]");
      if (!b) return;
      if (b.dataset.nav === "home") this.home();
      else if (b.dataset.nav === "tour") this._tour(!this.touring);
      else if (b.dataset.nav === "spin") this.setSpin(!this.spin);
      else if (b.dataset.nav === "labels") this.setLabels(!this.showLabels);
    });
    this._navState();
    this.labels.addEventListener("click", (e) => {
      const l = e.target.closest("[data-node]");
      if (l) this.select(l.dataset.node);
    });
    this.feed.addEventListener("click", (e) => {
      const r = e.target.closest("[data-task]");
      if (r) this.select(`task:${r.dataset.task}`, true);
    });
    this.strip.addEventListener("click", (e) => {
      const b = e.target.closest("[data-svc]");
      if (b) this.select(`svc:${b.dataset.svc}`, true);
      if (e.target.closest("[data-feed]")) this.toggleFeed();
    });
    this.root.querySelector("#pvFeedBtn")?.addEventListener("click", () => this.toggleFeed());
    this.root.querySelector("#pvFeedClose")?.addEventListener("click", () => this.toggleFeed(false));
    if (this.wide && localStorage.getItem("hmi.pulse.feed") === "1") this.root.classList.add("pv-feed-open");
    this.root.querySelector("#pvFeedBtn")?.classList.toggle("is-on", this.root.classList.contains("pv-feed-open"));
    new ResizeObserver(() => this._resize()).observe(this.root);
    document.addEventListener("visibilitychange", () => { if (this.open) this.d.send({ type: "pulse_watch", on: !document.hidden }); });
  }

  /** Lo que rodea al mapa, según el estilo. */
  _scenery() {
    if (this.net) this.scene.add(this.room ??= net.room());
    else this.scene.add(this.sky ??= nebula(this.renderer));
    if (this.room) this.room.visible = this.net;
    if (this.sky) this.sky.visible = !this.net;
    this.stars.visible = !this.net;
    this.table.material.uniforms.uSweep.value = this.net ? 0 : 1;
  }

  /** Cambia el estilo en vivo: "space" o "net". Los datos y la cámara quedan como estaban. */
  setStyle(style) {
    if ((style === "net") === this.net) return;
    this.net = style === "net";
    this.jumpK = null;
    this.jump.visible = false;
    this.glow.out.uniforms.uJump.value = 0;
    this.world.visible = this.table.visible = true;
    for (const c of this.comets) { this.scene.remove(c.s); c.s.material.dispose(); }
    this.comets = [];
    for (const id of [...this.nodes.keys()]) this._drop(id);
    this._scenery();
    this._makeMain();
    this.setMainActivity(this.mainAct);
    if (this.data) this.setData(this.data);
  }

  _spark(color, scale) {
    const s = new Sprite(new SpriteMaterial({ map: this.glowTex, color, transparent: true, depthWrite: false, blending: AdditiveBlending }));
    s.scale.setScalar(scale);
    return s;
  }

  _hit(radius) {
    return new Mesh(new SphereGeometry(radius, 10, 8), new MeshBasicMaterial({ visible: false }));
  }

  _label(id, cls) {
    const l = mk("button", `pv-label ${cls}`);
    l.type = "button";
    l.dataset.node = id;
    l.append(mk("b"), mk("small"), mk("span", "pv-label__task"), mk("span", "pv-label__step"));
    this.labels.append(l);
    return l;
  }

  _beam(color) {
    const b = dataBeam(color);
    this.world.add(b.mesh);
    return b;
  }

  _makeMain() {
    const color = new Color(MAIN_COLORS.idle);
    const fx = (this.net ? net.brain : reactor)(color);
    const hit = this._hit(2.2);
    fx.group.add(hit);
    this.world.add(fx.group);
    hit.userData.node = "main";
    this.nodes.set("main", { id: "main", kind: "main", group: fx.group, fx, hit, color, pos: fx.group.position, label: this._label("main", "pv-label--main"),
      act: 0, beam: this._beam(color) });
  }

  _makeAgent(a) {
    const g = new Group();
    const base = agentColor(a.id);
    const role = this.data?.telemetry?.roles?.[a.id];
    const body = this.net ? net.bot(role, base) : ship(HULL[role] || "any", base);
    body.group.scale.setScalar(this.net ? 1.3 : 1.35);
    const halo = this._spark(base.clone(), 3);
    const hit = this._hit(1.35);
    g.add(body.group, halo, hit);
    const dial = gauge();
    const stem = new Line(new BufferGeometry().setFromPoints([new Vector3(), new Vector3()]),
      new LineBasicMaterial({ color: base.clone(), transparent: true, opacity: 0.25, blending: AdditiveBlending, depthWrite: false }));
    this.world.add(g, dial.mesh, stem);
    const id = `agent:${a.id}`;
    hit.userData.node = id;
    const node = { id, kind: "agent", agent: a.id, group: g, body, halo, dial, stem, hit, base, color: base.clone(), target: new Vector3(), pos: g.position,
      turn: 0, kickOut: 0, kickIn: 0, phase: (hue(a.id) / 60) % TAU, label: this._label(id, "pv-label--agent"),
      link: { ...this._beam(base), curve: new QuadraticBezierCurve3(new Vector3(), new Vector3(), new Vector3()) }, brain: this._beam(base) };
    this.nodes.set(id, node);
    return node;
  }

  _makeServer(s) {
    const color = new Color(s.local ? "#4da3ff" : "#c06bff");
    const fx = (this.net ? net.host : server)(s.local, color);
    const hit = this._hit(1.4);
    hit.position.y = 1;
    fx.group.add(hit);
    this.world.add(fx.group);
    hit.userData.node = s.id;
    const node = { id: s.id, kind: "srv", group: fx.group, fx, hit, base: color, color: color.clone(), target: new Vector3(), pos: fx.group.position, use: 0,
      label: this._label(s.id, "pv-label--srv") };
    this.nodes.set(s.id, node);
    return node;
  }

  _makeTask(t) {
    const g = new Group();
    const core = new Group();
    const shape = this.net ? net.card() : gem(0.2);
    const skin = holoMaterial(new Color(0xffffff));
    const wire = new LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.9, blending: AdditiveBlending, depthWrite: false });
    core.add(new Mesh(shape.solid, skin), new LineSegments(shape.lines, wire));
    const glow = this._spark(new Color(0xffffff), 1.2);
    const hit = this._hit(0.55);
    g.add(core, glow, hit);
    this.world.add(g);
    const id = `task:${t.id}`;
    const tether = new Line(new BufferGeometry().setFromPoints([new Vector3(), new Vector3()]),
      new LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.25, blending: AdditiveBlending, depthWrite: false }));
    this.world.add(tether);
    const node = { id, kind: "task", task: t.id, group: g, core, skin, wire, glow, hit, tether, color: new Color(0xffffff), target: new Vector3(),
      pos: g.position, phase: Math.random() * TAU, label: null };
    hit.userData.node = id;
    this.nodes.set(id, node);
    return node;
  }

  _makeService(s) {
    const g = new Group();
    const shape = this.net ? net.box() : gem(0.3);
    const color = new Color(0x39ff88), skin = holoMaterial(color);
    const wire = new LineBasicMaterial({ color, transparent: true, opacity: 0.8, blending: AdditiveBlending, depthWrite: false });
    const core = new Group();
    core.add(new Mesh(shape.solid, skin), new LineSegments(shape.lines, wire));
    if (!this.net) core.scale.set(0.8, 1.25, 0.8);
    const glow = this._spark(color.clone(), 1);
    const hit = this._hit(0.7);
    g.add(core, glow, hit);
    this.world.add(g);
    const id = `svc:${s.id}`;
    hit.userData.node = id;
    const node = { id, kind: "svc", svc: s.id, group: g, core, skin, wire, glow, hit, color, target: new Vector3(), pos: g.position,
      label: this._label(id, "pv-label--svc") };
    this.nodes.set(id, node);
    return node;
  }

  _drop(id) {
    const n = this.nodes.get(id);
    if (!n) return;
    for (const o of [n.group, n.link?.mesh, n.brain?.mesh, n.beam?.mesh, n.dial?.mesh, n.stem, n.tether]) {
      if (!o) continue;
      this.world.remove(o);
      o.traverse((x) => x.material?.dispose());       // las formas se comparten
    }
    n.label?.remove();
    this.nodes.delete(id);
    if (this.aim?.node === n) this.aim = null;
    if (this.selected === id) this.select(null);
  }

  // ------------------------------------------------------------ datos
  setMainName() { this._labels(true); if (this.selected === "main") this._card(); }

  setMainActivity(act) {
    this.mainAct = act || "idle";
    const n = this.nodes.get("main");
    if (n) n.color.set(MAIN_COLORS[this.mainAct] || MAIN_COLORS.idle);
    if (this.selected === "main") this._card();
  }

  setData(m) {
    const first = !this.data;
    this.data = m;
    this.gotAt = performance.now();
    this.byTask = new Map((m.tasks || []).map((t) => [t.id, t]));
    this.byAgent = new Map((m.agents || []).map((a) => [a.id, a]));
    const wide = this.wide;
    // agentes (sin el principal: es el centro)
    const subs = (m.agents || []).filter((a) => !a.main);
    const want = new Set(["main"]);
    const R = this.R = Math.max(wide ? 7.5 : 5.4, subs.length * 0.52);
    subs.forEach((a, i) => {
      const id = `agent:${a.id}`;
      want.add(id);
      const n = this.nodes.get(id) || this._makeAgent(a);
      const ang = -Math.PI / 2 + (i / Math.max(1, subs.length)) * TAU;
      n.target.set(Math.cos(ang) * R, this.net ? -0.75 : Math.sin(i * 1.7) * 0.35 - 0.2, Math.sin(ang) * R);
      if (first || !n.placed) { n.pos.copy(n.target); n.placed = true; }
      n.data = a;
    });
    // tareas: hasta 7 por agente, la que trabaja primero
    const per = new Map();
    for (const t of m.tasks || []) {
      const owner = t.agent && this.nodes.has(`agent:${t.agent}`) ? `agent:${t.agent}` : "main";
      if (!per.has(owner)) per.set(owner, []);
      per.get(owner).push(t);
    }
    for (const [owner, list] of per) {
      list.sort((a, b) => rank(a) - rank(b));
      list.slice(0, 7).forEach((t, i) => {
        const id = `task:${t.id}`;
        want.add(id);
        const n = this.nodes.get(id) || this._makeTask(t);
        n.owner = owner;
        n.slot = i;
        n.count = Math.min(7, list.length);
        n.data = t;
        if (!n.placed) { n.pos.copy(this.nodes.get(owner)?.pos || new Vector3()); n.placed = true; }
      });
      const on = this.nodes.get(owner);
      if (on) on.hidden = Math.max(0, list.length - 7);
    }
    // anillo exterior: los modelos que usa el equipo y, entre medio, los servicios
    const srvs = this._servers(m);
    const svcs = (m.services || []).filter((x) => x.id !== "model-main" || !srvs.length);
    const RS = this.RS = R + (wide ? 5 : 3.5);
    const total = srvs.length + svcs.length, step = srvs.length ? total / srvs.length : 0;
    const spots = Array.from({ length: total }, (_, i) => i);
    const mine = srvs.map((_, i) => Math.floor(i * step));
    const rest = spots.filter((i) => !mine.includes(i));
    const place = (n, i, y) => {
      const ang = (i / total) * TAU - Math.PI / 2 + Math.PI / Math.max(1, subs.length);        // entre nave y nave, no detrás
      n.target.set(Math.cos(ang) * RS, y, Math.sin(ang) * RS);
      if (!n.placed) { n.pos.copy(n.target); n.placed = true; }
    };
    srvs.forEach((x, i) => {
      want.add(x.id);
      const n = this.nodes.get(x.id) || this._makeServer(x);
      place(n, mine[i], FLOOR);
      n.data = x;
    });
    svcs.forEach((x, i) => {
      const id = `svc:${x.id}`;
      want.add(id);
      const n = this.nodes.get(id) || this._makeService(x);
      place(n, rest[i], FLOOR + 0.7);
      n.data = x;
      n.color.set(x.ok ? "#39ff88" : "#ff2a6d");
    });
    for (const id of [...this.nodes.keys()]) if (!want.has(id)) this._drop(id);
    this._flowLinks(m.links || []);
    this._events(m.events || []);
    this._newSteps(first);
    this._labels(true);
    this._strip();
    this._feed();
    this._sub();
    this._deck();
    if (this.selected) this._card();
    if (first) this._resize();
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
    return [...all.values()].sort((a, b) => a.id.localeCompare(b.id));
  }

  _flowLinks(links) {
    const keep = new Set();
    for (const l of links) {
      const key = `${l.from}>${l.to}`;
      if (!this.nodes.has(`task:${l.from}`) || !this.nodes.has(`task:${l.to}`)) continue;
      keep.add(key);
      if (this.links.has(key)) continue;
      const line = new Line(new BufferGeometry().setFromPoints([new Vector3(), new Vector3()]),
        new LineDashedMaterial({ color: 0xfcee0a, dashSize: 0.18, gapSize: 0.14, transparent: true, opacity: 0.55, depthWrite: false }));
      this.world.add(line);
      this.links.set(key, { line, from: `task:${l.from}`, to: `task:${l.to}` });
    }
    for (const [key, l] of this.links) {
      if (keep.has(key)) continue;
      this.world.remove(l.line);
      l.line.geometry.dispose();
      l.line.material.dispose();
      this.links.delete(key);
    }
  }

  _events(events) {
    // Eventos nuevos desde la última vez: ondas y paquetes. La primera vez solo se recuerdan.
    const keyOf = (e) => `${e.task}:${e.kind}:${e.at}`;
    if (!this.seenEvents) { this.seenEvents = new Set(events.map(keyOf)); return; }
    for (const e of [...events].reverse()) {
      const k = keyOf(e);
      if (this.seenEvents.has(k)) continue;
      this.seenEvents.add(k);
      const agent = this.nodes.get(`agent:${e.agent}`);
      const at = agent || this.nodes.get("main");
      if (e.alarm || e.kind === "blocked") this._wave(at.pos, "#ff2a6d");
      else if (e.kind === "completed") { this._wave(at.pos, "#39ff88"); if (agent) this._comet(agent, "#39ff88", true); }
      else if (e.kind === "created" || e.kind === "claimed") { if (agent) this._comet(agent, "#00f0ff", false); }
      else if (e.kind === "spawned") this._wave(at.pos, "#00f0ff");
    }
  }

  /** Cada vez que un agente da un paso nuevo (otra herramienta), sale un cartelito que sube desde el nodo. */
  _newSteps(first) {
    for (const n of this.nodes.values()) {
      if (n.kind !== "agent") continue;
      const t = n.data?.task && this.byTask.get(n.data.task);
      const r = t?.run;
      const sig = r ? `${r.tool}|${r.tool_args}|${r.tools}` : "";
      const was = this.steps.get(n.id);
      this.steps.set(n.id, sig);
      if (first || !r?.tool || sig === was) continue;
      if (!this._labelShown(n)) continue;
      if (reduceMotion()) continue;
      const el = mk("span", `pv-tick${r.pulse === "bucle" ? " is-bad" : ""}`);
      el.append(mk("b", "", verb(r.tool)));
      if (r.tool_args) el.append(mk("span", "", ` ${r.tool_args}`));
      this.labels.append(el);
      this.ticks.push({ el, node: n, t: 0 });
      const mine = this.ticks.filter((k) => k.node === n);
      if (mine.length > 2) { mine[0].el.remove(); this.ticks.splice(this.ticks.indexOf(mine[0]), 1); }
    }
  }

  /** Onda en la mesa desde un punto. */
  _wave(pos, color) {
    if (reduceMotion()) return;
    const u = this.table.material.uniforms, i = this.wave++ % WAVES;
    u.uWave.value[i].set(pos.x, pos.z, 0, 0);
    u.uWaveC.value[i].set(color);
  }

  /** Una luz que viaja por el rayo: del núcleo a la nave (tarea nueva) o de vuelta (terminada). */
  _comet(agent, color, home) {
    if (reduceMotion()) return;
    agent[home ? "kickIn" : "kickOut"] = 1;
    const s = this._spark(new Color(color), this.net ? 1.3 : 1.7);
    if (this.net) s.material.map = this.mailTex ??= net.envelope();
    this.scene.add(s);
    this.comets.push({ s, agent: agent.id, u: 0, home, color });
  }

  // ------------------------------------------------------------ textos
  get wide() { return this.root.clientWidth >= 700 && this.root.clientWidth / Math.max(1, this.root.clientHeight) > 0.9; }

  _agentState(a) { return STATE[a?.state] || STATE.libre; }

  _labels() {
    // las tareas solo llevan cartel cuando necesitan que las mires (bloqueadas, trabadas, en bucle)
    for (const n of this.nodes.values()) {
      if (n.kind !== "task") continue;
      const d = n.data || {};
      const loud = d.status === "blocked" || d.status === "triage" || d.run?.pulse === "trabado" || d.run?.pulse === "bucle";
      if (loud && !n.label) n.label = this._label(n.id, "pv-label--task");
      else if (!loud && n.label) { n.label.remove(); n.label = null; }
    }
    for (const n of this.nodes.values()) {
      if (!n.label) continue;
      n.lw = n.lh = undefined;
      const [b, s, task, step] = n.label.children;
      task.textContent = step.textContent = "";
      if (n.kind === "main") {
        b.textContent = mainName();
        const busyTeam = (this.data?.agents || []).filter((a) => !a.main && WORKING.includes(a.state)).length;
        s.textContent = MAIN_LABELS[this.mainAct] || T("en espera");
        if (busyTeam) task.textContent = T`coordina · ${busyTeam} trabajando`;
        n.label.dataset.tone = this.mainAct === "idle" ? "" : "on";
      } else if (n.kind === "agent") {
        const a = n.data || {};
        const st = this._agentState(a);
        b.textContent = a.name ? a.name[0].toUpperCase() + a.name.slice(1) : n.agent;
        const t = a.task && this.byTask?.get(a.task);
        const r = t?.run;
        if (r) {
          // lo importante a la vista: qué tarea, qué paso y hace cuánto se movió
          s.textContent = r.pulse === "espera" ? t.now?.text || st[3] : r.alive === false ? T("trabado · proceso caído")
            : `${st[3]} · ${r.idle < 20 ? T("ahora") : T`hace ${ago(r.idle)}`}`;
          task.textContent = `▸ ${t.title}`;
          if (r.tool) step.textContent = `› ${verb(r.tool)}${r.tool_args ? ` ${r.tool_args}` : ""}`;
          else if (r.opencode) step.textContent = T("› OpenCode programando");
        } else {
          const extra = [a.queued ? T`${a.queued} en cola` : "", a.paused ? T`${a.paused} en pausa` : "", a.blocked ? T`${a.blocked} bloqueada${a.blocked > 1 ? "s" : ""}` : "", n.hidden ? `+${n.hidden}` : ""].filter(Boolean).join(" · ");
          s.textContent = st[3] + (extra ? ` · ${extra}` : "");
        }
        n.label.dataset.tone = a.state || "libre";
      } else if (n.kind === "task") {
        const d = n.data || {};
        b.textContent = d.title || n.task;
        s.textContent = d.run?.pulse === "bucle" ? T("en bucle") : d.run?.pulse === "trabado" ? T("sin señales") : T("bloqueada");
        n.label.dataset.tone = "bad";
      } else if (n.kind === "srv") {
        const sv = n.data;
        b.textContent = sv.label;
        s.textContent = sv.ok ? (sv.local ? T("en casa") : T("en internet")) : sv.note || T("sin respuesta");
        n.label.dataset.tone = sv.ok ? "ok" : "bad";
      } else if (n.kind === "svc") {
        const sv = n.data || {};
        b.textContent = sv.label || n.svc;
        s.textContent = sv.ok ? "ok" : T("sin respuesta");
        n.label.dataset.tone = sv.ok ? "ok" : "bad";
      }
    }
  }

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

  /** La consola: números de verdad, la última hora y el equipo entero a un toque. */
  _deck() {
    const m = this.data, k = m.telemetry || {};
    const hour = k.hour || [];
    const now = Math.floor(m.at / 60) % 60, top = Math.max(4, ...hour);
    hour.forEach((v, i) => { this.hour.values[(now - 59 + i + 60) % 60] = v / top; });
    this.hour.now.value = now;
    const cell = (value, label, cls = "") => {
      const c = mk("div", `pv-num ${cls}`);
      c.append(mk("b", "", value), mk("small", "", label));
      return c;
    };
    const five = hour.slice(-5).reduce((a, b) => a + b, 0) / 5;
    const mem = k.machine?.memory?.used, temp = k.machine?.temp;
    const cells = [cell(five >= 10 || !five ? String(Math.round(five)) : five.toLocaleString(LOCALE, { maximumFractionDigits: 1 }), T("pasos/min"), five ? "is-on" : ""),
      cell(k.tokens == null ? "–" : tokens(k.tokens), T("tokens 24 h")), cell(k.done == null ? "–" : String(k.done), T("hechas 24 h"))];
    if (mem != null) cells.push(cell(`${mem}%`, temp != null ? T`memoria · ${temp}°` : T("memoria"), mem >= 92 || temp >= 88 ? "is-bad" : ""));
    const nums = mk("div", "pv-deck__nums");
    nums.append(...cells);

    const graph = mk("div", "pv-deck__hour");
    graph.setAttribute("role", "img");
    graph.setAttribute("aria-label", T`Pasos por minuto en la última hora: ${hour.reduce((a, b) => a + b, 0)} en total`);
    graph.append(...hour.map((v, i) => {
      const b = mk("i", i === 59 ? "is-now" : v ? "" : "is-zero");
      b.style.height = `${v ? 12 + (88 * v) / top : 5}%`;
      return b;
    }));

    const crew = mk("div", "pv-deck__crew");
    const old = this.deck.querySelector(".pv-deck__crew")?.scrollLeft || 0;
    const chip = (go, name, state, tone, color) => {
      const b = mk("button", "pv-crew");
      b.type = "button";
      b.dataset.go = go;
      b.dataset.tone = tone;
      b.style.setProperty("--c", color);
      b.append(mk("i"), mk("b", "", name), mk("small", "", state));
      return b;
    };
    const subs = (m.agents || []).filter((a) => !a.main);
    const order = (a) => (WORKING.includes(a.state) ? 0 : a.state === "esperando" ? 1 : a.state === "bloqueado" ? 2 : 3);
    crew.append(chip("main", mainName(), MAIN_LABELS[this.mainAct] || "", this.mainAct === "idle" ? "libre" : "trabajando", MAIN_COLORS[this.mainAct] || MAIN_COLORS.idle),
      ...[...subs].sort((a, b) => order(a) - order(b)).map((a) => chip(`agent:${a.id}`, a.name ? a.name[0].toUpperCase() + a.name.slice(1) : a.id,
        this._agentState(a)[3] + (a.queued ? ` +${a.queued}` : ""), a.state || "libre", `hsl(${hue(a.id)} 95% 65%)`)));

    this.deck.replaceChildren(nums, graph, this._radio(), crew);
    crew.scrollLeft = old;
    this.deckH = this.deck.offsetHeight;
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

  /** Panel de actividad: se abre con el botón de la cabecera (teléfono y compu) y se recuerda. */
  toggleFeed(show) {
    const open = show ?? this.feed.hidden;
    this.feed.hidden = !open;
    this.root.classList.toggle("pv-feed-open", open);
    this.root.querySelector("#pvFeedBtn")?.classList.toggle("is-on", open);
    try { localStorage.setItem("hmi.pulse.feed", open ? "1" : "0"); } catch { /* sin almacenamiento */ }
    if (open && !this.wide) this.select(null);      // en el teléfono la ficha y la actividad no entran juntas
    this._offset(!this.card.hidden);
  }

  // ------------------------------------------------------------ ficha
  select(id, focus = true) {
    this.selected = id && this.nodes.has(id) ? id : (id && id.startsWith("task:") && this.byTask?.has(id.slice(5)) ? id : null);
    for (const n of this.nodes.values()) { n.label?.classList.toggle("is-sel", n.id === this.selected); n.lw = n.lh = undefined; }
    if (this.selected && !this.wide) this.toggleFeed(false);
    if (this.selected) this._tour(false);
    if (this.selected && this.jumpK != null) this.jumpK = 1;
    if (focus && this.selected && this.nodes.has(this.selected)) this.flyTo(this.nodes.get(this.selected));
    this._card();
  }

  // ------------------------------------------------------------ cámara
  /** Vuela hasta un nodo y lo sigue mientras se mueve; girar alrededor no lo suelta, arrastrar con dos dedos sí. */
  flyTo(node, dist) {
    const k = this.wide ? 1 : 1.55;
    // mirarlo desde afuera (del lado opuesto al centro), así el núcleo no tapa la vista
    // en diagonal (40°) para que el centro quede a un costado y no en fila detrás
    const out = node.kind === "main" ? null : this._v1.set(node.pos.x, 0, node.pos.z).applyAxisAngle(UP, 0.7);
    this.aim = { node, dist: (dist ?? FOCUS_DIST[node.kind] ?? 8) * k, dir: this._view(out && out.lengthSq() > 0.5 ? out : null, node.kind === "main" ? 26 : 30), dirT: 1.6 };
    this._navState();
  }

  /** Dirección de cámara con una elevación dada; sin horizonte propio usa el de la cámara actual. */
  _view(horiz, deg) {
    const h = horiz ? horiz.clone() : this.camera.position.clone().sub(this.controls.target).setY(0);
    if (h.lengthSq() < 1e-4) h.set(0, 0, 1);
    const e = (deg * Math.PI) / 180;
    return h.normalize().multiplyScalar(Math.cos(e)).setY(Math.sin(e)).normalize();
  }

  /** Vista general: todo el equipo en pantalla, centrado. */
  home() {
    this._tour(false);
    this.aim = { at: new Vector3(), dist: this.homeDist || 22, dir: this._view(null, this.wide ? 27 : 38), dirT: 1.6 };
    if (this.selected) this.select(null, false);
    this._navState();
  }

  setLabels(on) {
    this.showLabels = !!on;
    try { localStorage.setItem("hmi.pulse.labels", on ? "1" : "0"); } catch { /* sin almacenamiento */ }
    if (!on) for (const k of this.ticks) k.el.remove();
    if (!on) this.ticks = [];
    this._navState();
  }

  /** ¿Se ve el cartel de este nodo? Con los carteles ocultos: solo el elegido, el seguido y las alertas de tareas. */
  _labelShown(n) {
    return this.showLabels || n.kind === "task" || n.id === this.selected || n === this.aim?.node;
  }

  setSpin(on) {
    this.spin = !!on;
    localStorage.setItem("hmi.pulse.spin", on ? "1" : "0");
    this.controls.autoRotate = this.spin;
    this._navState();
  }

  /** Recorrido: va saltando entre los que trabajan (los que tienen problemas primero). */
  _tour(on) {
    clearTimeout(this.tourTimer);
    this.touring = !!on;
    this.tourLast = on ? this.tourLast : null;
    if (on) {
      if (this.selected) this.select(null, false);
      const next = () => {
        if (!this.touring) return;
        const order = { bucle: 0, trabado: 1, quieto: 2, trabajando: 3, arrancando: 4, esperando: 5 };
        const busy = [...this.nodes.values()].filter((n) => n.kind === "agent" && WORKING.includes(n.data?.state))
          .sort((a, b) => order[a.data.state] - order[b.data.state] || a.id.localeCompare(b.id));
        const list = busy.length ? busy : [this.nodes.get("main")];
        const i = list.findIndex((n) => n.id === this.tourLast);
        const n = list[(i + 1) % list.length];
        this.tourLast = n.id;
        for (const x of this.nodes.values()) x.label?.classList.toggle("is-focus", x === n);
        this.flyTo(n, n.kind === "main" ? 13 : 7.5);
        this.tourTimer = setTimeout(next, busy.length > 1 ? 8000 : 15000);
      };
      next();
    } else for (const x of this.nodes.values()) x.label?.classList.remove("is-focus");
    this._navState();
  }

  _navState() {
    if (!this.nav) return;
    for (const b of this.nav.querySelectorAll("[data-nav]")) {
      const on = b.dataset.nav === "tour" ? this.touring : b.dataset.nav === "spin" ? this.spin : b.dataset.nav === "labels" ? this.showLabels : false;
      b.classList.toggle("is-on", !!on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    }
  }

  _camera(dt) {
    const a = this.aim;
    const c = this.controls;
    if (a) {
      const goal = a.node ? a.node.pos : a.at;
      const before = this._v1.copy(c.target);
      c.target.lerp(goal, Math.min(1, dt * 3));
      this.camera.position.add(this._v2.copy(c.target).sub(before));   // la cámara viaja con el objetivo
      if (a.dir && a.dirT > 0) {
        a.dirT -= dt;
        const off = this._v2.copy(this.camera.position).sub(c.target);
        const len = off.length();
        off.normalize().lerp(a.dir, Math.min(1, dt * 2.5)).normalize().multiplyScalar(len);
        this.camera.position.copy(c.target).add(off);
      }
      if (a.dist) {
        const off = this._v2.copy(this.camera.position).sub(c.target);
        const len = off.length();
        const next = len + (a.dist - len) * Math.min(1, dt * 2.5);
        this.camera.position.copy(c.target).add(off.setLength(next));
        if (Math.abs(next - a.dist) < 0.05) a.dist = null;
      }
      if (!a.node && !a.dist && !(a.dirT > 0) && c.target.distanceTo(goal) < 0.02) { this.aim = null; this._navState(); }
    }
    const set = this._v1.copy(c.target);
    c.update();
    // si el objetivo se movió por el control, fue un arrastre con dos dedos: dejar de seguir
    if (this.aim && this.touching && c.target.distanceToSquared(set) > 1e-6) { this.aim = null; this._tour(false); }
  }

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
      const s = this.nodes.get(id)?.data || {};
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

  // ------------------------------------------------------------ interacción
  _pick(x, y) {
    const r = this.canvas.getBoundingClientRect();
    this.pointer.set(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1);
    this.ray.setFromCamera(this.pointer, this.camera);
    const hits = this.ray.intersectObjects([...this.nodes.values()].map((n) => n.hit), false);
    this.select(hits[0]?.object.userData.node || null);
  }

  /** Con la ficha abierta en el teléfono, el centro del mapa sube para que no quede tapado. */
  _offset(card) {
    const w = this.root.clientWidth, h = this.root.clientHeight;
    if (!w || !h) return;
    this.root.classList.toggle("pv-has-card", !!card);
    const over = card ? this.card : this.feed.hidden ? null : this.feed;             // lo que tapa abajo; arriba, la cabecera
    if (w < 900) this.camera.setViewOffset(w, h, 0, over ? Math.max(0, (over.offsetHeight - 90) / 2) : h * 0.06, w, h);
    else if (this.wide && w >= 900) {
      // centrar en el hueco libre: entre la ficha (izquierda, si está abierta) y la actividad (derecha)
      const left = card ? this.card.offsetLeft + this.card.offsetWidth : 0;
      const right = this.feed.hidden ? w : w - 342;
      this.camera.setViewOffset(w, h, w / 2 - (left + right) / 2, h * (card ? 0.02 : 0.11), w, h);
    } else this.camera.clearViewOffset();
    this.camera.updateProjectionMatrix();
  }

  _resize() {
    const w = this.root.clientWidth, h = this.root.clientHeight;
    if (!w || !h) return;
    this.renderer.setPixelRatio(this.ratio);
    this.renderer.setSize(w, h, false);
    this.glow.setSize(w * this.ratio, h * this.ratio);
    this.stars.material.uniforms.uPx.value = this.ratio;
    this.camera.aspect = w / h;
    // que entre todo a lo ancho: en el teléfono vertical la cámara se aleja
    const reach = this.wide ? (this.RS || 12.5) + 3 : (this.RS || 8.9) + 1.5;
    const hfov = 2 * Math.atan(Math.tan((this.camera.fov * Math.PI) / 360) * this.camera.aspect);
    const dist = Math.max(16, (reach / Math.tan(hfov / 2)) * 1.05);
    this.homeDist = Math.min(80, this.wide ? Math.max(dist, (this.RS || 12.5) * 2.7) : dist);
    if (!this.fitted || this._wasWide !== this.wide) {       // encuadre inicial; después la cámara es tuya
      this.fitted = true;
      const dir = this.camera.position.clone().sub(this.controls.target).normalize();
      this.camera.position.copy(this.controls.target).add(dir.multiplyScalar(this.homeDist));
    }
    this._offset(!this.card.hidden);
    this.feed.hidden = !this.root.classList.contains("pv-feed-open");
    if (this.data && this._wasWide !== this.wide) { this._wasWide = this.wide; this.setData(this.data); }
    this._wasWide = this.wide;
  }

  show(open) {
    this.open = open;
    this.d.send({ type: "pulse_watch", on: open });
    cancelAnimationFrame(this.raf);
    if (!open) return;
    this._resize();
    this.last = performance.now();
    if (!this.arrived && !this.net) { this.arrived = true; if (!reduceMotion()) this._arrive(); }
    const loop = (now) => {
      if (!this.open) return;
      this.raf = requestAnimationFrame(loop);
      if (document.hidden || (this._quiet() && now - this.last < 30)) return;      // sin nada que contar, a media máquina
      this._pace(now - this.last);
      const dt = Math.min(0.05, (now - this.last) / 1000);
      this.real = (now - this.last) / 1000;
      this.last = now;
      this._frame(dt);
    };
    this.raf = requestAnimationFrame(loop);
  }

  /** Llegada (estilo espacial): salto a velocidad luz y el mapa aparece. Solo la primera vez. */
  _arrive() {
    this.jumpK = 0;
    const off = this.camera.position.clone().sub(this.controls.target);
    this.camera.position.copy(this.controls.target).add(off.setLength(Math.min(88, (this.homeDist || 30) * 1.9)));
    this.aim = { at: new Vector3(), dist: this.homeDist || 30, dir: this._view(null, this.wide ? 27 : 38), dirT: 1.6 };
  }

  _quiet() {
    return !this.touching && !this.aim && this.jumpK == null && !this.comets.length && this.mainAct === "idle"
      && !(this.data?.agents || []).some((a) => WORKING.includes(a.state));
  }

  /** Si el dispositivo no llega (30 por segundo está bien: es lo que da un iPhone en ahorro), baja la definición y al final apaga el resplandor. */
  _pace(ms) {
    if (this._quiet() || ms > 400 || this.fixed) { this.slow = 0; return; }
    this.slow = (this.slow || 0) * 0.98 + (ms > 45 ? 1 : 0);
    if (this.slow < 30) return;
    this.slow = 0;
    if (this.ratio > 1.05) { this.ratio = Math.max(1, this.ratio * 0.75); this._resize(); }
    else this.glow.on = false;
  }

  // ------------------------------------------------------------ animación
  _frame(dt) {
    const calm = reduceMotion() ? 0.15 : 1;
    this.t += dt * calm;
    const t = fxClock.value = this.t;
    this.stars.rotation.y += dt * 0.004 * calm;
    const u = this.table.material.uniforms;
    for (const w of u.uWave.value) w.z += dt;
    const busy = this.mainAct !== "idle" && this.mainAct !== "sleeping";
    u.uBusy.value += ((busy ? 1 : 0) - u.uBusy.value) * Math.min(1, dt * 3);
    if (this.jumpK != null) {
      this.jumpK += (this.real || dt) / 1.5;                // tiempo de verdad, aunque dibuje lento
      const k = Math.min(1, this.jumpK);
      this.jump.visible = k < 1;
      this.jump.material.uniforms.uK.value = k;
      this.world.visible = this.table.visible = k > 0.55;
      this.glow.out.uniforms.uJump.value = Math.exp(-Math.pow((k - 0.56) * 11, 2)) * 0.55;
      if (k >= 1) this.jumpK = null;
    }
    for (const n of this.nodes.values()) if (n.kind === "srv") n.want = 0;
    this._frameMain(this.nodes.get("main"), dt, t, calm, busy);
    for (const n of this.nodes.values()) {
      if (n.kind === "agent") this._frameAgent(n, dt, t, calm);
      else if (n.kind === "task") this._frameTask(n, dt, t, calm);
      else if (n.kind === "svc") this._frameSvc(n, dt, t);
    }
    for (const n of this.nodes.values()) if (n.kind === "srv") this._frameServer(n, dt, t, calm);
    for (const l of this.links.values()) {
      const a = this.nodes.get(l.from), b = this.nodes.get(l.to);
      if (!a || !b) continue;
      setLine(l.line, a.pos, b.pos);
      l.line.computeLineDistances();
    }
    this.comets = this.comets.filter((c) => {
      const n = this.nodes.get(c.agent);
      c.u += dt * 0.75;
      if (!n || c.u >= 1) {
        if (n) this._wave(c.home ? this.nodes.get("main").pos : n.pos, c.color);
        this.scene.remove(c.s);
        c.s.material.dispose();
        return false;
      }
      const e = c.u * c.u * (3 - 2 * c.u);
      n.link.curve.getPoint(c.home ? 1 - e : e, c.s.position);
      return true;
    });
    this._camera(dt);
    this.glow.render(this.scene, this.camera);
    this._placeLabels();
    this._placeTicks(dt);
  }

  _frameMain(n, dt, t, calm, busy) {
    const { u, cage, rings } = n.fx, ease = Math.min(1, dt * 3);
    n.act += ((busy ? 1 : this.mainAct === "sleeping" ? 0 : 0.18) - n.act) * ease;
    u.uAct.value = n.act * (1 + 0.12 * Math.sin(t * (busy ? 5 : 1.4)));
    u.uFlow.value += dt * calm * (0.12 + n.act * 0.75);
    u.uColor.value.lerp(n.color, ease);
    cage.material.color?.copy(u.uColor.value);
    this.hour.mesh.material.uniforms.uColor.value.copy(u.uColor.value);
    cage.rotation.y += dt * calm * (0.12 + n.act * 0.7);
    cage.rotation.x += dt * calm * 0.05;
    rings.forEach((r, i) => { r.rotation.z += dt * calm * (0.06 + n.act * 0.5) * (i % 2 ? -1 : 1) * (1 + i * 0.4); });
    const brain = this.nodes.get(this.brainOf?.get("main"));
    n.beam.mesh.visible = !!brain;
    if (brain) this._think(n.beam, n.pos, brain, u.uColor.value, busy ? 1 : 0, 0.05);
  }

  /** Rayo hasta el modelo: ida (lo que le manda) y vuelta (lo que contesta). `k`: cuánto lo está usando. */
  _think(beam, from, brain, color, k, base) {
    const b = beam.u;
    b.uA.value.copy(from);
    b.uB.value.copy(brain.pos).setY(brain.pos.y + 1.4);
    b.uC.value.copy(b.uA.value).add(b.uB.value).multiplyScalar(0.5).setY(Math.max(from.y, b.uB.value.y) + 1.3);
    b.uColor.value.copy(color);
    b.uBase.value = base + k * 0.35;
    b.uFlow.value = k * 0.8;
    b.uBack.value = k;
    b.uS.value = 0.9;
    b.uN.value = 2;
    brain.want = Math.max(brain.want || 0, k);
  }

  _frameAgent(n, dt, t, calm) {
    n.pos.lerp(n.target, Math.min(1, dt * 2));
    const a = n.data || {}, run = this.byTask?.get(a.task)?.run;
    const [fixed, power, hz] = this._agentState(a);
    n.color.lerp(fixed ? this._c1.set(fixed) : n.base, Math.min(1, dt * 3));
    const blink = hz ? 0.7 + 0.3 * Math.sin(t * hz * TAU) : 1;
    const k = power * blink, working = WORKING.includes(a.state), brain = this.nodes.get(this.brainOf?.get(n.id));
    // la nave: apunta a su modelo mientras trabaja; libre, sigue su órbita; con problemas, escorada. El busto mira siempre a quien mira
    const b = n.body.group;
    const v = this.net ? this._v1.copy(n.pos).sub(this.camera.position) : working && brain ? this._v1.copy(brain.pos).sub(n.pos) : this._v1.set(-n.pos.z, 0, n.pos.x);
    const want = Math.atan2(-v.x, -v.z);
    n.turn += Math.atan2(Math.sin(want - n.turn), Math.cos(want - n.turn)) * Math.min(1, dt * (this.net ? 5 : 1.4));
    const roll = { bloqueado: 0.5, trabado: 0.42, bucle: Math.sin(t * 5) * 0.35 }[a.state] ?? Math.sin(t * 0.7 + n.phase) * 0.07;
    const nod = this.net && ["bloqueado", "trabado"].includes(a.state) ? 0.3 : 0;             // cabizbajo
    b.rotation.set(Math.sin(t * 0.9 + n.phase) * 0.04 + nod, n.turn, b.rotation.z + (roll * (this.net ? 0.4 : 1) - b.rotation.z) * Math.min(1, dt * 2.5));
    b.position.y = Math.sin(t * 1.1 + n.phase) * 0.09;
    n.body.hull.material.uniforms.uColor.value.copy(n.color);
    n.body.hull.material.uniforms.uPower.value = 0.25 + 0.75 * k;
    n.body.lines.material.color.copy(n.color);
    n.body.lines.material.opacity = 0.3 + 0.5 * k;
    const f = n.body.fire.uniforms;
    f.uK.value += ((ENGINE[a.state] ?? 0.1) - f.uK.value) * Math.min(1, dt * 2);
    f.uColor.value.copy(n.color);
    n.halo.material.color.copy(n.color).multiplyScalar(0.1 + 0.28 * k);
    n.halo.scale.setScalar(2.4 + 0.8 * k);
    // medidor en la mesa: entero recién que dio señales, vacío cuando se lo cuenta como trabado
    const d = n.dial, stall = this.data?.limits?.stall || 780;
    const idle = run ? run.idle + (performance.now() - this.gotAt) / 1000 : 0;
    const left = a.state === "trabado" ? 0 : run && a.state !== "esperando" ? Math.max(0.02, 1 - idle / stall) : 0;
    d.mesh.position.set(n.pos.x, FLOOR + 0.04, n.pos.z);
    d.u.uFrac.value += (left - d.u.uFrac.value) * Math.min(1, dt * 3);
    d.u.uOn.value += ((working ? 1 : 0.25) - d.u.uOn.value) * Math.min(1, dt * 3);
    d.u.uSel.value += ((this.selected === n.id ? 1 : 0) - d.u.uSel.value) * Math.min(1, dt * 6);
    if (run && !fixed) d.u.uColor.value.set("#39ff88").lerp(this._c1.set("#ffb020"), Math.min(1, idle / 240));
    else d.u.uColor.value.copy(n.color);
    setLine(n.stem, this._v2.set(n.pos.x, FLOOR, n.pos.z), n.pos);
    n.stem.material.color.copy(n.color);
    n.stem.material.opacity = working ? 0.4 : 0.14;
    // rayo con el núcleo
    const c = n.link.curve, l = n.link.u;
    c.v2.copy(n.pos);
    c.v1.copy(n.pos).multiplyScalar(0.5).setY(n.pos.y + 2.4);
    l.uA.value.copy(c.v0);
    l.uB.value.copy(c.v2);
    l.uC.value.copy(c.v1);
    n.kickOut = Math.max(0, n.kickOut - dt * 0.6);
    n.kickIn = Math.max(0, n.kickIn - dt * 0.6);
    const pace = { trabajando: 0.5, arrancando: 0.5, quieto: 0.15, bucle: 0.7 }[a.state] || 0;
    l.uColor.value.copy(n.color);
    l.uBase.value = working ? 0.4 : 0.1;
    l.uFlow.value = pace * 0.5 + n.kickOut * 1.4;
    l.uBack.value = pace + n.kickIn * 1.4;
    l.uS.value = a.state === "bucle" ? 2.2 : 0.7;
    // rayo con su modelo
    n.brain.mesh.visible = !!brain;
    if (brain) this._think(n.brain, n.pos, brain, a.state === "esperando" ? n.color : brain.color, { trabajando: 1, arrancando: 0.5, quieto: 0.3, bucle: 1 }[a.state] || 0,
      a.state === "esperando" ? 0.3 : working ? 0.1 : 0.025);
  }

  _frameServer(n, dt, t, calm) {
    n.pos.lerp(n.target, Math.min(1, dt * 2));
    const bad = !n.data?.ok;
    n.color.lerp(bad ? this._c1.set("#ff2a6d") : n.base, Math.min(1, dt * 3));
    n.use += (n.want - n.use) * Math.min(1, dt * 3);
    n.fx.u.uK.value = n.use * (0.85 + 0.15 * Math.sin(t * 7));
    n.fx.u.uColor.value.copy(n.color);
    n.fx.mat.uniforms.uColor.value.copy(n.color);
    n.fx.mat.uniforms.uPower.value = bad ? 0.5 + 0.4 * Math.sin(t * 4) : 0.4 + 0.6 * n.use;
    n.fx.line.color.copy(n.color);
    n.fx.line.opacity = 0.35 + 0.5 * n.use;
    if (n.fx.local) n.fx.spin.rotation.z += dt * calm * (0.2 + 2.2 * n.use);
    else if (this.net) n.group.rotation.y = Math.atan2(this.camera.position.x - n.pos.x, this.camera.position.z - n.pos.z);      // la nube, de frente
    else n.group.rotation.y = Math.atan2(-n.pos.x, -n.pos.z);              // el portal mira al centro
  }

  _frameTask(n, dt, t, calm) {
    const owner = this.nodes.get(n.owner) || this.nodes.get("main");
    const d = n.data || {};
    const running = d.status === "running" || d.status === "claimed";
    const r = n.owner === "main" ? 3.1 : (running ? 1.5 : 1.75 + (n.slot % 2) * 0.3);
    const speed = running ? 0.9 : 0.18;
    n.phase += dt * speed * calm;
    const ang = n.phase + (n.slot / Math.max(1, n.count)) * TAU;
    n.target.set(owner.pos.x + Math.cos(ang) * r, owner.pos.y + Math.sin(ang * 2) * 0.25 + (running ? 0.15 : -0.2), owner.pos.z + Math.sin(ang) * r);
    n.pos.lerp(n.target, Math.min(1, dt * 4));
    const fixed = d.paused ? "#5d6a85" : TASK_COLORS[d.status];
    const base = fixed ? new Color(fixed) : (owner.kind === "agent" ? owner.base.clone().lerp(new Color(0xffffff), 0.45) : new Color(0xffffff));
    if (d.run?.pulse === "trabado" || d.run?.pulse === "bucle") base.set("#ff2a6d");
    else if (d.run?.pulse === "quieto") base.set("#ffb020");
    else if (d.run?.pulse === "espera") base.set("#4d8dff");
    let k = running ? 1 : d.paused ? 0.3 : d.status === "done" ? Math.max(0.15, 1 - (this.data.at - (d.completed || 0)) / 1800) : 0.55;
    if (running) k *= 0.75 + 0.25 * Math.sin(t * 5 + n.phase);
    n.color.copy(base);
    n.skin.uniforms.uColor.value.copy(base);
    n.skin.uniforms.uPower.value = 0.3 + 0.9 * k;
    n.wire.color.copy(base);
    n.wire.opacity = 0.3 + 0.7 * k;
    n.glow.material.color.copy(base).multiplyScalar(k * 0.7);
    n.glow.scale.setScalar(running ? 1.1 : 0.6);
    n.core.scale.setScalar(running ? 1.25 : 0.8);
    if (this.net) n.core.quaternion.copy(this.camera.quaternion);          // la tarjeta, siempre legible
    else n.core.rotation.y += dt * (running ? 3 : 0.6) * calm;
    setLine(n.tether, owner.pos, n.pos);
    n.tether.material.color.copy(base);
    n.tether.material.opacity = running ? 0.5 : 0.1;
  }

  _frameSvc(n, dt, t) {
    n.pos.lerp(n.target, Math.min(1, dt * 2));
    const bad = !n.data?.ok, on = n.svc === "opencode" && (this.data?.tasks || []).some((x) => x.run?.opencode);
    const k = bad ? 0.6 + 0.4 * Math.sin(t * 4) : on ? 1 : 0.35;
    n.skin.uniforms.uColor.value.copy(n.color);
    n.skin.uniforms.uPower.value = k;
    n.wire.color.copy(n.color);
    n.wire.opacity = 0.25 + 0.6 * k;
    n.glow.material.color.copy(n.color).multiplyScalar(k * 0.5);
    n.core.rotation.y += dt * (on ? 2 : 0.5);
  }

  _placeTicks(dt) {
    if (!this.ticks.length) return;
    const w = this.root.clientWidth, h = this.root.clientHeight;
    const v = new Vector3();
    const rank = new Map();
    for (let i = this.ticks.length - 1; i >= 0; i--) {     // el más nuevo abajo, los anteriores se apilan arriba
      const k = this.ticks[i];
      k.rank = rank.get(k.node) || 0;
      rank.set(k.node, k.rank + 1);
    }
    this.ticks = this.ticks.filter((k) => {
      k.t += dt;
      const life = k.t / 4;
      if (life >= 1 || !this.nodes.has(k.node.id)) { k.el.remove(); return false; }
      v.copy(k.node.pos).project(this.camera);
      const off = v.z > 1 || Math.abs(v.x) > 1.2 || Math.abs(v.y) > 1.2;
      k.el.hidden = off;
      if (off) return true;
      const x = ((v.x + 1) / 2) * w, y = ((1 - v.y) / 2) * h - 26 - k.rank * 21 - life * 14;
      k.el.style.transform = `translate(${x}px, ${y}px) translate(-50%, -100%)`;
      k.el.style.opacity = String(life < 0.1 ? life * 10 : 1 - Math.max(0, life - 0.6) / 0.4);
      return true;
    });
  }

  /** Mira de puntería sobre lo elegido (o lo que se está siguiendo). */
  _aimAt(w, h, up) {
    const n = this.nodes.get(this.selected) || (this.touring ? this.aim?.node : null);
    this.reticle.hidden = !n || !this.world.visible;
    if (!n) return;
    const size = { main: 2.3, agent: 1.5, srv: 1.6, svc: 0.8, task: 0.6 }[n.kind];
    const c = this._v1.copy(n.pos);
    if (n.kind === "srv") c.y += 1;
    const e = this._v2.copy(c).addScaledVector(up, size).project(this.camera);
    c.project(this.camera);
    if (c.z > 1) { this.reticle.hidden = true; return; }
    const r = Math.max(16, (Math.hypot(e.x - c.x, 0) * w + Math.abs(e.y - c.y) * h) / 2);
    this.reticle.style.transform = `translate(${((c.x + 1) / 2) * w}px, ${((1 - c.y) / 2) * h}px)`;
    this.reticle.style.setProperty("--r", `${r}px`);
    if (this.reticle.dataset.on !== n.id) { this.reticle.dataset.on = n.id; this.reticle.classList.remove("is-lock"); void this.reticle.offsetWidth; this.reticle.classList.add("is-lock"); }
  }

  _placeLabels() {
    const w = this.root.clientWidth, h = this.root.clientHeight;
    const v = new Vector3(), e = new Vector3();
    const up = new Vector3(0, 1, 0).applyQuaternion(this.camera.quaternion);   // "abajo" en pantalla, mire de donde mire
    const placed = [];
    for (const n of this.nodes.values()) {
      if (!n.label) continue;
      const r = n.kind === "main" ? 2 : n.kind === "agent" ? (this.net ? 1.1 : 0.75) : n.kind === "srv" ? 0.2 : 0.4;
      v.copy(n.pos).project(this.camera);
      e.copy(n.pos).addScaledVector(up, -r).project(this.camera);
      const off = v.z > 1 || v.x < -1.2 || v.x > 1.2 || v.y < -1.2 || v.y > 1.2 || !this.world.visible || (n.kind === "svc" && n.data?.ok && !(this._labelShown(n) && (this.wide || n.id === this.selected)));
      n.label.hidden = off;
      if (off) continue;
      // teléfono: de lejos, cartel corto (nombre y estado); de cerca o elegido, también la tarea y el paso
      const brief = !this.wide && n.kind === "agent" && n.id !== this.selected && n !== this.aim?.node
        && this.camera.position.distanceTo(n.pos) > 14;
      if (n.label.classList.contains("is-brief") !== brief) { n.label.classList.toggle("is-brief", brief); n.lw = n.lh = undefined; }
      const mini = n.kind !== "task" && !this._labelShown(n);        // sin carteles: solo el nombre
      if (n.label.classList.contains("is-mini") !== mini) { n.label.classList.toggle("is-mini", mini); n.lw = n.lh = undefined; }
      n.lw ??= n.label.offsetWidth || 90;
      n.lh ??= n.label.offsetHeight || 30;
      placed.push({ n, x: ((v.x + 1) / 2) * w, y: ((1 - e.y) / 2) * h + 4, z: v.z });
    }
    this._aimAt(w, h, up);
    // Si dos etiquetas se pisan, la de atrás baja hasta que no se pisen (las de adelante mandan).
    // el elegido o el que se está siguiendo manda; después, los de adelante
    const lead = (p) => (p.n.id === this.selected || p.n === this.aim?.node ? 0 : 1);
    placed.sort((a, b) => lead(a) - lead(b) || a.z - b.z);
    const boxes = [];
    const floor = h - (this.wide || this.root.classList.contains("pv-has-card") ? 0 : this.deckH || 0);
    for (const p of placed) {
      const half = p.n.lw / 2;
      for (let tries = 0; tries < 6; tries++) {
        const hit = boxes.find((b) => Math.abs(b.x - p.x) < (b.half + half) && p.y < b.y + b.h && p.y + p.n.lh > b.y);
        if (!hit) break;
        p.y = hit.y + hit.h + 2;
      }
      if (p.y + p.n.lh > floor + 14) { p.n.label.hidden = true; continue; }        // no entra: no tapa la consola
      boxes.push({ x: p.x, y: p.y, h: p.n.lh, half });
      p.n.label.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, 0)`;
      p.n.label.style.zIndex = String(Math.round((1 - p.z) * 1000));
    }
  }
}

const gems = new Map();
function gem(r) {
  if (!gems.has(r)) { const solid = new OctahedronGeometry(r, 0); gems.set(r, { solid, lines: new EdgesGeometry(solid) }); }
  return gems.get(r);
}

function setLine(line, a, b) {
  const p = line.geometry.attributes.position;
  p.setXYZ(0, a.x, a.y, a.z);
  p.setXYZ(1, b.x, b.y, b.z);
  p.needsUpdate = true;
  line.frustumCulled = false;
}

function plural(n, word) { return `${n} ${word}${n === 1 ? "" : "s"}`; }

function rank(t) {
  return { running: 0, claimed: 0, blocked: 1, review: 2, ready: 3, todo: 3, triage: 4, scheduled: 4, done: 5 }[t.status] ?? 6;
}
