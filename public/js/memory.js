// Panel "Memoria": la memoria de Hermes como una constelación 3D (Three.js, servido localmente).
// Núcleo (MEMORY.md / USER.md) en dorado; recuerdos de LanceDB coloreados por categoría.
// Cerca = parecido en significado. Tocar un nodo muestra el recuerdo; la búsqueda ilumina lo
// que el agente principal encontraría, y cuando ella usa lancedb_recall en una charla se encienden en vivo.
// Se carga recién al abrir el panel (import dinámico desde main.js).

import {
  WebGLRenderer, Scene, PerspectiveCamera, BufferGeometry, Float32BufferAttribute, Points, ShaderMaterial,
  LineSegments, LineBasicMaterial, Color, Vector3, Raycaster, Vector2, AdditiveBlending, FogExp2,
} from "/vendor/three/three.module.js";
import { OrbitControls } from "/vendor/three/OrbitControls.js";
import { mainName } from "./names.js";
import { can } from "./perms.js";

const CORE = { memory: "#e3be6a", user: "#f6dc96" };
const PALETTE = ["#00f0ff", "#ff2a6d", "#fcee0a", "#39ff88", "#b48cff", "#ff9b3d", "#4d8dff", "#ff7aa2", "#8cfbff"];
const RADIUS = 10;                 // radio de la constelación (unidades de escena)
const GROUP_NAMES = { get memory() { return `Núcleo · ${mainName()}`; }, user: "Núcleo · Usuario" };

const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const VERT = `
attribute float size;
attribute float hl;
attribute float phase;
attribute vec3 color;
uniform float time;
uniform float scale;
varying vec3 vColor;
varying float vHl;
void main() {
  vColor = color;
  vHl = hl;
  vec4 mv = modelViewMatrix * vec4(position, 1.0);
  float breathe = 1.0 + 0.08 * sin(time * 1.3 + phase);
  gl_PointSize = size * breathe * (1.0 + 2.0 * hl) * scale / -mv.z;
  gl_Position = projectionMatrix * mv;
}`;

const FRAG = `
varying vec3 vColor;
varying float vHl;
uniform float dim;
void main() {
  vec2 p = gl_PointCoord - 0.5;
  float r = length(p) * 2.0;
  if (r > 1.0) discard;
  float core = smoothstep(0.38, 0.0, r);
  float glow = pow(1.0 - r, 2.2);
  vec3 c = mix(vColor, vec3(1.0), core * (0.55 + 0.45 * vHl));
  float a = (core + glow * 0.75) * mix(dim, 1.0, clamp(vHl, 0.0, 1.0));
  gl_FragColor = vec4(c * (0.7 + 1.3 * vHl), a);
}`;

export class MemoryView {
  /** @param {HTMLElement} root  el contenedor #memview (ya existe en index.html) */
  constructor(root, { send, onStart }) {
    this.root = root;
    this.send = send;
    this.onStart = onStart;     // "Conversar sobre esto": la app abre la conversación nueva
    this.canvas = root.querySelector("#memCanvas");
    this.labels = root.querySelector("#memLabels");
    this.card = root.querySelector("#memCard");
    this.legend = root.querySelector("#memLegend");
    this.stats = root.querySelector("#memStats");
    this.banner = root.querySelector("#memBanner");
    this.input = root.querySelector("#memSearch");
    this.graph = null;
    this.nodes = [];
    this.hl = null;            // brillo por nodo (0..1), se desvanece solo
    this.hlTarget = null;      // a qué brillo tiende cada nodo (búsqueda fija; recuerdo en vivo decae)
    this.selected = -1;
    this.open = false;
    this.focusGroup = null;
    this.searchTimer = 0;
    this.recallTimer = 0;
    this._setup();
  }

