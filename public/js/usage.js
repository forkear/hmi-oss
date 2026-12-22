/* ============================================================
   CONSUMO — tokens, modelos y resultados (TeamView)
   El mismo tablero para el equipo (Más → Estadísticas), un proyecto (pestaña Consumo) y un agente (pestaña Consumo).
   También «Cuánto piensa» en los ajustes de cada agente. Los datos los arma hmi/usage.py.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";

const RANGES = [[7, T("7 días")], [30, T("30 días")], [0, T("Todo")]];
const FRESH = 20000;          // ms: pasado esto, al volver a la pantalla se pide de nuevo
const dec = (n, d = 1) => n.toLocaleString(LOCALE, { maximumFractionDigits: d });
/** 3451708 → «3,5 M» · 80604 → «81 mil» */
export const tokens = (n) => (n >= 1e6 ? `${dec(n / 1e6, n >= 1e8 ? 0 : 1)} M` : n >= 1e4 ? T`${dec(n / 1e3, 0)} mil` : n >= 1e3 ? T`${dec(n / 1e3)} mil` : String(n || 0));
const exact = (n) => Number(n || 0).toLocaleString(LOCALE);
const pct = (a, b) => (b ? Math.round((a / b) * 100) : 0);
const money = (n) => `US$ ${n >= 1 ? dec(n, 2) : n.toLocaleString(LOCALE, { maximumSignificantDigits: 2 })}`;
const shortModel = (m) => m.split("/").slice(1).join("/").replace(/\.gguf$/i, "").replace(/-0000\d-of-0000\d$/i, "") || m;
const dayDate = (d) => { const x = new Date(d * 864e5); return `${x.getUTCDate()}/${x.getUTCMonth() + 1}`; };
const spent = (g) => g.input + g.output;
const EFFORT = { off: T("sin pensar"), minimal: T("mínimo"), low: T("poco"), medium: T("medio"), high: T("mucho"), xhigh: T("muchísimo"), max: T("máximo") };
const duration = (min) => (min >= 90 ? `${dec(min / 60)} h` : `${dec(min, 0)} min`);

