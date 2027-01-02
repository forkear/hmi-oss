/* ============================================================
   ACTUALIZACIONES — un botón para todo (hmi/update_all.py) y, para quien quiera mirar, qué cambia en cada cosa.
   Arriba: qué hay y «Actualizar el sistema»; mientras trabaja, la barra y por dónde va; al final, cómo salió.
   Abajo, plegado: cada cosa por separado, con su vuelta atrás (system.js y machineUpdates en inuse.js).
   ============================================================ */

import { T } from "./i18n.js";
import { can } from "./perms.js";

/* La barra. De un paso se sabe desde dónde, hasta dónde y lo que suele tardar: se acerca al final sin pasarse, aunque tarde más.
   Sigue sola entre una respuesta y otra, también mientras HMI se reinicia. */
const at = (b, now) => b.from + (b.to - b.from) * (1 - Math.exp(-1.5 * Math.max(0, now - b.start) / 1000 / Math.max(1, b.secs)));
const peak = new Map();                                       // por dónde iba cada una: no vuelve para atrás
let timer = 0;
function paint(e) {
  const b = e._bar, v = Math.max(peak.get(b.key) || 0, Math.min(100, at(b, Date.now())));
  peak.set(b.key, v);
  e.firstChild.firstChild.style.width = `${v.toFixed(1)}%`;
  e.firstChild.setAttribute("aria-valuenow", Math.round(v));
  e.lastChild.textContent = `${Math.round(v)} %`;
}
function tick() {
  const all = document.querySelectorAll(".up-bar");
  if (!all.length) { clearInterval(timer); timer = 0; return; }
  all.forEach((e) => e._bar && paint(e));
}
export function progress(b, key, label = T("Avance")) {
  const e = document.createElement("div"), rail = document.createElement("div"), n = document.createElement("span");
  e.className = "up-bar"; rail.className = "up-bar__rail"; n.className = "up-bar__n";
  for (const [k, v] of Object.entries({ role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": label })) rail.setAttribute(k, v);
  rail.append(document.createElement("i"));
  e.append(rail, n);
  e._bar = { from: 0, to: 0, secs: 1, ...b, key, start: Date.now() - (b?.elapsed || 0) * 1000 };
  paint(e);
  timer ||= setInterval(tick, 1000);
  return e;
}
/** Empieza de nuevo: la próxima vez que se use, sale de cero. */
export const forget = (key) => peak.delete(key);

/** Lo que suele llevar cada cosa, para que la barra de todas juntas avance parejo. */
const WEIGHT = { hmi: 3, hermes: 6, syndicoder: 5, opencode: 2 };
const weight = (s) => WEIGHT[s.id] || 3;
const MARK = { ok: "✓", failed: "!", skipped: "–", pending: "" };

export function installUpdates(TeamView, k) {
  const { h, ago, twice } = k;
  const P = TeamView.prototype;

  /** Los paquetes del sistema, uno por renglón: qué es, de qué versión a cuál. */
  P.pkgList = (list) => h("ul.up-pkgs", list.map((p) => h("li", h("span.up-pkgs__n", h("b", p.nombre), p.seguridad ? h("span.sy-chip.is-new", T("seguridad")) : null),
    p.que ? h("span.up-pkgs__q", p.que) : null, h("span.up-pkgs__v", p.de ? `${p.de} → ${p.a}` : T`nuevo · ${p.a}`))));
  P._upFold = function (id, title, body) {
    const open = (this._upOpen ??= new Set()), on = open.has(id);
    return [h("button.up-more", { type: "button", "aria-expanded": String(on), on: { click: () => { if (!open.delete(id)) open.add(id); this.render(); } } }, title, h("span.sy-chev", { "aria-hidden": "true" })), on ? body() : null];
  };
  /** Qué se va a actualizar en una máquina, y lo último que se instaló. */
  P.machinePkgs = function (m) {
    const n = m.pendientes, kernel = m.paquetes?.some((p) => p.nombre.startsWith("linux-image"));
    return [
      !n ? null : !m.detalle ? [h("p.tv-hint", T("Para ver cuáles son, hay que renovar una vez el servicio de esa máquina. En la carpeta de HMI:")), h("pre.tv-code.iu-cmd", h("code", "sudo deploy/instalar-servidor.sh"))]
        : this._upFold(`pk:${m.id}`, n === 1 ? T("Ver cuál es") : T`Ver cuáles son (${n})`, () => [this.pkgList(m.paquetes), n > m.paquetes.length ? h("p.tv-hint", T`y ${n - m.paquetes.length} más`) : null]),
      kernel ? h("p.tv-hint", T("Trae un núcleo nuevo: después hay que reiniciar la máquina, cuando te quede bien.")) : null];
  };
  P.machineLast = function (m) {
    return m.instalados?.length ? this._upFold(`last:${m.id}`, T`Lo último que se instaló (${ago(m.instalado_cuando)})`, () => this.pkgList(m.instalados)) : null;
  };

  /** Lo que hay para actualizar y se puede desde acá. */
  P._upItems = function () {
    const v = this.d.system?.versions() || {}, out = [], on = v.update?.available, link = (x) => h("a.sy-link", { href: x.notes, target: "_blank", rel: "noopener noreferrer" }, T("Qué trae"));
    if (on && v.update.status === "hay") out.push({ id: "hmi", name: "HMI", sub: T("Versión nueva"), more: v.update.changes.length ? this._upFold("hmi", T("Ver qué cambia"), () => h("ul.sy-list", v.update.changes.map((c) => h("li", c)))) : null });
    if (on && v.hermes?.new) out.push({ id: "hermes", name: "Hermes", sub: `${v.hermes.now} → ${v.hermes.latest}`, more: link(v.hermes) });
    if (on && v.syndicoder?.new) out.push({ id: "syndicoder", name: "Syndicoder", sub: T("Versión nueva"), more: link(v.syndicoder) });
    if (v.opencode?.new && v.stack) out.push({ id: "opencode", name: "OpenCode", sub: `${v.opencode.now} → ${v.opencode.latest}`, more: link(v.opencode) });
    for (const m of this._mcMine()) {
      if (m.error || !m.servicio || !m.pendientes) continue;
      const n = m.pendientes, name = m.sistema || "Linux";
      out.push({ id: `system:${m.id}`, name: m.id === "hmi" ? name : T`${name} en ${m.name || m.address}`, more: this.machinePkgs(m),
        sub: [n === 1 ? T("1 paquete") : T`${n} paquetes`, m.seguridad ? (m.seguridad === 1 ? T("1 de seguridad") : T`${m.seguridad} de seguridad`) : ""].filter(Boolean).join(", ") });
    }
    return out;
  };

  P._upRunning = function (a) {
    const total = a.steps.reduce((n, s) => n + weight(s), 0), i = Math.max(0, a.steps.findIndex((s) => s.status === "running"));
    const before = a.steps.slice(0, i).reduce((n, s) => n + weight(s), 0), of = (x) => (100 * (before + (weight(a.steps[i]) * x) / 100)) / total;
    const b = a.bar || { from: 0, to: 0, secs: 1, elapsed: 0 };
    return h("div.up-card.is-run", h("p.up-card__t", T("Actualizando…")),
      progress({ ...b, from: of(b.from), to: of(b.to) }, `all:${a.at}`),
      h("ul.up-steps", a.steps.map((s) => h(`li.is-${s.status}`, h("span.up-steps__i", { "aria-hidden": "true" }, s.status === "running" ? h("span.iu-spin") : MARK[s.status]),
        h("span", h("b", s.where ? T`${s.name} en ${s.where}` : s.name), s.status === "running" ? h("small", { role: "status" }, a.message) : s.status === "failed" || s.status === "skipped" ? h("small", s.message) : null)))),
      h("p.tv-hint", T("Podés cerrar la app: sigue sola. HMI se corta un momento y vuelve.")));
  };

  P.updatesCard = function () {
    const v = this.d.system?.versions();
    if (!v?.update || !can("update_all")) return null;
    const a = v.all, ms = this._mcMine();
    if (a?.running) return this._upRunning(a);
    const items = this._upItems(), boot = ms.filter((m) => !m.error && m.servicio && m.reiniciar), recent = a && Date.now() / 1000 - a.at < 86400, bad = recent ? a.steps.filter((s) => s.status === "failed" || s.status === "skipped") : [];
    const alone = v.busy || [v.update, v.hermes_update, v.syndicoder_update].some((u) => u?.status === "actualizando") || ms.some((m) => ["trabajando", "reiniciando"].includes(m.situacion));
    const looking = this.d.system.looking();
    return h("div.up-card",
      h("p.up-card__t", items.length ? T("Hay actualizaciones") : T("Todo al día")),
      bad.map((s) => h("p.sy-note.is-bad", h("b", s.where ? T`${s.name} en ${s.where}` : s.name), ": ", s.message || T("no se pudo actualizar"))),
      recent && !bad.length ? h("p.tv-hint", T`Se actualizó ${ago(a.at)}.`) : null,
      items.length ? h("ul.up-items", items.map((x) => h("li", h("div.up-items__h", h("b", x.name), h("span", x.sub)), x.more))) : null,
      items.length ? [this.btn(T("Actualizar el sistema"), "tv-btn--primary up-go", () => this.d.system.updateAll(items.map((x) => ({ id: x.id, name: x.name, where: "", status: "pending", message: "" }))), { disabled: !!alone }),
        h("p.tv-hint", T("Actualiza todo de una vez. Cada cosa se prueba o se copia antes; si una no sale, queda la que tenías."))] : null,
      boot.map((m) => h("div.up-boot", h("p", h("b", m.id === "hmi" ? T("Falta reiniciar la máquina") : T`Falta reiniciar ${m.name || m.address}`), " ", T("para que empiece a usar lo que ya se instaló. Todo se apaga unos minutos y vuelve solo.")),
        twice(this, T("Reiniciar"), "tv-btn--sm", this._mcRun(m, "reiniciar"), { disabled: !!alone }))),
      items.length ? null : this.btn(looking ? T("Buscando…") : T("Buscar de nuevo"), "tv-btn--sm", () => { this.d.system.look(); for (const m of ms) if (!m.error && m.servicio && m.apt) this._mcRun(m, "mirar")(); }, { disabled: looking || !!alone }));
  };

  P.updatesBody = function (one) {
    const card = this.updatesCard();
    if (!card) return one();
    const stuck = !this.d.system.versions().update.available;             // sin el servicio, lo que hay que hacer está en cada cosa
    return [card, stuck ? one() : h("div.up-one", this._upFold("one", T("Ver cada cosa por separado"), one))];
  };
}