  _setup() {
    const renderer = new WebGLRenderer({ canvas: this.canvas, antialias: true, alpha: true, powerPreference: "low-power" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer = renderer;
    this.scene = new Scene();
    this.scene.fog = new FogExp2(0x05060b, 0.028);
    this.camera = new PerspectiveCamera(55, 1, 0.1, 200);
    this.camera.position.set(0, 4, 26);
    const controls = new OrbitControls(this.camera, this.canvas);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = false;
    controls.minDistance = 6;
    controls.maxDistance = 60;
    controls.autoRotate = !reduceMotion();
    controls.autoRotateSpeed = 0.45;
    this.controls = controls;
    controls.addEventListener("start", () => { controls.autoRotate = false; clearTimeout(this.spinTimer); });
    controls.addEventListener("end", () => {
      clearTimeout(this.spinTimer);
      if (!reduceMotion()) this.spinTimer = setTimeout(() => { controls.autoRotate = this.selected < 0; }, 6000);
    });

    this.uniforms = { time: { value: 0 }, scale: { value: 300 }, dim: { value: 1 } };
    this.pointsMat = new ShaderMaterial({
      uniforms: this.uniforms, vertexShader: VERT, fragmentShader: FRAG,
      transparent: true, depthWrite: false, blending: AdditiveBlending,
    });
    this.linesMat = new LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.55,
      blending: AdditiveBlending, depthWrite: false });
    this._dust();

    this.ray = new Raycaster();
    this.pointer = new Vector2();
    let down = null;
    this.canvas.addEventListener("pointerdown", (e) => { down = { x: e.clientX, y: e.clientY, t: performance.now() }; });
    this.canvas.addEventListener("pointerup", (e) => {
      if (!down) return;
      const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y);
      down = null;
      if (moved < 8) this._pick(e.clientX, e.clientY);
    });

    this.input.addEventListener("input", () => {
      clearTimeout(this.searchTimer);
      const q = this.input.value.trim();
      if (!q) { this.clearSearch(); return; }
      this.searchTimer = setTimeout(() => this.send({ type: "memory_search", q }), 380);
    });
    this.root.querySelector("#memSearchForm").addEventListener("submit", (e) => {
      e.preventDefault();
      clearTimeout(this.searchTimer);
      const q = this.input.value.trim();
      if (q) this.send({ type: "memory_search", q });
      this.input.blur();
    });
    this.card.querySelector("#memCardClose").addEventListener("click", () => this.select(-1));
    this._setupForget();
    this.card.querySelector("#memCardTalk").addEventListener("click", () => {
      const node = this.nodes[this.selected];
      if (node) this.onStart?.(node);
    });

