// "Estado": todo el sistema de un vistazo y en vivo.
//   Arriba     cuántos trabajan, a qué velocidad escriben los modelos, los tokens del día y en qué etapa están las tareas.
//   En vivo    agente principal → los que trabajan ahora → los modelos que usan. Una línea corre mientras hay trabajo; cada tarea que se crea, se
//              termina o pasa de un agente a otro es una señal que viaja.
//   Debajo     carga de cada modelo, la última hora agente por agente, tokens por hora, quién le pasa trabajo a quién,
//              las máquinas (HMI y cada Infra) y los últimos movimientos.
// Los datos llegan cada 2,5 s (hmi/pulse.py). Las fichas y los textos son los de pulse-panel.js.

import { T, LOCALE } from "./i18n.js";
import { mainName } from "./names.js";
import { tokens } from "./usage.js";
import { skeleton } from "./skeleton.js";
import { PulsePanel, MAIN_COLORS, MAIN_LABELS, WORKING, verb, hue, ago, clock, mk } from "./pulse-panel.js";

const NS = "http://www.w3.org/2000/svg";
const CROWD = 12;                    // agentes que se dibujan a la vez; el resto se cuenta
const LINGER = 9;                    // s que se queda a la vista el que acaba de terminar
const TROUBLE = ["trabado", "bucle"];
const HISTORY = 48;                  // lecturas que guarda cada línea chica: 2 minutos
const still = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const cap = (x) => (x ? x[0].toUpperCase() + x.slice(1) : "");
const num = (n, d = 0) => n.toLocaleString(LOCALE, { maximumFractionDigits: d });
const FACE = '<svg class="pd-face" viewBox="0 0 48 44" aria-hidden="true"><path d="M24 8V3"/><circle class="pd-face__tip" cx="24" cy="3" r="2"/><rect x="4" y="8" width="40" height="31" rx="12"/><g class="pd-face__eyes"><rect x="14" y="18" width="6" height="10" rx="3"/><rect x="28" y="18" width="6" height="10" rx="3"/></g></svg>';

function svg(tag, attrs = {}) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}

/** Hijos con nombre: reutiliza los que ya están (así las barras se mueven en vez de reaparecer) y los deja en orden. */
function sync(box, list, key, make, paint) {
  const old = new Map([...box.children].map((e) => [e.dataset.k, e]));
  list.forEach((x, i) => {
    const k = String(key(x));
    let e = old.get(k);
    if (!e) { e = make(x); e.dataset.k = k; }
    old.delete(k);
    paint(e, x, i);
    if (box.children[i] !== e) box.insertBefore(e, box.children[i] || null);
  });
  for (const e of old.values()) e.remove();
}

/** Línea chica con lo de los últimos minutos. */
function spark(el, values, top) {
  if (!el.firstChild) {
    el.setAttribute("viewBox", "0 0 100 24");
    el.setAttribute("preserveAspectRatio", "none");
    el.append(svg("path", { class: "pd-spark__fill" }), svg("path", { class: "pd-spark__line" }));
  }
  const max = Math.max(top || 0, ...values, 1);
  const pt = values.map((v, i) => `${(100 - ((values.length - 1 - i) * 100) / (HISTORY - 1)).toFixed(1)} ${(22.5 - (21 * v) / max).toFixed(1)}`);
  const line = pt.length > 1 ? `M${pt.join("L")}` : "";
  el.lastChild.setAttribute("d", line);
  el.firstChild.setAttribute("d", line ? `${line}L100 24L${pt[0].split(" ")[0]} 24Z` : "");
}