/** Agrega el consumo a TeamView. `k`: piezas de team.js. */
export function installUsage(TeamView, k) {
  const { h, svg, display } = k;
  const P = TeamView.prototype;

  P.setUsage = function (m) { (this.usage ??= new Map()).set(m.key, { ...m, got: Date.now() }); this._soft(); };
  P.setEffort = function (m) {
    this.effortBusy = "";
    if (m.error) this.d.toast(T`No se pudo: ${m.error}.`, 5000);
    else { (this.effort ??= new Map()).set(m.agent, m); if (m.message) this.d.toast(m.message, 4000); }
    if (this.screen.kind === "agent") this.render();
  };

  /** Los datos de ese alcance y período; los pide si faltan o quedaron viejos. */
  P._usage = function (scope) {
    this.usageDays ??= 30;
    const days = scope.slug ? 0 : this.usageDays;              // un proyecto se mira entero, de principio a fin
    const key = `${scope.slug || ""}|${scope.agent || ""}|${days}`;
    const have = this.usage?.get(key);
    this._usageAsked ??= new Map();
    if ((!have || Date.now() - have.got > FRESH) && Date.now() - (this._usageAsked.get(key) || 0) > FRESH) {
      this._usageAsked.set(key, Date.now());
      this.d.send({ type: "usage", key, ...scope, days, tz: new Date().getTimezoneOffset() });
    }
    return have;
  };

  P._usageRange = function () {
    return h("div.tv-filter.tv-use__range", { role: "group", "aria-label": T("Período") }, RANGES.map(([d, label]) =>
      h("button.tv-fchip", { type: "button", "aria-pressed": String((this.usageDays ?? 30) === d), on: { click: () => { this.usageDays = d; this.render(); } } }, label)));
  };

  /** Columnas por día (o semana): lo leído abajo, lo escrito arriba. Tocar o pasar por una columna muestra sus números. */
  P._usageTime = function (series) {
    const pts = series.points;
    if (pts.length < 2) return null;
    const top = Math.max(...pts.map(spent), 1), W = 640, H = 150, step = W / pts.length, bar = Math.min(28, Math.max(2, step - 2));
    const read = h("p.tv-use__read", { "aria-live": "polite" }), idle = T("Tocá una columna para ver sus números.");
    const say = (p) => { read.textContent = p ? T`${series.step === 7 ? T("Semana del ") : ""}${dayDate(p.day)}: leyó ${tokens(p.input)} · escribió ${tokens(p.output)}` : idle; };
    say(null);
    const cols = pts.map((p, i) => {
      const x = i * step + (step - bar) / 2, a = (p.input / top) * H, b = (p.output / top) * H, gap = a > 3 && b > 3 ? 2 : 0;
      const rect = (cls, y, hh) => (hh > 0 ? `<rect class="${cls}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bar.toFixed(1)}" height="${Math.max(1, hh).toFixed(1)}" rx="${Math.min(3, bar / 3).toFixed(1)}"/>` : "");
      return `<g data-i="${i}"><rect class="hit" x="${(i * step).toFixed(1)}" y="0" width="${step.toFixed(1)}" height="${H}"/>${rect("is-in", H - a, a)}${rect("is-out", H - a - b, b - gap)}</g>`;
    }).join("");
    const plot = h("div.tv-use__plot", { role: "img", "aria-label": T`Tokens por ${series.step === 7 ? T("semana") : T("día")}, del ${dayDate(pts[0].day)} al ${dayDate(pts.at(-1).day)}. El máximo fue ${tokens(top)}.`,
      html: `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><line x1="0" x2="${W}" y1="${H / 2}" y2="${H / 2}"/><line x1="0" x2="${W}" y1="0.5" y2="0.5"/><line x1="0" x2="${W}" y1="${H - 0.5}" y2="${H - 0.5}"/>${cols}</svg>` });
    const pick = (e) => {
      const g = e.target.closest?.("[data-i]");
      plot.querySelectorAll(".is-on").forEach((x) => x.classList.remove("is-on"));
      if (g) g.classList.add("is-on");
      say(g ? pts[Number(g.dataset.i)] : null);
    };
    plot.addEventListener("pointermove", pick);
    plot.addEventListener("pointerdown", pick);
    plot.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") pick({ target: plot }); });
    return h("div.tv-chart",
      h("h4.tv-sublabel", series.step === 7 ? T("Por semana") : T("Por día")),
      h("div.tv-legend", h("span.tv-legend__i", h("i.is-in"), T("Leyó (texto nuevo)")), h("span.tv-legend__i", h("i.is-out"), T("Escribió"))),
      h("div.tv-use__frame", h("span.tv-use__y", tokens(top)), h("span.tv-use__y.is-mid", tokens(top / 2)), plot),
      pts.length <= 7 ? h("div.tv-use__x.is-each", pts.map((p) => h("span", dayDate(p.day)))) : h("div.tv-use__x", h("span", dayDate(pts[0].day)), h("span", dayDate(pts[Math.floor(pts.length / 2)].day)), h("span", dayDate(pts.at(-1).day))),
      read);
  };

  /** Barras horizontales con una sola medida (leído + escrito). */
  P._usageBars = function (title, rows, name, on = null, hint = "") {
    if (!rows.length) return null;
    const top = Math.max(...rows.map(spent), 1), key = `use:${title}`;
    const row = (r) => {
      const go = on?.(r);
      return h(go ? "button.tv-hbar.tv-use__bar" : "div.tv-hbar.tv-use__bar", { ...(go ? { type: "button", on: { click: go } } : {}), title: T`Leyó ${exact(r.input)} · escribió ${exact(r.output)} · releyó ${exact(r.cached)}` },
        h("span.tv-hbar__name", name(r)),
        h("span.tv-hbar__track", h("i.is-in", { style: `width:${(r.input / top) * 100}%` }), h("i.is-out", { style: `width:${(r.output / top) * 100}%` })),
        h("span.tv-hbar__val", tokens(spent(r))));
    };
    return h("div.tv-chart", h("h4.tv-sublabel", title), hint ? h("p.tv-hint", hint) : null, this.paged(rows, key, 8, row));
  };

  const kpi = (v, label, tone = "") => h(`div.tv-kpi${tone}`, h("b", v), h("small", label));
  P._modelName = function (m) { return `${shortModel(m.model)}${m.effort ? T` · piensa ${EFFORT[m.effort] || m.effort}` : ""}`; };

  /** Cada modelo con cómo le fue. `all`: también los que no hicieron tareas. */
  P._usageModels = function (u) {
    const rows = u.models.filter((m) => m.tasks);
    if (!rows.length) return [this.empty(T("Todavía no hay tareas terminadas para comparar modelos."))];
    const best = (f, low) => { const ok = rows.filter((m) => !m.few && f(m) != null); if (ok.length < 2) return null; return ok.reduce((a, b) => ((low ? f(b) < f(a) : f(b) > f(a)) ? b : a)); };
    const wins = [[best((m) => pct(m.first, m.tried)), T("Más tareas bien a la primera")], [best((m) => m.minutes, true), T("El más rápido")], [best((m) => m.per_task, true), T("El que menos gasta por tarea")]];
    return [
      h("p.tv-hint", T("Mirá primero cuántas salen bien a la primera: un modelo que gasta poco pero hay que corregir termina costando más.")),
      ...rows.map((m) => h("div.tv-card.tv-use__model",
        h("p.tv-use__mname", h("b", shortModel(m.model)), h("small", `${m.server || m.model.split("/")[0]}${m.effort ? T` · piensa ${EFFORT[m.effort] || m.effort}` : ""}`)),
        h("div.tv-kpis",
          kpi(m.tried ? `${pct(m.first, m.tried)} %` : "–", T("bien a la primera"), ".is-ok"),
          kpi(m.minutes != null ? dec(m.minutes) : "–", T("min por tarea")),
          kpi(m.per_task != null ? tokens(m.per_task) : "–", T("tokens por tarea")),
          kpi(String(m.tasks), m.tasks === 1 ? T("tarea") : T("tareas"))),
        h("p.tv-hint", [`${m.loops} ${m.loops === 1 ? T("bucle") : T("bucles")}`, `${m.blocked} ${m.blocked === 1 ? T("bloqueo") : T("bloqueos")}`,
          m.failed ? `${m.failed} ${m.failed === 1 ? T("falló") : T("fallaron")}` : "", m.cost ? T`${money(m.cost)} en total` : ""].filter(Boolean).join(" · ")),
        ...wins.filter(([w]) => w === m).map(([, t]) => h("span.tv-chip.tv-chip--done", t)),
        m.few ? h("p.tv-hint.tv-use__few", T`Con ${m.tasks} ${m.tasks === 1 ? T("tarea") : T("tareas")} todavía no alcanza para sacar conclusiones.`) : null)),
      rows.length === 1 ? h("p.tv-hint", T("Hay un solo modelo con tareas. Para comparar, dale otro modelo (u otro nivel de «Cuánto piensa») a un agente y encargale tareas parecidas.")) : null,
      h("p.tv-hint", T("Minutos y tokens son el valor del medio (la mitad de las tareas está por debajo). Las tareas que pausaste no cuentan como error.")),
    ];
  };

  P._usageTable = function (u) {
    const groups = [[T("Agente"), u.agents, (r) => this._who(r.key)], [T("Proyecto"), u.projects, (r) => r.name], [T("Modelo"), u.models, (r) => this._modelName(r)], [T("Para qué"), u.kinds, (r) => r.label]];
    return h("details.tv-use__table", h("summary", T("Ver todos los números")),
      ...groups.filter(([, rows]) => rows.length).map(([title, rows, name]) => h("div.tv-use__scroll", h("table",
        h("thead", h("tr", [title, T("Leyó"), T("Escribió"), T("Releyó"), T("Llamadas")].map((t) => h("th", t)))),
        h("tbody", rows.map((r) => h("tr", h("td", name(r)), [r.input, r.output, r.cached, r.calls].map((n) => h("td", exact(n))))))))));
  };
  P._who = function (id) { const p = id === "default" ? this.people.find((x) => x.main) : this.person(id); return p ? display(p) : T`${id[0].toUpperCase()}${id.slice(1)} (ya no está)`; };

  /** El tablero. scope: {} todo el equipo · {slug} un proyecto · {agent} un agente. */
  P.usageBoard = function (scope = {}) {
    const u = this._usage(scope), range = scope.slug ? null : this._usageRange();
    if (!u) return [range, h("p.tv-hint", T("Sumando…"))];
    const t = u.total;
    if (!t.calls) return [range, this.empty(scope.slug ? T("Este proyecto todavía no usó ningún modelo.") : T("Sin consumo en este período."))];
    const { tasks } = u;
    return [
      range,
      h("div.tv-kpis.tv-use__kpis",
        kpi(tokens(t.input), T("leyó")), kpi(tokens(t.output), T("escribió")), kpi(tokens(t.cached), T("releyó")),
        t.cost ? kpi(money(t.cost), T("costo")) : kpi(String(tasks.done), tasks.done === 1 ? T("tarea hecha") : T("tareas hechas"), ".is-ok")),
      h("p.tv-hint", T("Son tokens: pedacitos de palabra, la medida que usan los modelos. «Releyó» es el mismo texto que se reenvía en cada paso: el modelo ya lo tiene y cuesta mucho menos, por eso va aparte.")),
      scope.slug && tasks.tried ? h("div.tv-card.tv-nowcard",
        h("p.tv-nowcard__title", T("Balance")),
        h("p", T`${tasks.done} de ${tasks.tried} ${tasks.tried === 1 ? T("tarea terminada") : T("tareas terminadas")} · ${duration(tasks.minutes)} de trabajo`),
        h("p.tv-hint", T`Con ${u.models.filter((m) => m.tasks).map((m) => this._modelName(m)).join(", ") || T("ningún modelo registrado")}.`)) : null,
      this._usageTime(u.series),
      scope.agent ? null : this._usageBars(T("Por agente"), u.agents, (r) => this._who(r.key), (r) => (this.person(r.key) && r.key !== "default" ? () => { this.agentTab ??= new Map(); this.agentTab.set(r.key, "usage"); this.push({ kind: "agent", id: r.key }); } : null)),
      scope.slug ? null : this._usageBars(T("Por proyecto"), u.projects, (r) => r.name, (r) => (r.exists ? () => { this.projectTab.set(r.key, "usage"); this.push({ kind: "project", id: r.key }); } : null)),
      u.models.length > 1 ? this._usageBars(T("Por modelo"), u.models, (r) => this._modelName(r)) : null,
      scope.agent || u.kinds.length < 2 ? null : this._usageBars(T("Para qué"), u.kinds, (r) => r.label),
      scope.slug || scope.agent ? this.section(u.models.filter((m) => m.tasks).length > 1 ? T("Cómo le fue a cada modelo") : T("Cómo le fue al modelo"), ...this._usageModels(u)) : null,
      u.top.length ? this.section(T("Las tareas que más gastaron"), h("div.tv-list", u.top.map((x) => h("button.tv-row", { type: "button", on: { click: () => this.push({ kind: "task", id: x.task }) } },
        h("span.tv-row__main", h("span.tv-row__title", x.title || x.task), h("span.tv-row__meta", T`leyó ${tokens(x.input)} · escribió ${tokens(x.output)}`)), h("span.tv-chev", { html: svg("chev") }))))) : null,
      this._usageTable(u),
    ];
  };

  /** Más → Estadísticas: consumo, modelos y la configuración (memoria y servidor) de siempre. */
  P.statsPage = function () {
    const tab = this.statsTab || "usage";
    const seg = h("div.tv-seg", { role: "tablist" }, [["usage", T("Consumo")], ["models", T("Modelos")], ["config", T("Configuración")]].map(([id, label]) =>
      h("button", { type: "button", role: "tab", "aria-selected": String(tab === id), on: { click: () => { this.statsTab = id; this.renderTab(); } } }, label)));
    let content;
    if (tab === "config") content = this.statsSection();
    else if (tab === "models") { const u = this._usage({}); content = [this._usageRange(), ...(u ? this._usageModels(u) : [h("p.tv-hint", T("Sumando…"))])]; }
    else content = this.usageBoard();
    return { title: T("Estadísticas del equipo"), body: [seg, ...[content].flat()].filter(Boolean), action: this.helpBtn("equipo", "22-consumo-modelos-y-cuanto-piensa-cada-agente") };
  };

  /** Ajustes del agente: cuánto piensa antes de contestar. Solo los niveles que su modelo acepta. */
  P.agentEffort = function (p) {
    const st = this.effort?.get(p.id);
    if (!st || (p.programs && st.model !== p.programs)) {
      this._effortAsked ??= new Map();
      if (this._effortAsked.get(p.id) !== (p.programs || "")) { this._effortAsked.set(p.id, p.programs || ""); this.d.send({ type: "agent_effort", agent: p.id }); }
      if (!st) return this.section(T("Cuánto piensa"), h("p.tv-hint", T("Consultando al modelo…")));
    }
    if (st.options.length < 2) return this.section(T("Cuánto piensa"), h("p.tv-hint", T("Su modelo no informa niveles para elegir: piensa como viene.")));
    const cur = st.options.some((o) => o.id === st.level) ? st.level : "";
    const normal = st.options.find((o) => !o.id);
    return this.section(T("Cuánto piensa"),
      h("p.tv-hint", T("Pensar más ayuda en lo difícil, pero tarda y gasta más. Para cambios simples suele alcanzar con poco.")),
      h("div.tv-pick.tv-use__effort", { role: "group", "aria-label": T`Cuánto piensa ${display(p)}` }, st.options.map((o) => h("button.tv-option", { type: "button", "aria-pressed": String(cur === o.id),
        disabled: !!this.effortBusy || !can("agent_effort_set"),
        on: { click: () => { if (o.id === cur) return; this.effortBusy = p.id; this.d.send({ type: "agent_effort_set", agent: p.id, level: o.id }); this.render(); } } }, h("b", o.label)))),
      h("p.tv-hint", T`${normal?.same ? T`En Normal, este modelo piensa «${normal.same.toLowerCase()}». ` : ""}Son los niveles que acepta su modelo; si lo cambiás por uno que no tenga el elegido, trabaja en Normal.`));
  };
}