    this.resizeObs = new ResizeObserver(() => this._resize());
    this.resizeObs.observe(this.root);
    document.addEventListener("visibilitychange", () => this._loop(this.open && !document.hidden));
  }

  // ------------------------------------------------------------ olvidar y papelera

  _setupForget() {
    const $ = (id) => this.root.querySelector(id);
    this.forgetBox = $("#memForgetBox");
    $("#memCardForget").addEventListener("click", () => {
      const node = this.nodes[this.selected];
      if (!node) return;
      this.forgetId = node.id;
      this.traces = [];
      $("#memForgetText").textContent = node.kind === "core"
        ? `¿Olvidar esta entrada de ${node.group === "user" ? "USER.md" : "MEMORY.md"}? ${mainName()} la tiene siempre presente; deja de saberla desde la próxima conversación.`
        : "¿Olvidar este recuerdo de la memoria larga?";
      $("#memTracesWrap").hidden = true;
      $("#memTracesList").replaceChildren(Object.assign(document.createElement("li"), { textContent: "Buscando dónde más aparece…" }));
      $("#memCardForget").hidden = true;
      this.forgetBox.hidden = false;
      $("#memForgetYes").disabled = true;
      this.send({ type: "memory_traces", id: node.id });
      requestAnimationFrame(() => this.forgetBox.scrollIntoView({ block: "nearest", behavior: "smooth" }));
    });
    $("#memForgetNo").addEventListener("click", () => this._closeForget());
    $("#memForgetYes").addEventListener("click", () => {
      if (!this.forgetId) return;
      $("#memForgetYes").disabled = true;
      $("#memForgetYes").textContent = "Olvidando…";
      const traces = $("#memTracesChk").checked ? (this.traces || []).map((t) => t.id) : [];
      this.send({ type: "memory_forget", id: this.forgetId, traces });
    });
    $("#memUndoBtn").addEventListener("click", () => {
      if (this.undoId) this.send({ type: "memory_restore", id: this.undoId });
      this._hideUndo();
    });
    $("#memTrashBtn").addEventListener("click", () => { this.select(-1); $("#memTrash").hidden = false; });
    $("#memTrashClose").addEventListener("click", () => { $("#memTrash").hidden = true; });
  }

  _closeForget() {
    const $ = (id) => this.root.querySelector(id);
    this.forgetBox.hidden = true;
    $("#memCardForget").hidden = false;
    $("#memForgetYes").textContent = "Sí, olvidar";
    $("#memForgetYes").disabled = false;
    this.forgetId = null;
  }

  /** Dónde más aparece el recuerdo (fragmentos de charlas en LanceDB), para borrarlos también. */
  setTraces(id, items) {
    if (id !== this.forgetId) return;
    const $ = (s) => this.root.querySelector(s);
    this.traces = items;
    $("#memForgetYes").disabled = false;
    const list = $("#memTracesList");
    if (!items.length) {
      list.replaceChildren(Object.assign(document.createElement("li"), { textContent: "No aparece en otras charlas guardadas." }));
      return;
    }
    $("#memTracesWrap").hidden = false;
    $("#memTracesLabel").textContent = `Borrar también ${items.length} ${items.length === 1 ? "fragmento" : "fragmentos"} de charlas donde aparece`;
    list.replaceChildren(...items.map((t) => {
      const li = document.createElement("li");
      li.append(Object.assign(document.createElement("b"), { textContent: t.role === "user" ? "Vos: " : `${mainName()}: ` }), t.text);
      return li;
    }));
  }

  forgotten(m) {
    if (m.error && !m.trash) {
      this._banner(`⚠ ${m.error}`, 7000);
      const yes = this.root.querySelector("#memForgetYes");
      yes.disabled = false;
      yes.textContent = "Sí, olvidar";
      return;
    }
    this._closeForget();
    this.select(-1);
    this.input.value = "";          // lo buscado ya no está: que la búsqueda no tape los avisos
    this.clearSearch();
    this.undoId = m.trash;
    const extra = m.turns ? ` y ${m.turns} ${m.turns === 1 ? "fragmento" : "fragmentos"} de charlas` : "";
    this.root.querySelector("#memUndoText").textContent = `Olvidado: «${m.label}»${extra}`;
    this.root.querySelector("#memUndo").hidden = false;
    clearTimeout(this.undoTimer);
    this.undoTimer = setTimeout(() => this._hideUndo(), 15000);
    if (m.error) this._banner(`⚠ ${m.error}`, 8000);
    this.send({ type: "memory_trash" });
  }

  _hideUndo() {
    clearTimeout(this.undoTimer);
    this.root.querySelector("#memUndo").hidden = true;
    this.undoId = null;
  }

  restored(m) {
    this._banner(m.error ? `⚠ ${m.error}` : `↺ Restaurado: «${m.label}»`, 5000);
  }

  setTrash(items) {
    const $ = (s) => this.root.querySelector(s);
    const btn = $("#memTrashBtn");
    btn.hidden = !items.length || !can("memory_trash");
    btn.textContent = String(items.length);
    btn.setAttribute("aria-label", `Papelera: ${items.length} ${items.length === 1 ? "elemento" : "elementos"}`);
    btn.title = btn.getAttribute("aria-label");
    const list = $("#memTrashList");
    if (!items.length) {
      $("#memTrash").hidden = true;
      list.replaceChildren();
      return;
    }
    list.replaceChildren(...items.map((it) => {
      const li = document.createElement("li");
      const when = new Date(it.ts * 1000).toLocaleString("es-AR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
      const where = it.type === "rows" ? "LanceDB" : it.group === "user" ? "USER.md" : "MEMORY.md";
      const info = document.createElement("div");
      info.append(Object.assign(document.createElement("span"), { textContent: it.label || "(sin texto)" }),
        Object.assign(document.createElement("small"), { textContent: `${where} · ${when}${it.turns ? ` · +${it.turns} fragmentos` : ""}` }));
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = "Restaurar";
      b.addEventListener("click", () => { b.disabled = true; this.send({ type: "memory_restore", id: it.id }); });
      li.append(info, b);
      return li;
    }));
  }

  /** Polvo de estrellas de fondo, para dar profundidad. */
  _dust() {
    const n = 500, pos = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const r = 30 + Math.random() * 50, a = Math.random() * Math.PI * 2, b = Math.acos(2 * Math.random() - 1);
      pos.set([r * Math.sin(b) * Math.cos(a), r * Math.cos(b), r * Math.sin(b) * Math.sin(a)], i * 3);
    }
    const g = new BufferGeometry();
    g.setAttribute("position", new Float32BufferAttribute(pos, 3));
    g.setAttribute("color", new Float32BufferAttribute(new Float32Array(n * 3).fill(0.35), 3));
    g.setAttribute("size", new Float32BufferAttribute(new Float32Array(n).fill(0.9), 1));
    g.setAttribute("hl", new Float32BufferAttribute(new Float32Array(n), 1));
    g.setAttribute("phase", new Float32BufferAttribute(Float32Array.from({ length: n }, () => Math.random() * 6.3), 1));
    const mat = new ShaderMaterial({ uniforms: { time: this.uniforms.time, scale: this.uniforms.scale, dim: { value: 0.5 } },
      vertexShader: VERT, fragmentShader: FRAG, transparent: true, depthWrite: false, blending: AdditiveBlending });
    this.scene.add(new Points(g, mat));
  }

  show(open) {
    this.open = open;
    this.root.hidden = !open;
    if (open) {
      this._resize();
      this.send({ type: "memory_graph" });
      this.send({ type: "memory_trash" });
    } else {
      this.input.blur();
    }
    this._loop(open && !document.hidden);
  }

  _loop(on) {
    if (on === this.looping) return;
    this.looping = on;
    if (!on) { this.renderer.setAnimationLoop(null); return; }
    let last = performance.now();
    this.renderer.setAnimationLoop((now) => {
      const dt = Math.min((now - last) / 1000, 0.1);
      last = now;
      this.uniforms.time.value = now / 1000;
      this._fade(dt);
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
      this._placeLabels();
    });
  }

  _resize() {
    const w = this.root.clientWidth, h = this.root.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    // En vertical se aleja un poco para que entre todo el ancho.
    this.camera.fov = w < h ? 68 : 55;
    this._frame();
    this.uniforms.scale.value = h * this.renderer.getPixelRatio() * 0.55;
  }

  /** En el teléfono la tarjeta tapa la mitad de abajo: el centro de la vista sube mientras está abierta. */
  _frame() {
    const w = this.root.clientWidth, h = this.root.clientHeight;
    if (!w || !h) return;
    if (this.selected < 0) this.camera.clearViewOffset();
    else if (w < 900) this.camera.setViewOffset(w, h, 0, h * 0.2, w, h);      // tarjeta abajo
    else this.camera.setViewOffset(w, h, 200, 0, w, h);                       // tarjeta a la derecha
    this.camera.updateProjectionMatrix();
  }

  // ------------------------------------------------------------ datos

  setGraph(g) {
    if (g.error) {
      this.stats.textContent = "No pude leer la memoria";
      this._banner(`⚠ ${g.error}`, 0);
      return;
    }
    const keepSel = this.selected >= 0 ? this.nodes[this.selected]?.id : null;
    this.graph = g;
    this.nodes = g.nodes;
    const groups = [...new Set(g.nodes.filter((n) => n.kind === "fact").map((n) => n.group))].sort();
    this.colors = { ...CORE };
    groups.forEach((gr, i) => { this.colors[gr] = PALETTE[i % PALETTE.length]; });
    this._buildScene();
    this._legend(groups);
    const turns = g.turns ? ` · ${g.turns} turnos` : "";
    this.stats.textContent = `${g.core} en el núcleo · ${g.facts} recuerdos${turns}`.replace(" en el núcleo", turns ? " núcleo" : " en el núcleo");
    if (g.notice) this._banner(`⚠ ${g.notice}`, 8000);
    if (g.truncated) this._banner(`Se muestran los ${g.facts} recuerdos más nuevos (hay ${g.truncated} más).`, 6000);
    const idx = keepSel ? this.nodes.findIndex((n) => n.id === keepSel) : -1;
    this.select(idx, false);
    if (this.input.value.trim()) this.send({ type: "memory_search", q: this.input.value.trim() });
    // El agente principal recordó algo mientras el grafo no estaba (panel cerrado o cargando): mostrarlo ahora.
    const pending = this.pendingRecall;
    this.pendingRecall = null;
    if (pending && performance.now() - pending.t < 90_000) this.recall(pending.ids, pending.query);
  }

  _buildScene() {
    for (const o of [this.points, this.lines]) if (o) { this.scene.remove(o); o.geometry.dispose(); }
    this.labels.replaceChildren();          // las etiquetas van por índice: con otro grafo, de cero
    this.litIds = [];
    const n = this.nodes.length;
    const pos = new Float32Array(n * 3), col = new Float32Array(n * 3), size = new Float32Array(n), phase = new Float32Array(n);
    const c = new Color();
    this.nodes.forEach((node, i) => {
      const [x, y, z] = node.pos;
      pos.set([x * RADIUS, y * RADIUS, z * RADIUS], i * 3);
      c.set(this.colors[node.group] || "#8796b0");
      col.set([c.r, c.g, c.b], i * 3);
      size[i] = node.kind === "core" ? 2.6 : 2.2;
      phase[i] = (i * 2.399) % 6.283;
    });
    this.baseColors = col.slice();
    this.hl = new Float32Array(n);
    this.hlTarget = new Float32Array(n);
    const g = new BufferGeometry();
    g.setAttribute("position", new Float32BufferAttribute(pos, 3));
    g.setAttribute("color", new Float32BufferAttribute(col, 3));
    g.setAttribute("size", new Float32BufferAttribute(size, 1));
    g.setAttribute("hl", new Float32BufferAttribute(this.hl, 1));
    g.setAttribute("phase", new Float32BufferAttribute(phase, 1));
    this.hl = g.attributes.hl.array;     // Float32BufferAttribute copia el arreglo: usar el suyo
    this.points = new Points(g, this.pointsMat);
    this.scene.add(this.points);

    const edges = this.graph.edges;
    const lp = new Float32Array(edges.length * 6), lc = new Float32Array(edges.length * 6);
    edges.forEach(([a, b], k) => {
      lp.set(pos.subarray(a * 3, a * 3 + 3), k * 6);
      lp.set(pos.subarray(b * 3, b * 3 + 3), k * 6 + 3);
    });
    const lg = new BufferGeometry();
    lg.setAttribute("position", new Float32BufferAttribute(lp, 3));
    lg.setAttribute("color", new Float32BufferAttribute(lc, 3));
    this.lines = new LineSegments(lg, this.linesMat);
    this.scene.add(this.lines);
    this._paintEdges();
    this.ray.params.Points.threshold = 0.9;
  }

  /** Aristas: tenues, más brillantes si unen nodos iluminados o el seleccionado. */
  _paintEdges() {
    if (!this.lines) return;
    const lc = this.lines.geometry.attributes.color;
    const base = this.baseColors;
    this.graph.edges.forEach(([a, b, w], k) => {
      const lit = Math.max(Math.min(this.hl[a], this.hl[b]), (a === this.selected || b === this.selected) ? 0.9 : 0);
      const strength = (0.08 + 0.25 * Math.max(0, (w - 0.45) / 0.4)) * (this.anyLit ? 0.35 : 1) + lit * 0.9;
      for (const [node, off] of [[a, 0], [b, 3]]) {
        lc.array[k * 6 + off] = base[node * 3] * strength;
        lc.array[k * 6 + off + 1] = base[node * 3 + 1] * strength;
        lc.array[k * 6 + off + 2] = base[node * 3 + 2] * strength;
      }
    });
    lc.needsUpdate = true;
  }

  _fade(dt) {
    if (!this.hl) return;
    let changed = false, any = false;
    for (let i = 0; i < this.hl.length; i++) {
      const target = this.hlTarget[i];
      const v = this.hl[i] + (target - this.hl[i]) * Math.min(1, dt * 5);
      if (Math.abs(v - this.hl[i]) > 1e-3) { this.hl[i] = v; changed = true; }
      else this.hl[i] = target;
      if (target > 0.05) any = true;
    }
    // El recuerdo en vivo se apaga solo con el tiempo.
    if (this.liveUntil && performance.now() > this.liveUntil) {
      this.liveUntil = 0;
      if (!this.input.value.trim()) this.hlTarget.fill(0);
    }
    this.uniforms.dim.value += ((any ? 0.2 : 1) - this.uniforms.dim.value) * Math.min(1, dt * 4);
    if (changed || any !== this.anyLit) {
      this.anyLit = any;
      this.points.geometry.attributes.hl.needsUpdate = true;
      this._paintEdges();
    }
  }

  // ------------------------------------------------------------ iluminar

  /** Resultado de una búsqueda: brillo proporcional a la similitud. */
  setHits(q, hits, error) {
    if (q !== this.input.value.trim()) return;      // llegó tarde: ya escribió otra cosa
    if (error) { this._banner(`⚠ ${error}`, 5000); return; }
    this.liveUntil = 0;
    this._light(hits.map((h) => [h.id, h.score]));
    this._banner(hits.length ? `${hits.length} ${hits.length === 1 ? "recuerdo parecido" : "recuerdos parecidos"} a «${q}»`
      : `Nada parecido a «${q}»`, 4000);
  }

  clearSearch() {
    this.liveUntil = 0;
    this.focusGroup = null;
    this.legend.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", "false"));
    if (this.hlTarget) this.hlTarget.fill(0);
    this.litIds = [];
  }

  /** El agente principal acaba de usar lancedb_recall: se encienden los recuerdos que consultó. */
  recall(ids, query) {
    if (!this.open || !this.graph) { this.pendingRecall = { ids, query, t: performance.now() }; return; }
    this.input.value = "";
    const n = ids.length;
    // El primero es lo que más le sirvió; el resto, cada vez más tenue.
    this._light(ids.map((id, i) => [id, i === 0 ? 1 : Math.max(0.25, 0.7 - (0.45 * i) / Math.max(n, 1))]), true);
    this.liveUntil = performance.now() + 12000;
    this._banner(`✦ ${mainName()} recordó${query ? ` «${query}»` : ""}`, 6000);
  }

  _light(pairs, live = false) {
    if (!this.hlTarget) return;
    const scores = pairs.map(([, s]) => s);
    const top = Math.max(...scores, 0), low = Math.min(...scores, top);
    this.hlTarget.fill(0);
    this.litIds = [];
    for (const [id, s] of pairs) {
      const i = this.nodes.findIndex((n) => n.id === id);
      if (i < 0) continue;
      this.hlTarget[i] = live ? s : 0.45 + 0.55 * (top > low ? (s - low) / (top - low) : 1);
      if (live) this.hl[i] = 1.6;                      // destello inicial
      this.litIds.push(i);
    }
  }

  // ------------------------------------------------------------ selección

  _pick(x, y) {
    if (!this.points) return;
    const r = this.canvas.getBoundingClientRect();
    this.pointer.set(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1);
    this.ray.setFromCamera(this.pointer, this.camera);
    const hit = this.ray.intersectObject(this.points)
      .sort((a, b) => a.distanceToRay - b.distanceToRay || a.distance - b.distance)[0];
    this.select(hit ? hit.index : -1);
  }

  select(i, fly = true) {
    if (i !== this.selected && this.forgetBox && !this.forgetBox.hidden) this._closeForget();
    this.selected = i;
    this._paintEdges();
    this._frame();
    if (i < 0) {
      this.card.hidden = true;
      if (!reduceMotion()) this.controls.autoRotate = true;
      return;
    }
    const node = this.nodes[i];
    this.controls.autoRotate = false;
    this.card.hidden = false;
    this.card.style.setProperty("--node", this.colors[node.group] || "#8796b0");
    this.card.querySelector("#memCardGroup").textContent = GROUP_NAMES[node.group] || node.group;
    this.card.querySelector("#memCardText").textContent = node.text;
    const meta = [];
    if (node.kind === "core") meta.push(node.group === "user" ? "USER.md · siempre cargado" : "MEMORY.md · siempre cargado");
    else {
      meta.push("LanceDB");
      if (node.created) meta.push(new Date(node.created).toLocaleDateString("es-AR", { day: "numeric", month: "short", year: "numeric" }));
      if (node.source) meta.push(node.source === "remember" ? "guardado a propósito" : node.source === "extraction" ? "extraído de una charla" : node.source);
    }
    this.card.querySelector("#memCardMeta").textContent = meta.join(" · ");
    const tags = this.card.querySelector("#memCardTags");
    tags.replaceChildren(...(node.tags || []).map((t) => Object.assign(document.createElement("span"), { textContent: t })));
    const near = this.graph.edges.filter(([a, b]) => a === i || b === i)
      .map(([a, b, w]) => [a === i ? b : a, w]).sort((x, y) => y[1] - x[1]).slice(0, 4);
    const list = this.card.querySelector("#memCardNear");
    list.replaceChildren(...near.map(([j, w]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.style.setProperty("--node", this.colors[this.nodes[j].group] || "#8796b0");
      b.textContent = this.nodes[j].label;
      b.title = `Parecido ${Math.round(w * 100)}%`;
      b.addEventListener("click", () => this.select(j));
      return b;
    }));
    list.parentElement.hidden = !near.length;
    if (fly) this._flyTo(i);
  }

  /** Lleva la cámara suavemente hacia el nodo, sin perder la orientación. */
  _flyTo(i) {
    const p = new Vector3(...this.nodes[i].pos).multiplyScalar(RADIUS);
    const from = this.controls.target.clone(), to = p;
    const camFrom = this.camera.position.clone();
    const dir = camFrom.clone().sub(from).normalize();
    const dist = Math.min(camFrom.distanceTo(from), 18);
    const camTo = to.clone().add(dir.multiplyScalar(dist));
    const t0 = performance.now(), dur = reduceMotion() ? 1 : 700;
    const step = () => {
      const k = Math.min(1, (performance.now() - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      this.controls.target.lerpVectors(from, to, e);
      this.camera.position.lerpVectors(camFrom, camTo, e);
      if (k < 1) requestAnimationFrame(step);
    };
    step();
  }

  // ------------------------------------------------------------ etiquetas y leyenda

  /** Etiquetas HTML solo para lo seleccionado e iluminado (no satura la pantalla). */
  _placeLabels() {
    if (!this.points) return;
    const show = new Set(this.litIds || []);
    if (this.selected >= 0) show.add(this.selected);
    const w = this.root.clientWidth, h = this.root.clientHeight;
    const pos = this.points.geometry.attributes.position.array;
    const v = new Vector3();
    const keep = new Set();
    const placed = [];
    for (const i of [...show].slice(0, 10)) {
      if (this.hl[i] < 0.2 && i !== this.selected) continue;
      v.set(pos[i * 3], pos[i * 3 + 1], pos[i * 3 + 2]).project(this.camera);
      if (v.z > 1) continue;
      let tag = this.labels.querySelector(`[data-i="${i}"]`);
      if (!tag) {
        tag = document.createElement("span");
        tag.dataset.i = i;
        tag.textContent = this.nodes[i].label;
        tag.style.setProperty("--node", this.colors[this.nodes[i].group] || "#8796b0");
        this.labels.append(tag);
      }
      tag.classList.toggle("is-sel", i === this.selected);
      const x = ((v.x + 1) / 2) * w;
      let y = ((1 - v.y) / 2) * h;
      const tw = tag.offsetWidth + 10, th = tag.offsetHeight + 3;
      // Siempre dentro de la pantalla, y sin encimarse con otra etiqueta (la que choca baja un renglón).
      const left = Math.max(-6, Math.min(x, w - tw - 8));
      for (let k = 0; k < 6 && placed.some((r) => left < r.x + r.w && r.x < left + tw && y < r.y + r.h && r.y < y + th); k++) y += th;
      placed.push({ x: left, y, w: tw, h: th });
      tag.style.transform = `translate(${left}px, ${y}px)`;
      keep.add(String(i));
    }
    for (const tag of [...this.labels.children]) if (!keep.has(tag.dataset.i)) tag.remove();
  }

  _legend(groups) {
    const items = [["memory", this.graph.nodes.filter((n) => n.group === "memory").length],
      ["user", this.graph.nodes.filter((n) => n.group === "user").length],
      ...groups.map((g) => [g, this.graph.nodes.filter((n) => n.kind === "fact" && n.group === g).length])];
    this.legend.replaceChildren(...items.filter(([, c]) => c).map(([g, c]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.style.setProperty("--node", this.colors[g]);
      b.dataset.group = g;
      b.append(document.createElement("i"));
      b.append(`${GROUP_NAMES[g] || g} `, Object.assign(document.createElement("small"), { textContent: c }));
      b.setAttribute("aria-pressed", String(this.focusGroup === g));
      b.addEventListener("click", () => this._focusGroup(g));
      return b;
    }));
  }

  /** Tocar una categoría de la leyenda la ilumina (otro toque la apaga). */
  _focusGroup(g) {
    this.focusGroup = this.focusGroup === g ? null : g;
    this.input.value = "";
    this.liveUntil = 0;
    if (this.focusGroup) this._light(this.nodes.filter((n) => n.group === g).map((n) => [n.id, 1]));
    else this.clearSearch();
    this.legend.querySelectorAll("button").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.group === this.focusGroup)));
  }

  _banner(text, ms) {
    clearTimeout(this.bannerTimer);
    this.banner.textContent = text;
    this.banner.hidden = false;
    this.banner.classList.remove("is-in");
    void this.banner.offsetWidth;
    this.banner.classList.add("is-in");
    if (ms) this.bannerTimer = setTimeout(() => { this.banner.hidden = true; }, ms);
  }
}