export class DashView extends PulsePanel {
  constructor(root, deps) {
    super(root, deps);
    this.box = root.querySelector("#pvDash");
    this.box.replaceChildren(skeleton("tiles", 1, "box", 1, "items", 3));
    this.hist = new Map();
    this.links = new Map();          // "main>agent:x" → camino
    this.lately = new Map();         // quién trabajaba y en qué, para despedirlo al terminar
    this.signals = [];
    this.box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-go]");
      if (b) this.select(b.dataset.go);
      else if (e.target.closest("[data-all]")) this.d.openTasks();
      else if (e.target.closest("[data-sys]")) this.d.openSystem(e.target.closest("[data-sys]").dataset.sys);
    });
    for (const t of ["pointermove", "pointerdown"]) this.box.addEventListener(t, (e) => this._hover(e));
    this.box.addEventListener("pointerleave", () => this._tip(null));
    this.box.addEventListener("scroll", () => { this.moved = performance.now(); this._tip(null); }, { passive: true });
    for (const [t, on] of [["touchstart", true], ["touchend", false], ["touchcancel", false]]) this.box.addEventListener(t, () => { this.touching = on; }, { passive: true });
    document.addEventListener("visibilitychange", () => { if (this.open) this.d.send({ type: "pulse_watch", on: !document.hidden }); });
  }

  show(open) {
    this.open = open;
    this.d.send({ type: "pulse_watch", on: open });
    clearInterval(this.timer);
    if (!open) { this.signals.forEach((s) => s.el.remove()); this.signals = []; this._tip(null); return; }
    this.sub.textContent = this.data ? this.sub.textContent : T("Leyendo…");
    this.card.hidden = !this.selected;
    this.timer = setInterval(() => this._tick(), 1000);
    if (this.data) requestAnimationFrame(() => this._wires());
  }

  // ------------------------------------------------------------ armado
  _build() {
    const panel = (id, title, body) => `<section class="pd-p pd-p--${id}"><header><h3>${title}</h3><span class="pd-hint" data-hint="${id}"></span></header>${body}</section>`;
    const tile = (id, label, extra = "") => `<div class="pd-p pd-tile" data-tile="${id}"><small>${label}</small><b data-v>0</b><em></em>${extra}</div>`;
    this.box.innerHTML = `<div class="pd-grid">
      ${tile("on", T("Trabajando ahora"))}
      ${tile("speed", T("Velocidad de los modelos"), '<svg class="pd-spark" aria-hidden="true"></svg>')}
      ${tile("tokens", T("Tokens en 24 h"))}
      <div class="pd-p pd-pipe" role="group" aria-label="${T("Tareas por etapa")}"></div>
      ${panel("flow", T("En vivo"), `<div class="pd-flow"><svg class="pd-wires" aria-hidden="true"><g></g><g></g></svg>
        <div class="pd-col pd-col--main"><button type="button" class="pd-main" data-go="main">${FACE}<b></b><small></small></button></div>
        <div class="pd-mid"><div class="pd-col pd-col--agents"></div><button type="button" class="pd-more" data-all hidden></button><p class="pd-quiet" hidden></p></div><div class="pd-col pd-col--srv"></div></div>`)}
      ${panel("load", T("Carga de los modelos"), '<div class="pd-list"></div>')}
      ${panel("lanes", T("Última hora, por agente"), `<div class="pd-lanes"></div><div class="pd-axis"><span>${T("hace 60 min")}</span><span>30</span><span>${T("ahora")}</span></div>`)}
      ${panel("day", T("Tokens por hora"), `<div class="pd-bars"></div><div class="pd-axis pd-axis--day"></div>
        <div class="pd-legend"><span><i class="is-home"></i>${T("En casa")}</span><span><i class="is-net"></i>${T("En internet")}</span></div>`)}
      ${panel("talk", T("Quién le pasa trabajo a quién"), '<div class="pd-list pd-talk"></div>')}
      ${panel("sys", T("Las máquinas"), `<div class="pd-machs"></div><button type="button" class="pd-svcs" data-sys="hmi" aria-label="${T("Servicios: abrir Sistema")}"></button>`)}
      ${panel("log", T("Últimos movimientos"), '<div class="pd-log"></div>')}
    </div><div class="pd-tip" role="status" hidden></div>`;
    const q = (s) => this.box.querySelector(s);
    this.el = { flow: q(".pd-flow"), wires: q(".pd-wires"), main: q(".pd-main"), agents: q(".pd-col--agents"), more: q(".pd-more"), quiet: q(".pd-quiet"), srv: q(".pd-col--srv"), pipe: q(".pd-pipe"),
      load: q(".pd-p--load .pd-list"), lanes: q(".pd-lanes"), bars: q(".pd-bars"), day: q(".pd-axis--day"), talk: q(".pd-talk"),
      machs: q(".pd-machs"), svcs: q(".pd-svcs"), log: q(".pd-log"), tip: q(".pd-tip") };
    this.tile = Object.fromEntries([...this.box.querySelectorAll("[data-tile]")].map((e) => [e.dataset.tile, e]));
    this.hint = Object.fromEntries([...this.box.querySelectorAll("[data-hint]")].map((e) => [e.dataset.hint, e]));
    new ResizeObserver(() => this._wires()).observe(this.el.flow);
  }

  setMainActivity(act) {
    this.mainAct = act || "idle";
    if (!this.el) return;
    const { main } = this.el, on = this.mainAct !== "idle" && this.mainAct !== "sleeping";
    main.style.setProperty("--c", MAIN_COLORS[this.mainAct] || MAIN_COLORS.idle);
    main.dataset.act = this.mainAct;
    main.children[1].textContent = mainName();
    main.children[2].textContent = this.data?.main?.meeting && !on ? T("en reunión") : MAIN_LABELS[this.mainAct] || T("en espera");
    this.links.get(`main>${this.brainOf?.get("main")}`)?.classList.toggle("is-on", on);
    if (this.selected === "main") this._card();
  }

  setMainName() { if (this.data) this.setData(this.data); }

  /** Mientras la página se mueve bajo el dedo no se toca nada: la lectura espera a que quede quieta. */
  setData(m) {
    clearTimeout(this.late);
    if (this.el && this.open && (this.touching || performance.now() - (this.moved || 0) < 250)) {
      this.late = setTimeout(() => this.setData(m), 200);
      return;
    }
    const first = !this.el, keep = this._hold();
    if (first) this._build();
    this.data = m;
    this.gotAt = performance.now();
    this._index(m);
    this._servers(m);
    this.subs = (m.agents || []).filter((a) => !a.main);
    this._past(m);
    this._tiles(m);
    this._flow(m);
    this._loads(m);
    this._lanes(m);
    this._day(m);
    this._talk(m);
    this._machine(m);
    this._log(m, first);
    this._sub();
    this.setMainActivity(this.mainAct);
    this._wires();
    this._news(m, first);
    keep();
    if (this.selected) this.select(this.selected, false);           // si lo que miraba ya no está, se cierra
    this._tick();
  }

  /** Lo que se está leyendo queda donde estaba, aunque arriba algo cambie de alto (Safari no lo hace solo). */
  _hold() {
    const box = this.box, top = box.getBoundingClientRect().top;
    const mark = box.scrollTop > 0 && [...box.querySelectorAll(".pd-p, .pd-ag, .pd-ev")].find((e) => e.getBoundingClientRect().top >= top);
    const was = mark && mark.getBoundingClientRect().top;
    return () => {
      const by = mark && mark.isConnected ? mark.getBoundingClientRect().top - was : 0;
      if (Math.abs(by) >= 1) box.scrollTop += by;
    };
  }

  _name(id) { return id === "default" ? mainName() : id === "person" ? T("Vos") : id === "meeting" ? T("Reunión") : cap(this.byAgent.get(id)?.name || id); }

  /** Un número que cuenta hasta el valor nuevo. */
  _count(el, to, fmt = num) {
    const from = el._n ?? 0;
    el._n = to;
    cancelAnimationFrame(el._raf);
    if (from === to || still() || !this.open) { el.textContent = fmt(to); return; }
    const t0 = performance.now();
    const step = (now) => {
      const k = Math.min(1, (now - t0) / 600), e = 1 - (1 - k) ** 3;
      el.textContent = fmt(k < 1 ? Math.round(from + (to - from) * e) : to);
      if (k < 1) el._raf = requestAnimationFrame(step);
    };
    el._raf = requestAnimationFrame(step);
  }

  /** Guarda la lectura para las líneas chicas: velocidad de cada modelo, procesador y memoria. */
  _past(m) {
    const put = (k, v) => {
      if (v == null) return;
      const h = this.hist.get(k) || this.hist.set(k, []).get(k);
      h.push(v);
      if (h.length > HISTORY) h.shift();
    };
    let all = null;
    for (const s of m.load || []) {
      if (s.speed == null) continue;
      put(`srv:${s.name}`, s.speed);
      all = (all || 0) + s.speed;
    }
    this.speed = all;
    put("speed", all);
  }

  // ------------------------------------------------------------ números de arriba
  _tiles(m) {
    const k = m.telemetry || {}, on = this.subs.filter((a) => WORKING.includes(a.state)).length;
    const put = (id, value, fmt, note) => {
      const t = this.tile[id];
      if (value == null) t.children[1].textContent = "–"; else this._count(t.children[1], value, fmt);
      t.children[2].textContent = note;
      return t;
    };
    put("on", on, num, T`de ${this.subs.length} agentes`).classList.toggle("is-on", on > 0);
    const busy = (m.load || []).some((s) => s.seats.some((x) => x.busy));
    const sp = put("speed", this.speed, num, this.speed ? T("tokens por segundo") : busy ? T("leyendo el pedido") : this.speed == null ? T("los servidores no la informan") : T("sin pedidos ahora"));
    sp.classList.toggle("is-on", !!this.speed);
    spark(sp.querySelector("svg"), this.speed == null ? [] : this.hist.get("speed") || [], 40);
    put("tokens", k.tokens, tokens, k.calls != null ? T`${num(k.calls)} pasos` : "");

    const count = (f) => (m.tasks || []).filter(f).length;
    const stages = [
      ["queue", T("En cola"), count((t) => ["ready", "todo", "scheduled"].includes(t.status) && !t.paused)],
      ["run", T("En curso"), count((t) => ["running", "claimed"].includes(t.status))],
      ["review", T("A revisar"), count((t) => t.status === "review")],
      ["bad", T("Trabadas"), count((t) => ["blocked", "triage"].includes(t.status) || t.run?.pulse === "trabado")],
      ["done", T("Hechas 24 h"), k.done || 0],
    ];
    sync(this.el.pipe, stages, (s) => s[0], (s) => {
      const d = mk("div", `pd-stage pd-stage--${s[0]}`);
      d.append(mk("b"), mk("small", "", s[1]));
      return d;
    }, (e, s) => { this._count(e.firstChild, s[2]); e.classList.toggle("is-zero", !s[2]); });
  }

  // ------------------------------------------------------------ el sistema en vivo
  /** Los que tienen una tarea en marcha (o esperando su modelo) y, por unos segundos, los que recién terminaron. */
  _live(m) {
    const on = this.subs.filter((a) => WORKING.includes(a.state) || a.state === "esperando");
    for (const a of on) this.lately.set(a.id, { at: m.at, task: a.task });
    for (const [id, x] of this.lately) if (m.at - x.at > LINGER || !this.byAgent.has(id)) this.lately.delete(id);
    const shown = this.subs.filter((a) => this.lately.has(a.id));
    if (shown.length > CROWD) shown.sort((a, b) => TROUBLE.includes(b.state) - TROUBLE.includes(a.state));   // si no entran todos, primero los que tienen un problema
    this.gone = new Set(shown.filter((a) => !on.includes(a)).map((a) => a.id));
    this.live = shown.slice(0, CROWD);
    this.rest = shown.length - this.live.length;
    return on;
  }

  /** Con qué trabaja: el servidor que lo está atendiendo, que puede no ser el suyo si se lo prestaron. */
  _brains(m) {
    for (const a of this.live) {
      const id = `agent:${a.id}`, at = (m.load || []).find((l) => l.agents.includes(a.id));
      if (!at || this.servers.find((s) => s.id === this.brainOf.get(id))?.label === at.name) continue;
      let s = this.servers.find((x) => x.label === at.name);
      if (!s) this.servers.push(s = { id: `srv:${at.local ? "casa" : "red"}:${at.name}`, label: at.name, local: at.local, ok: at.ok, users: [a.id], models: new Set(at.models) });
      this.brainOf.set(id, s.id);
    }
    const using = new Set(["main", ...this.live.map((a) => `agent:${a.id}`)].map((x) => this.brainOf.get(x)));
    return this.servers.filter((s) => using.has(s.id));
  }

  _flow(m) {
    const on = this._live(m), brains = this._brains(m);
    sync(this.el.agents, this.live, (a) => a.id, (a) => {
      const b = mk("button", "pd-ag");
      b.type = "button";
      b.dataset.go = `agent:${a.id}`;
      b.style.setProperty("--c", `hsl(${hue(a.id)} 90% 65%)`);
      b.append(mk("i"), mk("b"), mk("small"), mk("span"));
      return b;
    }, (e, a) => {
      const gone = this.gone.has(a.id), did = gone && this.lately.get(a.id).task, last = did && (m.events || []).find((x) => x.task === did);
      const t = this.byTask.get(gone ? did : a.task), r = !gone && t?.run, eng = m.telemetry?.engines?.[a.id];
      const [, name, state, line] = e.children;
      e.dataset.tone = gone ? "listo" : a.state;
      name.textContent = this._name(a.id);
      state.textContent = gone ? last?.label || T("libre") : this._agentState(a);
      if (r?.started && a.state !== "esperando") { state.replaceChildren(mk("time"), ...(a.state === "trabajando" ? [] : [` · ${this._agentState(a)}`])); state.firstChild.dataset.since = r.started; }
      line.replaceChildren(mk("em", "", t?.title || last?.title || ""), mk("small", "", r?.tool ? `${verb(r.tool)} ${r.tool_args || ""}` : a.state === "esperando" && t?.now?.text || ""));
      e.title = [t?.title, eng?.state === "sub" ? T`No usa ${eng.wants}: ${eng.why}` : eng?.model].filter(Boolean).join(" · ");
    });
    this.el.more.hidden = !this.rest;
    this.el.more.textContent = T`y ${this.rest} más trabajando`;
    this.el.quiet.hidden = this.live.length > 0;
    this.el.quiet.textContent = this.subs.length ? T("Nadie trabaja ahora") : T("Todavía no hay agentes en el equipo");
    const load = new Map((m.load || []).map((s) => [s.name, s]));
    sync(this.el.srv, brains, (s) => s.id, (s) => {
      const b = mk("button", `pd-srv ${s.local ? "is-home" : "is-net"}`);
      b.type = "button";
      b.dataset.go = s.id;
      b.append(mk("b"), mk("small"), mk("div", "pd-seats"), mk("span"));
      return b;
    }, (e, s) => {
      const l = load.get(s.label), [name, model, seats, note] = e.children;
      const here = new Set(["default", ...this.live.map((a) => a.id)].filter((id) => this.brainOf.get(id === "default" ? "main" : `agent:${id}`) === s.id)
        .map((id) => m.telemetry?.engines?.[id]).filter((x) => x && (x.server || x.model) === s.label).map((x) => x.model));
      const models = [...(here.size ? here : s.models)].join(" · ");
      e.classList.toggle("is-bad", !s.ok);
      name.textContent = s.label;
      model.textContent = models === s.label ? "" : models;
      this._seats(seats, l?.seats || []);
      note.textContent = !s.ok ? s.note || T("no responde") : l?.speed ? T`${num(l.speed)} tokens/s` : s.local ? T("en casa") : T("en internet");
    });
    this.hint.flow.textContent = m.main?.meeting ? T("Reunión en curso") : on.length ? T`${on.length} de ${this.subs.length} agentes` : "";
  }

  /** Los lugares de un servidor: lleno = atendiendo; lo que sube adentro es la memoria del pedido. */
  _seats(box, seats) {
    sync(box, seats.map((s, i) => [i, s]), (x) => x[0], () => { const i = mk("i"); i.append(mk("u")); return i; }, (e, [, s]) => {
      e.className = s.busy ? (s.reading ? "is-busy is-reading" : "is-busy") : "";
      e.firstChild.style.transform = `scaleX(${s.busy ? (s.max ? Math.max(0.06, Math.min(1, s.used / s.max)) : 1) : 0})`;
    });
  }

  /** Las líneas entre los nodos. Se recalculan con cada lectura y al cambiar el tamaño. */
  _wires() {
    if (!this.el || !this.data || !this.el.flow.offsetWidth) return;
    const box = this.el.flow.getBoundingClientRect(), want = new Set();
    const at = (go) => {
      const e = this.el.flow.querySelector(`[data-go="${CSS.escape(go)}"]`)?.getBoundingClientRect();
      return e && { l: e.left - box.left, r: e.right - box.left, y: e.top - box.top + e.height / 2 };
    };
    this.el.wires.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
    const wire = (a, b, cls, on, side) => {
      const p = at(a), q = at(b);
      if (!p || !q) return;
      const key = `${a}>${b}`;
      want.add(key);
      let w = this.links.get(key);
      if (!w) { w = svg("path"); this.links.set(key, w); this.el.wires.firstElementChild.append(w); }
      const mid = (q.l - p.r) / 2, out = Math.min(24, 10 + Math.abs(p.y - q.y) / 9);
      w.setAttribute("d", side ? `M${p.l} ${p.y}C${p.l - out} ${p.y} ${q.l - out} ${q.y} ${q.l} ${q.y}`
        : `M${p.r} ${p.y}C${p.r + mid} ${p.y} ${q.l - mid} ${q.y} ${q.l} ${q.y}`);
      w.setAttribute("class", `${cls}${on ? " is-on" : ""}`);
    };
    for (const a of this.live) {
      const id = `agent:${a.id}`, on = !this.gone.has(a.id) && ["trabajando", "arrancando"].includes(a.state), srv = this.brainOf.get(id);
      wire("main", id, "pd-w", on);
      if (srv) wire(id, srv, `pd-w pd-w--${srv.startsWith("srv:casa") ? "home" : "net"}`, on);
    }
    for (const x of this.data.telemetry?.talk || []) {
      if (x.from !== x.to && this.byAgent.has(x.from) && x.from !== "default") wire(`agent:${x.from}`, `agent:${x.to}`, "pd-w pd-w--hand", false, true);
    }
    for (const [k, w] of this.links) if (!want.has(k)) { w.remove(); this.links.delete(k); }
  }

  /** Lo que pasó desde la lectura anterior, como señales que viajan por las líneas. */
  _news(m, first) {
    const keyOf = (e) => `${e.task}:${e.kind}:${e.at}`;
    const fresh = first ? [] : (m.events || []).filter((e) => !this.seen.has(keyOf(e))).reverse();
    this.seen = new Set((m.events || []).map(keyOf));
    for (const e of fresh) {
      const id = `agent:${e.agent}`, before = (m.links || []).find((l) => l.to === e.task), who = before && this.byTask.get(before.from)?.agent;
      if (e.kind === "created" || (e.kind === "claimed" && !who)) this._send(`main>${id}`, "new");
      else if (e.kind === "completed") this._send(`main>${id}`, "done", true);
      else if (e.kind === "promoted" || e.kind === "claimed") this._send(who && who !== e.agent && this.links.has(`agent:${who}>${id}`) ? `agent:${who}>${id}` : `main>${id}`, "hand");
      else if (e.alarm || e.kind === "blocked") this._send(`main>${id}`, "bad", true);
    }
    // cada paso nuevo de un agente es una respuesta de su modelo
    const steps = Object.fromEntries(this.subs.map((a) => [a.id, m.telemetry?.by?.[a.id]?.tokens || 0]));
    for (const a of this.subs) {
      if (this.steps && steps[a.id] > this.steps[a.id]) this._send(`agent:${a.id}>${this.brainOf.get(`agent:${a.id}`)}`, "step", true);
    }
    this.steps = steps;
  }

  _send(link, cls, back = false) {
    const path = this.links.get(link);
    if (!path || !this.open || document.hidden || still() || this.signals.length > 24) return;
    const el = svg("circle", { r: 4, class: `pd-sig pd-sig--${cls}` });
    this.el.wires.lastElementChild.append(el);
    this.signals.push({ el, path, back, t: 0, wait: this.signals.filter((s) => s.path === path).length * 0.25 });
    if (!this.raf) { this.was = performance.now(); this.raf = requestAnimationFrame((n) => this._fly(n)); }
  }

  _fly(now) {
    const dt = Math.min(0.05, (now - this.was) / 1000);
    this.was = now;
    this.signals = this.signals.filter((s) => {
      s.wait -= dt;
      if (s.wait > 0) { s.el.style.opacity = 0; return true; }
      s.t += dt / 1.1;
      if (s.t >= 1 || !s.path.isConnected) { s.el.remove(); return false; }
      const e = s.t < 0.5 ? 2 * s.t * s.t : 1 - (2 - 2 * s.t) ** 2 / 2, p = s.path.getPointAtLength(s.path.getTotalLength() * (s.back ? 1 - e : e));
      s.el.style.opacity = Math.min(1, s.t * 8, (1 - s.t) * 8);
      s.el.setAttribute("cx", p.x);
      s.el.setAttribute("cy", p.y);
      return true;
    });
    this.raf = this.signals.length ? requestAnimationFrame((n) => this._fly(n)) : 0;
  }

  // ------------------------------------------------------------ carga
  _loads(m) {
    const users = (s) => this.servers.find((x) => x.label === s.name)?.users || [];
    const all = (m.load || []).filter((s) => s.local || users(s).length || s.agents.length);
    const mainOn = m.main?.busy || !["idle", "sleeping", "listening"].includes(this.mainAct);
    sync(this.el.load, all, (s) => s.name, () => {
      const d = mk("div", "pd-load");
      d.append(mk("b"), mk("em"), mk("small"), mk("div", "pd-seats"), svg("svg", { class: "pd-spark", "aria-hidden": "true" }), mk("p"));
      return d;
    }, (e, s) => {
      const [name, speed, model, seats, line, note] = e.children, busy = s.seats.filter((x) => x.busy).length;
      e.classList.toggle("is-bad", !s.ok);
      e.classList.toggle("is-used", users(s).length > 0);
      name.textContent = s.name;
      speed.textContent = s.ok && s.speed != null ? T`${num(s.speed)} tokens/s` : "";
      model.textContent = s.models.join(" · ");
      this._seats(seats, s.seats);
      line.style.display = s.ok && s.speed != null ? "" : "none";
      spark(line, this.hist.get(`srv:${s.name}`) || [], 40);
      const who = [...(s.main && mainOn && busy > s.agents.length ? [mainName()] : []), ...s.agents.map((a) => this._name(a))];
      note.textContent = !s.ok ? T("No responde") : [
        s.seats.length ? T`${busy} de ${s.seats.length} lugares ocupados` : "", who.length ? who.join(", ") : "",
        s.waiting.length ? T`espera ${s.waiting.map((a) => this._name(a)).join(", ")}` : ""].filter(Boolean).join(" · ");
    });
    const free = all.reduce((n, s) => n + (s.ok ? s.seats.filter((x) => !x.busy).length : 0), 0), total = all.reduce((n, s) => n + (s.ok ? s.seats.length : 0), 0);
    this.hint.load.textContent = total ? T`${free} de ${total} lugares libres` : "";
  }

  // ------------------------------------------------------------ gráficos
  /** Un renglón por agente, un cuadro por minuto: se ve quién trabajó, cuándo y si fue a la vez que otro. */
  _lanes(m) {
    const by = m.telemetry?.hour_by || {};
    let ids = ["default", ...this.subs.map((a) => a.id)].filter((id) => by[id]?.some(Boolean));
    if (ids.length > CROWD) {
      const sum = (id) => by[id].reduce((a, b) => a + b, 0), busiest = new Set([...ids].sort((a, b) => sum(b) - sum(a)).slice(0, CROWD));
      ids = ids.filter((id) => busiest.has(id));
    }
    const top = Math.max(3, ...ids.flatMap((id) => by[id]));
    sync(this.el.lanes, ids, (id) => id, (id) => {
      const d = mk("div", "pd-lane");
      const g = svg("svg", { viewBox: "0 0 60 10", preserveAspectRatio: "none", role: "img" });
      for (let i = 0; i < 60; i++) g.append(svg("rect", { x: i + 0.1, y: 0, width: 0.8, height: 10 }));
      d.dataset.lane = id;
      d.append(mk("b"), g, mk("em"));
      return d;
    }, (e, id) => {
      const total = by[id].reduce((a, b) => a + b, 0);
      e.firstChild.textContent = this._name(id);
      e.children[1].setAttribute("aria-label", T`${this._name(id)}: ${total} pasos en la última hora`);
      by[id].forEach((v, i) => { e.children[1].children[i].style.opacity = v ? 0.3 + 0.7 * Math.sqrt(v / top) : 0.06; });
      e.lastChild.textContent = num(total);
    });
    this.el.lanes.nextElementSibling.hidden = !ids.length;
    this.hint.lanes.textContent = ids.length ? T("pasos por minuto") : T("sin actividad en la última hora");
  }

  _day(m) {
    const d = m.telemetry?.day || { home: [], net: [] };
    const hours = d.home.map((v, i) => ({ i, home: v, net: d.net[i] || 0 })), top = Math.max(1, ...hours.map((h) => h.home + h.net));
    sync(this.el.bars, hours, (h) => h.i, () => { const b = mk("div"); b.append(mk("i", "is-net"), mk("i", "is-home")); return b; }, (e, h) => {
      const from = new Date((m.at - (24 - h.i) * 3600) * 1000), to = new Date((m.at - (23 - h.i) * 3600) * 1000);
      const hm = (x) => x.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
      e.dataset.tip = `${hm(from)} – ${hm(to)}\n${T("En casa")}: ${tokens(h.home)}\n${T("En internet")}: ${tokens(h.net)}`;
      e.children[0].style.height = `${(100 * h.net) / top}%`;
      e.children[1].style.height = `${(100 * h.home) / top}%`;
    });
    const at = (h) => clock(m.at - h * 3600);
    this.el.day.replaceChildren(...[at(24), at(12), T("ahora")].map((x) => mk("span", "", x)));
    this.hint.day.textContent = top > 1 ? T`máximo ${tokens(top)}` : "";
  }

  _talk(m) {
    const list = (m.telemetry?.talk || []).slice(0, 7), top = Math.max(1, ...list.map((x) => x.n));
    sync(this.el.talk, list, (x) => `${x.from}>${x.to}`, () => {
      const d = mk("div", "pd-pass");
      const bar = mk("div", "pd-pass__bar");
      bar.append(mk("i"));
      d.append(mk("span"), bar, mk("b"));
      return d;
    }, (e, x) => {
      e.children[0].textContent = x.from === x.to ? T`${this._name(x.from)} sigue lo suyo` : `${this._name(x.from)} → ${this._name(x.to)}`;
      e.children[1].firstChild.style.width = `${(100 * x.n) / top}%`;
      e.children[2].textContent = num(x.n);
    });
    this.hint.talk.textContent = list.length ? T("tareas en 24 h") : T("sin tareas nuevas en 24 h");
  }

  /** Una ficha por máquina: la de HMI y la de cada Infra que esté en otra. Si están en la misma, es una sola. */
  _machine(m) {
    const all = m.machines || [];
    sync(this.el.machs, all, (x) => x.id, (x) => {
      const b = mk("button", "pd-mach"), head = mk("span", "pd-mach__h");
      b.type = "button";
      b.dataset.sys = x.id;
      head.append(mk("b"), mk("small"));
      b.append(head, mk("span", "pd-meters"));
      return b;
    }, (e, x) => {
      const [name, note] = e.firstChild.children, mem = x.memory || {}, disk = x.disk || {};
      name.textContent = x.id === "hmi" && x.infra ? T("HMI e Infra") : x.name;
      note.textContent = x.ok === false ? T("No contesta") : x.ok == null ? T("Leyendo…") : x.id === "hmi" ? (x.infra ? T("en la misma máquina") : T("donde trabajan los agentes")) : T("donde viven tus aplicaciones");
      e.classList.toggle("is-bad", x.ok === false);
      this._meters(e.lastChild, x.ok ? [
        ["cpu", T("Procesador"), x.cpu, "%", 90, x.cores ? T`${x.cores} núcleos` : ""],
        ["temp", T("Temperatura"), x.temp, "°", 88, ""],
        ["mem", T("Memoria"), mem.used, "%", 92, mem.total_gb ? T`${num(mem.used_gb, 1)} de ${num(mem.total_gb, 1)} GB` : ""],
        ["disk", T("Disco"), disk.used, "%", 92, disk.free_gb != null ? T`${num(disk.free_gb)} GB libres` : ""],
      ].filter((k) => k[2] != null) : []);
    });
    const svc = m.services || [], down = svc.filter((s) => !s.ok);
    this.el.svcs.replaceChildren(...svc.map((s) => mk("span", s.ok ? "" : "is-bad", `${s.ok ? "●" : "▲"} ${s.label}`)));
    const off = down.length + all.filter((x) => x.ok === false).length;
    this.hint.sys.textContent = off ? T`${off} sin responder` : svc.length ? T("todo responde") : "";
  }

  _meters(box, list) {
    sync(box, list, (x) => x[0], (x) => {
      const d = mk("span", "pd-meter"), bar = mk("span", "pd-meter__bar");
      bar.append(mk("i"));
      d.append(mk("small", "", x[1]), mk("b"), bar, mk("em"));
      return d;
    }, (e, [, , v, unit, max, note]) => {
      const bad = v >= max;
      e.classList.toggle("is-bad", bad);
      this._count(e.children[1], v, (n) => `${num(n)}${unit}`);
      e.children[2].firstChild.style.transform = `scaleX(${Math.min(1, v / 100)})`;
      e.children[3].textContent = bad ? `▲ ${note || T("alto")}` : note;
    });
  }

  _log(m, first) {
    const list = (m.events || []).slice(0, 9);
    if (!list.length) { this.el.log.replaceChildren(mk("p", "pd-none", T("Sin movimiento en el tablero todavía."))); return; }
    this.el.log.querySelector(".pd-none")?.remove();
    sync(this.el.log, list, (e) => `${e.task}:${e.kind}:${e.at}`, (e) => {
      const b = mk("button", `pd-ev pd-ev--${e.alarm || e.kind === "blocked" ? "bad" : e.kind === "completed" ? "done" : "any"}${first ? "" : " is-new"}`);
      b.type = "button";
      b.dataset.go = `task:${e.task}`;
      b.append(mk("time", "", clock(e.at)), mk("span", "", ""), mk("b", "", e.title));
      return b;
    }, (b, e) => { b.children[1].textContent = `${e.agent ? `${this._name(e.agent)} · ` : ""}${e.label}`; });
  }

  // ------------------------------------------------------------ detalles
  /** Los relojes de lo que está en curso. */
  _tick() {
    if (!this.data || document.hidden) return;
    const now = this.data.at + (performance.now() - this.gotAt) / 1000;
    for (const t of this.box.querySelectorAll("time[data-since]")) t.textContent = ago(now - t.dataset.since);
  }

  _hover(e) {
    const lane = e.target.closest("[data-lane]"), tip = e.target.closest("[data-tip]");
    if (lane) {
      const r = lane.children[1].getBoundingClientRect(), i = Math.floor((60 * (e.clientX - r.left)) / r.width);
      if (i < 0 || i > 59) return this._tip(null);
      const id = lane.dataset.lane, v = this.data.telemetry.hour_by[id]?.[i] || 0;
      return this._tip(e, `${this._name(id)} · ${clock(this.data.at - (59 - i) * 60)}\n${T`${v} pasos`}`);
    }
    this._tip(tip ? e : null, tip?.dataset.tip);
  }

  _tip(e, text) {
    const t = this.el?.tip;
    if (!t) return;
    t.hidden = !e;
    if (!e) return;
    t.textContent = text;
    const b = this.box.getBoundingClientRect(), w = t.offsetWidth;
    t.style.left = `${Math.max(6, Math.min(b.width - w - 6, e.clientX - b.left - w / 2))}px`;
    t.style.top = `${e.clientY - b.top + this.box.scrollTop - t.offsetHeight - 14}px`;
  }

  select(id, open = true) {
    const kind = id?.split(":")[0], key = id?.slice(kind.length + 1);
    const known = id === "main" || (kind === "agent" && this.byAgent?.has(key)) || (kind === "srv" && this.servers?.some((s) => s.id === id));
    if (kind === "task" && !this.byTask?.has(key)) {
      if (open) this.d.openTask(key, false);
      else { this.selected = null; this._card(); }
      return;
    }       // ya terminó: su ficha está en Tareas
    this.selected = known || kind === "task" ? id : null;
    for (const b of this.box.querySelectorAll("[data-go]")) b.classList.toggle("is-sel", b.dataset.go === this.selected);
    this._card();
  }
}
