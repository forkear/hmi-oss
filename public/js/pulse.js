// Panel "Estado": el sistema como un mapa espacial (Three.js, servido localmente).
// Centro: el agente principal (núcleo con anillos que giran más rápido cuando piensa o trabaja).
// En órbita: cada subagente, unido al centro por un enlace por donde viajan "paquetes" mientras trabaja.
// Alrededor de cada agente orbitan sus tareas (la que trabaja, brillante; las en cola, chicas).
// Anillo exterior (pantallas anchas): los servicios (Hermes, modelos, memoria, voz, OpenCode).
// Hermes es el motor del agente principal (se une al centro); los subagentes programan con OpenCode:
// cada uno tiene un hilo tenue hasta OpenCode que se enciende mientras OpenCode trabaja en su tarea.
// Cada tarea en curso tiene un pulso: ok · quieto · trabado · bucle (ver hmi/pulse.py). Tocar un nodo
// abre su ficha con lo que está haciendo, hace cuánto, si su proceso vive, y acciones.
// Se carga recién al abrir el panel (import dinámico desde main.js).

import { T, LOCALE } from "./i18n.js";
import {
  WebGLRenderer, Scene, PerspectiveCamera, Group, Mesh, MeshBasicMaterial, IcosahedronGeometry, OctahedronGeometry,
  SphereGeometry, TorusGeometry, RingGeometry, BoxGeometry, BufferGeometry, Float32BufferAttribute, Points,
  PointsMaterial, Line, LineBasicMaterial, LineDashedMaterial, LineLoop, Sprite, SpriteMaterial, CanvasTexture,
  Color, Vector3, Vector2, Raycaster, QuadraticBezierCurve3, AdditiveBlending, FogExp2, DoubleSide,
} from "/vendor/three/three.module.js";
import { OrbitControls } from "/vendor/three/OrbitControls.js";
import { mainName } from "./names.js";

const UP = new Vector3(0, 1, 0);
const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const TAU = Math.PI * 2;

const MAIN_COLORS = { idle: "#00f0ff", listening: "#39ff88", thinking: "#fcee0a", working: "#ff9b3d", speaking: "#b48cff", sleeping: "#4b5873" };
const MAIN_LABELS = { idle: T("en espera"), listening: T("escuchando"), thinking: T("pensando"), working: T("usando herramientas"), speaking: T("hablando"), sleeping: T("dormida") };
const STATE = {           // estado del agente → [color fijo o null (usa su tono), brillo, parpadeo Hz, texto]
  libre: [null, 0.35, 0, T("libre")],
  arrancando: [null, 0.75, 0.6, T("arrancando")],
  trabajando: [null, 1, 0.9, T("trabajando")],
  quieto: ["#ffb020", 0.8, 0.35, T("quieto")],
  trabado: ["#ff2a6d", 1, 1.2, T("trabado")],
  bucle: ["#ff2a6d", 1.1, 3, T("en bucle")],
  bloqueado: ["#ff5050", 0.55, 0, T("bloqueado")],
};
const TASK_COLORS = { running: null, claimed: null, ready: "#4d8dff", todo: "#4d8dff", triage: "#ff2a6d", scheduled: "#4d8dff",
  blocked: "#ff2a6d", review: "#fcee0a", done: "#39ff88" };
const TASK_LABELS = { running: T("trabajando"), claimed: T("tomada"), ready: T("lista"), todo: T("en cola"), triage: T("por definir (se trabó dos veces)"),
  scheduled: T("programada"), blocked: T("bloqueada"), review: T("a revisar"), done: T("terminada") };
const PULSE_TEXT = { ok: T("avanza"), quieto: T("quieto"), trabado: T("trabado"), bucle: T("en bucle") };
const TOOL_VERBS = {       // herramienta de Hermes → qué está haciendo, en criollo
  terminal: T("terminal"), read_file: T("lee"), write_file: T("escribe"), patch: T("edita"), search_files: T("busca"),
  execute_code: T("ejecuta código"), browser_exec: T("navegador"), web_search: T("busca en la web"), web_extract: T("lee una página"),
  skill_view: T("consulta una habilidad"), kanban_show: T("mira la tarea"), kanban_list: T("mira el tablero"),
  kanban_create: T("crea una tarea"), kanban_complete: T("termina la tarea"), kanban_block: T("pide ayuda"),
  kanban_unblock: T("desbloquea"), kanban_comment: T("comenta"), kanban_heartbeat: T("avisa que sigue"),
  lancedb_recall: T("recuerda"), lancedb_remember: T("guarda un recuerdo"), lancedb_forget: T("olvida algo"), delegate_task: T("delega"),
};
const verb = (tool) => TOOL_VERBS[tool] || (tool || "").replace(/_/g, " ");
const FOCUS_DIST = { main: 15, agent: 8.5, task: 5.5, svc: 7 };   // a qué distancia vuela la cámara al elegir un nodo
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
    this.d = deps;               // { send, openTask(id, live), stopTask(id, reason), talkTo(id) }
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
    this.waves = [];
    this.packets = [];
    this.selected = null;
    this.mainAct = "idle";
    this.seenEvents = null;
    this.t = 0;
    this._v1 = new Vector3();
    this._v2 = new Vector3();
    this._setup();
  }

  // ------------------------------------------------------------ escena
  _setup() {
    const renderer = new WebGLRenderer({ canvas: this.canvas, antialias: true, alpha: true, powerPreference: "low-power" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer = renderer;
    this.scene = new Scene();
    this.scene.fog = new FogExp2(0x05060b, 0.018);
    this.camera = new PerspectiveCamera(50, 1, 0.1, 400);
    this.camera.position.set(0, 9, 22);
    const controls = new OrbitControls(this.camera, this.canvas);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = true;               // dos dedos (o clic derecho) mueven el mapa
    controls.screenSpacePanning = true;
    controls.minDistance = 3;
    controls.maxDistance = 90;
    controls.maxPolarAngle = Math.PI * 0.62;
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
    this._stars();
    this._radar();
    this.packetGeo = new BufferGeometry();
    this.packetGeo.setAttribute("position", new Float32BufferAttribute(new Float32Array(3 * 256), 3));
    this.packetGeo.setAttribute("color", new Float32BufferAttribute(new Float32Array(3 * 256), 3));
    this.packetGeo.setDrawRange(0, 0);
    this.packetPts = new Points(this.packetGeo, new PointsMaterial({ size: 0.55, map: this.glowTex, vertexColors: true,
      transparent: true, depthWrite: false, blending: AdditiveBlending }));
    this.scene.add(this.packetPts);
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

  _stars() {
    const n = 1400, pos = new Float32Array(n * 3), col = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const r = 60 + Math.random() * 120, th = Math.random() * TAU, ph = Math.acos(2 * Math.random() - 1);
      pos.set([r * Math.sin(ph) * Math.cos(th), r * Math.cos(ph) * 0.6, r * Math.sin(ph) * Math.sin(th)], i * 3);
      const c = new Color().setHSL(0.5 + Math.random() * 0.35, 0.6, 0.55 + Math.random() * 0.35);
      col.set([c.r, c.g, c.b], i * 3);
    }
    const g = new BufferGeometry();
    g.setAttribute("position", new Float32BufferAttribute(pos, 3));
    g.setAttribute("color", new Float32BufferAttribute(col, 3));
    this.stars = new Points(g, new PointsMaterial({ size: 0.9, map: this.glowTex, vertexColors: true, transparent: true,
      opacity: 0.7, depthWrite: false, blending: AdditiveBlending, fog: false }));
    this.scene.add(this.stars);
  }

  _radar() {
    const grid = new Group();
    grid.position.y = -2.4;
    const mat = new LineBasicMaterial({ color: 0x00f0ff, transparent: true, opacity: 0.09, blending: AdditiveBlending, depthWrite: false });
    for (const r of [3, 6, 9, 12, 15]) {
      const pts = [];
      for (let i = 0; i < 96; i++) pts.push(new Vector3(Math.cos(i / 96 * TAU) * r, 0, Math.sin(i / 96 * TAU) * r));
      grid.add(new LineLoop(new BufferGeometry().setFromPoints(pts), mat));
    }
    for (let i = 0; i < 12; i++) {
      const a = i / 12 * TAU;
      grid.add(new Line(new BufferGeometry().setFromPoints([new Vector3(Math.cos(a) * 3, 0, Math.sin(a) * 3),
        new Vector3(Math.cos(a) * 15, 0, Math.sin(a) * 15)]), mat));
    }
    const sweep = new Mesh(new RingGeometry(0.4, 15, 48, 1, 0, 0.55),
      new MeshBasicMaterial({ color: 0x00f0ff, transparent: true, opacity: 0.035, side: DoubleSide, blending: AdditiveBlending, depthWrite: false }));
    sweep.rotation.x = -Math.PI / 2;
    grid.add(sweep);
    this.sweep = sweep;
    this.scene.add(grid);
  }

  _glow(color, scale) {
    const s = new Sprite(new SpriteMaterial({ map: this.glowTex, color, transparent: true, depthWrite: false, blending: AdditiveBlending }));
    s.scale.setScalar(scale);
    return s;
  }

  _hit(radius) {
    return new Mesh(new SphereGeometry(radius, 10, 8), new MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false }));
  }

  _label(id, cls) {
    const l = mk("button", `pv-label ${cls}`);
    l.type = "button";
    l.dataset.node = id;
    l.append(mk("b"), mk("small"), mk("span", "pv-label__task"), mk("span", "pv-label__step"));
    this.labels.append(l);
    return l;
  }

  _makeMain() {
    const g = new Group();
    const color = new Color(MAIN_COLORS.idle);
    const core = new Mesh(new IcosahedronGeometry(1.15, 1), new MeshBasicMaterial({ color, wireframe: true, transparent: true,
      opacity: 0.85, blending: AdditiveBlending, depthWrite: false }));
    const inner = new Mesh(new SphereGeometry(0.5, 20, 14), new MeshBasicMaterial({ color: 0xffffff }));
    const rings = [1.9, 2.4, 2.95].map((r, i) => {
      const m = new Mesh(new TorusGeometry(r, 0.018 + i * 0.004, 6, 120), new MeshBasicMaterial({ color, transparent: true,
        opacity: 0.55 - i * 0.12, blending: AdditiveBlending, depthWrite: false }));
      m.rotation.set(Math.PI / 2 + (i - 1) * 0.5, i * 0.7, 0);
      g.add(m);
      return m;
    });
    const glow = this._glow(color, 4.4);
    const hit = this._hit(2.2);
    g.add(core, inner, glow, hit);
    this.world.add(g);
    const node = { id: "main", kind: "main", group: g, core, inner, rings, glow, hit, color, target: new Vector3(), pos: g.position,
      label: this._label("main", "pv-label--main"), spin: 0.4 };
    hit.userData.node = "main";
    this.nodes.set("main", node);
  }

  _makeAgent(a) {
    const g = new Group();
    const base = agentColor(a.id);
    const core = new Mesh(new OctahedronGeometry(0.62, 0), new MeshBasicMaterial({ color: base.clone(), wireframe: true, transparent: true,
      opacity: 0.9, blending: AdditiveBlending, depthWrite: false }));
    const inner = new Mesh(new SphereGeometry(0.24, 14, 10), new MeshBasicMaterial({ color: 0xffffff }));
    const ring = new Mesh(new TorusGeometry(1.05, 0.015, 6, 80), new MeshBasicMaterial({ color: base.clone(), transparent: true,
      opacity: 0.0, blending: AdditiveBlending, depthWrite: false }));
    ring.rotation.x = Math.PI / 2;
    const warn = new Mesh(new RingGeometry(1.25, 1.35, 6), new MeshBasicMaterial({ color: 0xff2a6d, transparent: true,
      opacity: 0, side: DoubleSide, blending: AdditiveBlending, depthWrite: false }));
    const glow = this._glow(base.clone(), 3.6);
    const hit = this._hit(1.2);
    g.add(core, inner, ring, warn, glow, hit);
    this.world.add(g);
    const id = `agent:${a.id}`;
    hit.userData.node = id;
    const node = { id, kind: "agent", agent: a.id, group: g, core, inner, ring, warn, glow, hit, base, color: base.clone(),
      target: new Vector3(), pos: g.position, label: this._label(id, "pv-label--agent") };
    // enlace curvo desde el centro
    const line = new Line(new BufferGeometry().setFromPoints(new Array(41).fill(0).map(() => new Vector3())),
      new LineBasicMaterial({ color: base.clone(), transparent: true, opacity: 0.25, blending: AdditiveBlending, depthWrite: false }));
    this.world.add(line);
    node.link = { line, curve: new QuadraticBezierCurve3(new Vector3(), new Vector3(), new Vector3()) };
    // hilo hasta OpenCode (su motor)
    node.oc = new Line(new BufferGeometry().setFromPoints([new Vector3(), new Vector3()]),
      new LineDashedMaterial({ color: 0x39ff88, dashSize: 0.22, gapSize: 0.16, transparent: true, opacity: 0,
        blending: AdditiveBlending, depthWrite: false }));
    this.world.add(node.oc);
    this.nodes.set(id, node);
    return node;
  }

  _makeTask(t) {
    const g = new Group();
    const core = new Mesh(new OctahedronGeometry(0.26, 0), new MeshBasicMaterial({ color: 0xffffff, transparent: true,
      opacity: 0.95, blending: AdditiveBlending, depthWrite: false }));
    const glow = this._glow(new Color(0xffffff), 1.4);
    const hit = this._hit(0.55);
    g.add(core, glow, hit);
    this.world.add(g);
    const id = `task:${t.id}`;
    const tether = new Line(new BufferGeometry().setFromPoints([new Vector3(), new Vector3()]),
      new LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.25, blending: AdditiveBlending, depthWrite: false }));
    this.world.add(tether);
    const node = { id, kind: "task", task: t.id, group: g, core, glow, hit, tether, color: new Color(0xffffff), target: new Vector3(),
      pos: g.position, phase: Math.random() * TAU, label: null };
    hit.userData.node = id;
    this.nodes.set(id, node);
    return node;
  }

  _makeService(s) {
    const g = new Group();
    const core = new Mesh(new BoxGeometry(0.42, 0.42, 0.42), new MeshBasicMaterial({ color: 0x39ff88, wireframe: true, transparent: true,
      opacity: 0.9, blending: AdditiveBlending, depthWrite: false }));
    const glow = this._glow(new Color(0x39ff88), 1.1);
    const hit = this._hit(0.7);
    g.add(core, glow, hit);
    this.world.add(g);
    const id = `svc:${s.id}`;
    hit.userData.node = id;
    const line = new Line(new BufferGeometry().setFromPoints([new Vector3(), new Vector3()]),
      new LineBasicMaterial({ color: 0x00f0ff, transparent: true, opacity: 0.07, blending: AdditiveBlending, depthWrite: false }));
    this.world.add(line);
    const node = { id, kind: "svc", svc: s.id, group: g, core, glow, hit, line, color: new Color(0x39ff88), target: new Vector3(),
      pos: g.position, label: this._label(id, "pv-label--svc") };
    this.nodes.set(id, node);
    return node;
  }

  _drop(id) {
    const n = this.nodes.get(id);
    if (!n) return;
    for (const o of [n.group, n.link?.line, n.tether, n.line, n.oc]) {
      if (!o) continue;
      this.world.remove(o);
      o.traverse?.((x) => { x.geometry?.dispose(); x.material?.dispose(); });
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
    this.byTask = new Map((m.tasks || []).map((t) => [t.id, t]));
    this.byAgent = new Map((m.agents || []).map((a) => [a.id, a]));
    const wide = this.wide;
    // agentes (sin el principal: es el centro)
    const subs = (m.agents || []).filter((a) => !a.main);
    const want = new Set(["main"]);
    const R = wide ? 7.5 : 5.2;
    subs.forEach((a, i) => {
      const id = `agent:${a.id}`;
      want.add(id);
      const n = this.nodes.get(id) || this._makeAgent(a);
      const ang = -Math.PI / 2 + (i / Math.max(1, subs.length)) * TAU;
      n.target.set(Math.cos(ang) * R, Math.sin(i * 1.7) * 0.6, Math.sin(ang) * R);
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
    // servicios: anillo exterior (en el teléfono, más cerca)
    const svcs = m.services || [];
    const RS = wide ? 13 : 8.6;
    svcs.forEach((s, i) => {
      const id = `svc:${s.id}`;
      want.add(id);
      const n = this.nodes.get(id) || this._makeService(s);
      const ang = (i / svcs.length) * TAU + 0.3;
      n.target.set(Math.cos(ang) * RS, -2.2, Math.sin(ang) * RS);
      if (!n.placed) { n.pos.copy(n.target); n.placed = true; }
      n.data = s;
      n.color.set(s.ok ? "#39ff88" : "#ff2a6d");
    });
    for (const id of [...this.nodes.keys()]) if (!want.has(id)) this._drop(id);
    this._flowLinks(m.links || []);
    this._events(m.events || []);
    this._newSteps(first);
    this._labels(true);
    this._strip();
    this._feed();
    this._sub();
    if (this.selected) this._card();
    if (first) this._resize();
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
      else if (e.kind === "completed") { this._wave(at.pos, "#39ff88"); if (agent) this._burst(agent, "#39ff88", true); }
      else if (e.kind === "created" || e.kind === "claimed") { if (agent) this._burst(agent, "#00f0ff", false); }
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

  _wave(pos, color) {
    if (reduceMotion()) return;
    const m = new Mesh(new RingGeometry(0.85, 1, 64), new MeshBasicMaterial({ color, transparent: true, opacity: 0.9,
      side: DoubleSide, blending: AdditiveBlending, depthWrite: false }));
    m.position.copy(pos);
    this.scene.add(m);
    this.waves.push({ m, t: 0 });
  }

  _burst(agent, color, inward) {
    for (let i = 0; i < 6; i++) this.packets.push({ agent: agent.id, u: -i * 0.07, speed: 0.9, inward, color: new Color(color), once: true });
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
          const lim = this.data?.limits || {};
          s.textContent = r.loop ? (r.loop.period > 1 ? T`en círculo · ${r.loop.times}/${lim.cycle_stop ?? 5} vueltas` : T`en bucle · ${r.loop.times}/${lim.loop_stop ?? 8} repeticiones`)
            : r.alive === false ? T("trabado · proceso caído")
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
        s.textContent = d.run?.pulse === "bucle" ? T("en bucle") : d.run?.pulse === "trabado" ? T("trabada") : T("bloqueada");
        n.label.dataset.tone = "bad";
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
    if (count("quieto")) chip("pv-chip--warn", T`◐ ${count("quieto")} quieto${count("quieto") > 1 ? "s" : ""}`);
    const bad = count("trabado") + count("bucle");
    if (bad) chip("pv-chip--bad", T`▲ ${bad} trabad${bad > 1 ? "as" : "a"}`);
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
    for (const n of this.nodes.values()) n.label?.classList.toggle("is-sel", n.id === this.selected);
    if (this.selected && !this.wide) this.toggleFeed(false);
    if (this.selected) this._tour(false);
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
    this.aim = { node, dist: (dist ?? FOCUS_DIST[node.kind] ?? 8) * k, dir: this._view(out && out.lengthSq() > 0.5 ? out : null, node.kind === "main" ? 22 : 30), dirT: 1.6 };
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
    this.aim = { at: new Vector3(), dist: this.homeDist || 22, dir: this._view(null, 22), dirT: 1.6 };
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
        const order = { bucle: 0, trabado: 1, quieto: 2, trabajando: 3, arrancando: 4 };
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
      const lim = this.data.limits || {};
      if (r.loop?.period > 1) row(T("Repite"), T`en círculo, ${r.loop.times} vueltas (aviso a las ${lim.cycle_warn ?? 3}, se detiene a las ${lim.cycle_stop ?? 5}): ${r.loop.args}`, "is-bucle");
      else if (r.loop) row(T("Repite"), T`${r.loop.times} veces (aviso a las ${lim.loop_warn ?? 5}, se detiene a las ${lim.loop_stop ?? 8}): ${r.loop.tool} · ${r.loop.args}`, "is-bucle");
      if (r.loop?.done) row(T("Ojo"), T("OpenCode ya había terminado: si se detiene, vuelve a la cola para cerrarla"));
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
      if (this.data.main?.talking_to && this.data.main.talking_to !== "default") row(T("En el chat"), T`estás hablando con ${this.data.main.talking_to}`);
      row(T("Modelo"), me?.model);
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
      row(T("Modelo"), a.model);
      if (t) {
        act(T("Ver en vivo"), "pv-btn--main", () => this.d.openTask(t.id, true));
        this._stopBtn(act, t.id, title);
      }
      act(T("Hablarle"), "", () => this.d.talkTo(a.id));
    } else if (id.startsWith("task:")) {
      const t = this.byTask.get(id.slice(5)) || {};
      title = t.title || id.slice(5);
      const who = this.byAgent.get(t.agent)?.name || t.agent || T("sin asignar");
      sub = `${who}${t.project ? ` · ${t.project}` : ""} · ${t.id}`;
      tone = t.run?.pulse || t.status;
      row(T("Estado"), t.paused ? T("en pausa (no se ejecuta hasta reanudarla)") : TASK_LABELS[t.status] || t.status, t.status === "blocked" || t.status === "triage" ? "is-trabado" : "");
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
    if (card && w < 900) this.camera.setViewOffset(w, h, 0, h * 0.2, w, h);
    else if (this.wide && w >= 900) {
      // centrar en el hueco libre: entre la ficha (izquierda, si está abierta) y la actividad (derecha)
      const left = card ? this.card.offsetLeft + this.card.offsetWidth : 0;
      const right = this.feed.hidden ? w : w - 342;
      this.camera.setViewOffset(w, h, w / 2 - (left + right) / 2, 0, w, h);
    } else this.camera.clearViewOffset();
    this.camera.updateProjectionMatrix();
  }

  _resize() {
    const w = this.root.clientWidth, h = this.root.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    // que entre todo a lo ancho: en el teléfono vertical la cámara se aleja
    const reach = this.wide ? 17.5 : 9.2;
    const hfov = 2 * Math.atan(Math.tan((this.camera.fov * Math.PI) / 360) * this.camera.aspect);
    const dist = Math.max(16, (reach / Math.tan(hfov / 2)) * 1.05);
    this.homeDist = dist;
    if (!this.fitted || this._wasWide !== this.wide) {       // encuadre inicial; después la cámara es tuya
      this.fitted = true;
      const dir = this.camera.position.clone().sub(this.controls.target).normalize();
      this.camera.position.copy(this.controls.target).add(dir.multiplyScalar(dist));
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
    const loop = (now) => {
      if (!this.open) return;
      this.raf = requestAnimationFrame(loop);
      if (document.hidden) return;
      const dt = Math.min(0.05, (now - this.last) / 1000);
      this.last = now;
      this._frame(dt);
    };
    this.raf = requestAnimationFrame(loop);
  }

  // ------------------------------------------------------------ animación
  _frame(dt) {
    const calm = reduceMotion() ? 0.15 : 1;
    this.t += dt;
    const t = this.t;
    this.sweep.rotation.z -= dt * 0.6 * calm;
    this.stars.rotation.y += dt * 0.004 * calm;
    const main = this.nodes.get("main");
    const busy = this.mainAct !== "idle" && this.mainAct !== "sleeping";
    main.spin += ((busy ? 2.6 : 0.4) - main.spin) * Math.min(1, dt * 2);
    main.core.rotation.y += dt * main.spin * 0.6 * calm;
    main.core.rotation.x += dt * 0.15 * calm;
    main.rings.forEach((r, i) => { r.rotation.z += dt * main.spin * (i % 2 ? -1 : 1) * (0.5 + i * 0.3) * calm; });
    const mc = main.color;
    for (const m of [main.core.material, ...main.rings.map((r) => r.material)]) m.color.lerp(mc, Math.min(1, dt * 4));
    main.glow.material.color.lerp(mc, Math.min(1, dt * 4));
    const breathe = 1 + Math.sin(t * (busy ? 4 : 1.3)) * (busy ? 0.12 : 0.05);
    main.glow.scale.setScalar(4.4 * breathe);
    main.inner.scale.setScalar(breathe);

    for (const n of this.nodes.values()) {
      if (n.kind === "agent") this._frameAgent(n, dt, t, calm);
      else if (n.kind === "task") this._frameTask(n, dt, t, calm);
      else if (n.kind === "svc") this._frameSvc(n, dt, t, main);
    }
    for (const l of this.links.values()) {
      const a = this.nodes.get(l.from), b = this.nodes.get(l.to);
      if (!a || !b) continue;
      const p = l.line.geometry.attributes.position;
      p.setXYZ(0, a.pos.x, a.pos.y, a.pos.z);
      p.setXYZ(1, b.pos.x, b.pos.y, b.pos.z);
      p.needsUpdate = true;
      l.line.computeLineDistances();
    }
    this._framePackets(dt, calm);
    this.waves = this.waves.filter((w) => {
      w.t += dt;
      const k = w.t / 1.4;
      w.m.scale.setScalar(1 + k * 4);
      w.m.material.opacity = 0.9 * (1 - k);
      w.m.lookAt(this.camera.position);
      if (k >= 1) { this.scene.remove(w.m); w.m.geometry.dispose(); w.m.material.dispose(); return false; }
      return true;
    });
    this._camera(dt);
    this.renderer.render(this.scene, this.camera);
    this._placeLabels();
    this._placeTicks(dt);
  }

  _frameAgent(n, dt, t, calm) {
    n.pos.lerp(n.target, Math.min(1, dt * 2));
    const a = n.data || {};
    const [fixed, power, hz] = this._agentState(a);
    const target = fixed ? new Color(fixed) : n.base;
    n.color.lerp(target, Math.min(1, dt * 3));
    const blink = hz ? 0.65 + 0.35 * Math.sin(t * hz * TAU) : 1;
    const k = power * blink;
    n.core.material.color.copy(n.color).multiplyScalar(0.5 + 0.7 * k);
    n.glow.material.color.copy(n.color).multiplyScalar(k);
    n.glow.scale.setScalar(1.7 + 1.1 * k);
    const working = ["trabajando", "arrancando", "quieto", "trabado", "bucle"].includes(a.state);
    n.core.rotation.y += dt * (working ? 1.8 : 0.35) * calm;
    n.ring.material.opacity += ((working ? 0.6 : 0) - n.ring.material.opacity) * Math.min(1, dt * 3);
    n.ring.material.color.copy(n.color);
    n.ring.rotation.z += dt * (a.state === "bucle" ? 6 : 1.2) * calm;
    const warnOn = a.state === "bucle" || a.state === "trabado";
    n.warn.material.opacity = warnOn ? 0.35 + 0.35 * Math.sin(t * (a.state === "bucle" ? 9 : 3)) : 0;
    n.warn.lookAt(this.camera.position);
    n.warn.rotation.z = t * 0.8 * calm;
    // enlace al centro: arco que sube
    const c = n.link.curve;
    c.v0.set(0, 0, 0);
    c.v2.copy(n.pos);
    c.v1.copy(n.pos).multiplyScalar(0.5).setY(n.pos.y + 2.6);
    const pts = c.getPoints(40);
    const p = n.link.line.geometry.attributes.position;
    pts.forEach((v, i) => p.setXYZ(i, v.x, v.y, v.z));
    p.needsUpdate = true;
    n.link.line.material.color.copy(n.color);
    n.link.line.material.opacity = working ? 0.55 + 0.2 * blink : 0.16;
    // hilo a OpenCode: tenue siempre, encendido mientras OpenCode trabaja en su tarea
    const oc = this.nodes.get("svc:opencode");
    n.oc.visible = !!oc;
    if (oc) {
      const busy = !!this.byTask?.get(a.task)?.run?.opencode;
      const op = n.oc.geometry.attributes.position;
      op.setXYZ(0, n.pos.x, n.pos.y, n.pos.z);
      op.setXYZ(1, oc.pos.x, oc.pos.y, oc.pos.z);
      op.needsUpdate = true;
      n.oc.computeLineDistances();
      n.oc.material.color.copy(oc.color);
      n.oc.material.opacity = busy ? 0.45 + 0.25 * Math.sin(t * 4) : 0.06;
    }
    // paquetes constantes mientras trabaja (más rápido si avanza; ninguno si está trabado)
    const flow = { trabajando: [3, 0.45], arrancando: [2, 0.3], quieto: [1, 0.12], bucle: [4, 0.9] }[a.state];
    n.flow = flow || null;
  }

  _frameTask(n, dt, t, calm) {
    const owner = this.nodes.get(n.owner) || this.nodes.get("main");
    const d = n.data || {};
    const running = d.status === "running" || d.status === "claimed";
    const r = n.owner === "main" ? 3.6 : (running ? 1.55 : 1.95 + (n.slot % 2) * 0.35);
    const speed = running ? 0.9 : 0.18;
    n.phase += dt * speed * calm;
    const ang = n.phase + (n.slot / Math.max(1, n.count)) * TAU;
    n.target.set(owner.pos.x + Math.cos(ang) * r, owner.pos.y + Math.sin(ang * 2) * 0.25 + (running ? 0.15 : -0.2), owner.pos.z + Math.sin(ang) * r);
    n.pos.lerp(n.target, Math.min(1, dt * 4));
    const fixed = d.paused ? "#5d6a85" : TASK_COLORS[d.status];
    const base = fixed ? new Color(fixed) : (owner.kind === "agent" ? owner.base.clone().lerp(new Color(0xffffff), 0.45) : new Color(0xffffff));
    if (d.run?.pulse === "trabado" || d.run?.pulse === "bucle") base.set("#ff2a6d");
    else if (d.run?.pulse === "quieto") base.set("#ffb020");
    let k = running ? 1 : d.paused ? 0.3 : d.status === "done" ? Math.max(0.15, 1 - (this.data.at - (d.completed || 0)) / 1800) : 0.55;
    if (running) k *= 0.75 + 0.25 * Math.sin(t * 5 + n.phase);
    n.color.copy(base);
    n.core.material.color.copy(base).multiplyScalar(0.6 + 0.6 * k);
    n.glow.material.color.copy(base).multiplyScalar(k);
    n.glow.scale.setScalar(running ? 1.35 : 0.85);
    n.core.scale.setScalar(running ? 1.25 : 0.8);
    n.core.rotation.y += dt * (running ? 3 : 0.6) * calm;
    const p = n.tether.geometry.attributes.position;
    p.setXYZ(0, owner.pos.x, owner.pos.y, owner.pos.z);
    p.setXYZ(1, n.pos.x, n.pos.y, n.pos.z);
    p.needsUpdate = true;
    n.tether.material.color.copy(base);
    n.tether.material.opacity = running ? 0.5 : 0.1;
  }

  _frameSvc(n, dt, t, main) {
    n.pos.lerp(n.target, Math.min(1, dt * 2));
    const bad = !n.data?.ok;
    const k = bad ? 0.6 + 0.4 * Math.sin(t * 4) : 0.7;
    n.core.material.color.copy(n.color).multiplyScalar(k + 0.2);
    n.glow.material.color.copy(n.color).multiplyScalar(k);
    n.core.rotation.x += dt * 0.4;
    n.core.rotation.y += dt * 0.6;
    const p = n.line.geometry.attributes.position;
    p.setXYZ(0, main.pos.x, main.pos.y - 0.4, main.pos.z);
    p.setXYZ(1, n.pos.x, n.pos.y, n.pos.z);
    p.needsUpdate = true;
    n.line.material.color.copy(n.color);
    // OpenCode no cuelga del centro: se une a los subagentes (ver _frameAgent)
    n.line.material.opacity = n.svc === "opencode" ? 0 : bad ? 0.25 : 0.06;
  }

  _framePackets(dt, calm) {
    // paquetes continuos por agente que trabaja
    for (const n of this.nodes.values()) {
      if (n.kind !== "agent") continue;
      const want = n.flow ? n.flow[0] : 0;
      const have = this.packets.filter((p) => p.agent === n.id && !p.once);
      for (let i = have.length; i < want; i++) this.packets.push({ agent: n.id, u: i / want, speed: n.flow[1], inward: i % 3 === 2 });
      for (const p of have.slice(want)) p.dead = true;
      for (const p of have) if (n.flow) p.speed = n.flow[1];
    }
    const pos = this.packetGeo.attributes.position, col = this.packetGeo.attributes.color;
    let i = 0;
    const v = new Vector3();
    this.packets = this.packets.filter((p) => {
      const n = this.nodes.get(p.agent);
      if (!n || p.dead) return false;
      p.u += dt * p.speed * calm;
      if (p.u > 1) { if (p.once) return false; p.u -= 1; }
      if (p.u < 0 || i >= 256) return true;
      n.link.curve.getPoint(p.inward ? 1 - p.u : p.u, v);
      pos.setXYZ(i, v.x, v.y, v.z);
      const c = p.color || n.color;
      const fade = Math.sin(p.u * Math.PI);
      col.setXYZ(i, c.r * fade * 1.4, c.g * fade * 1.4, c.b * fade * 1.4);
      i++;
      return true;
    });
    this.packetGeo.setDrawRange(0, i);
    pos.needsUpdate = true;
    col.needsUpdate = true;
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

  _placeLabels() {
    const w = this.root.clientWidth, h = this.root.clientHeight;
    const v = new Vector3(), e = new Vector3();
    const up = new Vector3(0, 1, 0).applyQuaternion(this.camera.quaternion);   // "abajo" en pantalla, mire de donde mire
    const placed = [];
    for (const n of this.nodes.values()) {
      if (!n.label) continue;
      const r = n.kind === "main" ? 1.6 : n.kind === "agent" ? 0.95 : 0.4;
      v.copy(n.pos).project(this.camera);
      e.copy(n.pos).addScaledVector(up, -r).project(this.camera);
      const off = v.z > 1 || v.x < -1.2 || v.x > 1.2 || v.y < -1.2 || v.y > 1.2 || !this._labelShown(n);
      n.label.hidden = off;
      if (off) continue;
      // teléfono: de lejos, cartel corto (nombre y estado); de cerca o elegido, también la tarea y el paso
      const brief = !this.wide && n.kind === "agent" && n.id !== this.selected && n !== this.aim?.node
        && this.camera.position.distanceTo(n.pos) > 14;
      if (n.label.classList.contains("is-brief") !== brief) { n.label.classList.toggle("is-brief", brief); n.lw = n.lh = undefined; }
      n.lw ??= n.label.offsetWidth || 90;
      n.lh ??= n.label.offsetHeight || 30;
      placed.push({ n, x: ((v.x + 1) / 2) * w, y: ((1 - e.y) / 2) * h + 4, z: v.z });
    }
    // Si dos etiquetas se pisan, la de atrás baja hasta que no se pisen (las de adelante mandan).
    // el elegido o el que se está siguiendo manda; después, los de adelante
    const lead = (p) => (p.n.id === this.selected || p.n === this.aim?.node ? 0 : 1);
    placed.sort((a, b) => lead(a) - lead(b) || a.z - b.z);
    const boxes = [];
    for (const p of placed) {
      const half = p.n.lw / 2;
      for (let tries = 0; tries < 6; tries++) {
        const hit = boxes.find((b) => Math.abs(b.x - p.x) < (b.half + half) && p.y < b.y + b.h && p.y + p.n.lh > b.y);
        if (!hit) break;
        p.y = hit.y + hit.h + 2;
      }
      boxes.push({ x: p.x, y: p.y, h: p.n.lh, half });
      p.n.label.style.transform = `translate(${p.x}px, ${p.y}px) translate(-50%, 0)`;
      p.n.label.style.zIndex = String(Math.round((1 - p.z) * 1000));
    }
  }
}

function plural(n, word) { return `${n} ${word}${n === 1 ? "" : "s"}`; }

function rank(t) {
  return { running: 0, claimed: 0, blocked: 1, review: 2, ready: 3, todo: 3, triage: 4, scheduled: 4, done: 5 }[t.status] ?? 6;
}
