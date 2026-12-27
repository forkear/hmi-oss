/* ============================================================
   EQUIPO (portada) — Organigrama · Rendimiento · Consejos (TeamView)
   El organigrama sale de los datos del equipo; lo demás lo arma hmi/team_stats.py.
   Sin puntaje único a propósito: se compara dentro de cada rol, y solo con tareas suficientes.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";
import { roleIcon, roleOf } from "./roles.js";

const FRESH = 20000;          // ms: pasado esto, se piden de nuevo
const GROUPS = [["role", T("Rol")], ["model", T("Modelo")], ["project", T("Proyecto")]];
const QUEUED = ["ready", "todo", "scheduled"];
const dayDate = (d) => { const x = new Date(d * 864e5); return `${x.getUTCDate()}/${x.getUTCMonth() + 1}`; };
const mins = (m) => (m == null ? "–" : m >= 90 ? `${(m / 60).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} h` : m < 1 ? "< 1 min" : `${Math.round(m)} min`);
const rate = (a) => (a.tried ? Math.round((a.first / a.tried) * 100) : 0);
const doneText = (n) => `${n} ${n === 1 ? T("tarea hecha") : T("tareas hechas")}`;
/** Por qué ordenar: [id, nombre, valor (null: no hay con qué comparar), texto, ¿menos es mejor?] */
const METRICS = [
  ["done", T("Terminadas"), (a) => a.done, (a) => String(a.done)],
  ["first", T("A la primera"), (a) => (a.few ? null : rate(a)), (a) => (a.few ? T`${a.first} de ${a.tried}` : `${rate(a)}%`)],
  ["minutes", T("Tiempo"), (a) => a.minutes, (a) => mins(a.minutes), true],
  ["stuck", T("Trabas"), (a) => a.stuck, (a) => String(a.stuck), true],
];
const NONE = { done: 0, tried: 0, first: 0, stuck: 0, minutes: null, last: 0, few: true };

/** Agrega la portada del equipo a TeamView. `k`: piezas de team.js. */
export function installCrew(TeamView, k) {
  const { h, svg, display, ago } = k;
  const P = TeamView.prototype;

  P.setTeamStats = function (m) { (this.crewStats ??= new Map()).set(m.days, { ...m, got: Date.now() }); this._soft(); };

  P._crewStats = function () {
    const days = this.usageDays ??= 30, have = this.crewStats?.get(days);
    this._crewAsked ??= new Map();
    if ((!have || Date.now() - have.got > FRESH) && Date.now() - (this._crewAsked.get(days) || 0) > FRESH) {
      this._crewAsked.set(days, Date.now());
      this.d.send({ type: "team_stats", days, tz: new Date().getTimezoneOffset() });
    }
    return have;
  };

  /** Ficha de un agente en la pestaña pedida. */
  P._openAgent = function (id, tab) { (this.agentTab ??= new Map()).set(id, tab); this.push({ kind: "agent", id }); };

  P.crewTabs = function () {
    const st = this._crewStats(), n = st?.advice?.length || 0, tab = this.crewTab || "org";
    return h("div.tv-seg", { role: "tablist", "aria-label": T("Secciones del equipo") },
      [["org", T("Organigrama")], ["perf", T("Rendimiento")], ["tips", T`Consejos${n ? ` ${n}` : ""}`]].map(([id, label]) =>
        h("button", { type: "button", role: "tab", "aria-selected": String(tab === id), on: { click: () => { this.crewTab = id; this.renderTab(); } } }, label)));
  };

  // ------------------------------------------------------------ Organigrama
  /** El agente principal, arriba y más grande, con lo que pasa ahora en el equipo. */
  P._leadCard = function (p) {
    const same = (x) => !!x.runs?.model && x.runs.model === p.runs?.model && x.runs.server === p.runs?.server;
    const now = new Date(), today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000;
    const all = this.allTasks, cell = (n, label, status, cls = "") => h(`button.tv-kpi${n ? cls : ""}`, { type: "button",
      on: { click: () => { this.filter = { status, agent: "" }; this.go("tasks"); } } }, h("b", String(n)), h("small", label));
    return h("div.org-lead",
      h("button.org-lead__top", { type: "button", on: { click: () => this.push({ kind: "agent", id: p.id }) } },
        this.avatar(p, "xl"),
        h("span.ag__main", h("b.org-lead__name", display(p)), h("span.org-lead__role", T("Líder del equipo")),
          p.runs?.model ? h(`span.ag__runs.is-${p.runs.state}`, h("i", p.runs.local ? T("Local") : T("Internet")), h("span", [p.runs.model, p.runs.note].filter(Boolean).join(" · "))) : null,
          this.subagents.length > 1 && this.subagents.every(same) ? h("span.org-lead__all", T("Todo el equipo trabaja con ese modelo.")) : null),
        h("span.tv-chev", { html: svg("chev") })),
      h("div.tv-kpis",
        cell(this.subagents.filter((x) => x.current).length, T("trabajando"), "active", ".is-now"),
        cell(all.filter((t) => QUEUED.includes(t.status)).length, T("en cola"), "active"),
        cell(this.waiting(), T("esperan tu decisión"), "active", ".is-ask"),
        cell(all.filter((t) => t.status === "done" && t.completed >= today).length, T("hechas hoy"), "done", ".is-ok")));
  };

  /** [{key, head, people}] según cómo se quiera agrupar. */
  P._crewGroups = function (by) {
    const out = new Map(), add = (key, head, p) => { if (!out.has(key)) out.set(key, { key, head, people: [] }); if (p) out.get(key).people.push(p); };
    const title = (icon, text, note) => h("span.org-h", h("span.tv-rolei", { html: icon }), h("b", text), note ? h("small", note) : null);
    if (by === "model") {
      for (const p of this.subagents) {
        const r = p.runs || {}, model = r.model || "";
        add(`${model}|${r.server || ""}`, title(svg("server"), model || T("Sin modelo"), model ? [r.local ? T("Local") : T("Internet"), r.server].filter(Boolean).join(" · ") : null), p);
      }
      return [...out.values()].sort((a, b) => b.people.length - a.people.length);
    }
    if (by === "project") {
      const placed = new Set();
      for (const x of (this.data.projects || []).filter((x) => !x.archived)) {
        add(x.slug, this.projectLink(x.slug));
        for (const id of this.crew(x.slug)) { const p = this.person(id); if (p && !p.main) { add(x.slug, null, p); placed.add(id); } }
      }
      for (const p of this.subagents) if (!placed.has(p.id)) add("", title(svg("folder"), T("Sin proyecto")), p);
      return [...out.values()];
    }
    for (const p of this.subagents) add(`${p.class}|${roleOf(p)}`, title(roleIcon(p.class), roleOf(p)), p);
    return [...out.values()].sort((a, b) => b.people.length - a.people.length);
  };

  P._orgChart = function () {
    const main = this.people.find((p) => p.main), by = this.crewBy ??= this.d.store?.get("crewBy", "role") || "role";
    const queued = (id) => this.allTasks.filter((t) => t.assignee === id && QUEUED.includes(t.status)).length;
    // por proyecto un agente se repite en varios: va en chico, para que entren todos
    // el modelo se dice una vez (en la tarjeta del líder) y, en las filas, solo el de quien usa otro
    const lead = main?.runs || {}, usual = (p) => !!p.runs?.model && p.runs.model === lead.model && p.runs.server === lead.server;
    const chip = (p) => h("button.tv-fchip", { type: "button", on: { click: () => this.push({ kind: "agent", id: p.id }) } }, this.avatar(p, "xs"), display(p));
    const group = (g) => h("section.org-g", h("div.org-g__h", g.head, h("em", String(g.people.length))),
      by === "project" ? h("div.org-chips", g.people.length ? g.people.map(chip) : h("p.tv-hint", T("Nadie todavía.")))
        : h("div.tv-list", g.people.map((p) => this.agentRow(p, queued(p.id), { role: by !== "role", model: by !== "model" && !usual(p) }))));
    return [
      main ? this._leadCard(main) : null,
      this.subagents.length ? h("div.tv-filter.org-by", { role: "group", "aria-label": T("Agrupar por") }, h("span.tv-filter__label", T("Agrupar por")),
        GROUPS.map(([id, label]) => h("button.tv-fchip", { type: "button", "aria-pressed": String(by === id),
          on: { click: () => { this.crewBy = id; this.d.store?.set("crewBy", id); this.render(); } } }, label))) : null,
      this.subagents.length ? h("div.org-tree", this._crewGroups(by).map(group))
        : this.empty(T("Todavía no hay subagentes. Creá uno primero.")),
    ];
  };

  // ------------------------------------------------------------ Rendimiento
  /** Tareas terminadas por día (o semana): una sola medida, un solo color. */
  P._doneChart = function (series) {
    const pts = series.points;
    if (pts.length < 2) return null;
    const week = series.step === 7, top = Math.max(...pts.map((p) => p.n), 1), W = 640, H = 150, step = W / pts.length, bar = Math.min(24, Math.max(2, step - 2));
    const read = h("p.tv-use__read", { "aria-live": "polite" });
    const say = (p) => { read.textContent = p ? `${week ? T("Semana del ") : ""}${dayDate(p.day)}: ${doneText(p.n)}` : T("Tocá una columna para ver sus números."); };
    say(null);
    const cols = pts.map((p, i) => {
      const x = i * step + (step - bar) / 2, y = H - (p.n / top) * H, r = Math.min(4, bar / 2, H - y);
      const shape = p.n ? `<path class="is-in" d="M${x} ${H}V${y + r}Q${x} ${y} ${x + r} ${y}H${x + bar - r}Q${x + bar} ${y} ${x + bar} ${y + r}V${H}z"/>` : "";
      return `<g data-i="${i}"><rect class="hit" x="${i * step}" y="0" width="${step}" height="${H}"/>${shape}</g>`;
    }).join("");
    const label = week ? T("Tareas terminadas por semana") : T("Tareas terminadas por día");
    const plot = h("div.tv-use__plot", { role: "img", "aria-label": T`${label}, del ${dayDate(pts[0].day)} al ${dayDate(pts.at(-1).day)}. El máximo fue ${top}.`,
      html: `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><line x1="0" x2="${W}" y1="0.5" y2="0.5"/><line x1="0" x2="${W}" y1="${H - 0.5}" y2="${H - 0.5}"/>${cols}</svg>` });
    const pick = (e) => {
      const g = e.target.closest?.("[data-i]");
      plot.querySelectorAll(".is-on").forEach((x) => x.classList.remove("is-on"));
      g?.classList.add("is-on");
      say(g ? pts[Number(g.dataset.i)] : null);
    };
    plot.addEventListener("pointermove", pick);
    plot.addEventListener("pointerdown", pick);
    plot.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") pick({ target: plot }); });
    const ends = pts.length <= 7 ? pts : [pts[0], pts[Math.floor(pts.length / 2)], pts.at(-1)];
    return h("div.tv-chart", h("h4.tv-sublabel", label),
      h("div.tv-use__frame.org-frame", h("span.tv-use__y", String(top)), plot),
      h(`div.tv-use__x.org-x${pts.length <= 7 ? ".is-each" : ""}`, ends.map((p) => h("span", dayDate(p.day)))), read);
  };

  P._perfBoard = function () {
    const st = this._crewStats(), range = this._usageRange();
    if (!st) return [range, skeleton("tiles", 1, "text", 5)];
    const [mid, label, value, text, less] = METRICS.find(([id]) => id === (this.crewMetric || "done"));
    const of = (p) => st.agents[p.id] || NONE;
    const all = this.subagents.map((p) => value(of(p))).filter((v) => v != null), top = Math.max(...all, mid === "first" ? 100 : 1);
    const worked = (a) => a.done || a.tried || a.stuck;
    const row = (p) => {
      const a = of(p), v = worked(a) ? value(a) : null;
      const rest = !worked(a) ? (a.last ? T`Sin tareas en este período · última ${ago(a.last)}` : T("Todavía no hizo ninguna tarea"))
        : [mid !== "done" ? doneText(a.done) : null, mid !== "first" && a.tried ? T`${a.first} de ${a.tried} bien a la primera` : null,
          mid !== "minutes" && a.minutes != null ? mins(a.minutes) : null, mid !== "stuck" && a.stuck ? T`se trabó ${a.stuck}` : null].filter(Boolean).join(" · ");
      return h("button.org-perf", { type: "button", "aria-label": `${display(p)}: ${label} ${worked(a) ? text(a) : "–"}. ${rest}`, on: { click: () => this._openAgent(p.id, "models") } },
        this.avatar(p, "sm"),
        h("span.org-perf__m", h("span.org-perf__t", h("b", display(p)), h("span", worked(a) ? text(a) : "–")),
          h("span.tv-hbar__track", v ? h("i.is-in", { style: `width:${Math.max(1, (v / top) * 100)}%` }) : null),
          h("small", rest)));
    };
    const sorted = (list) => [...list].sort((a, b) => {
      const x = worked(of(a)) ? value(of(a)) : null, y = worked(of(b)) ? value(of(b)) : null;
      return x == null || y == null ? (x == null) - (y == null) : less ? x - y : y - x;
    });
    const groups = this._crewGroups("role"), few = mid === "first" && this.subagents.some((p) => worked(of(p)) && of(p).few);
    return [
      range,
      st.done ? this._doneChart(st.series) : h("p.tv-hint", T("Ninguna tarea terminada en este período.")),
      h("div.tv-filter.org-by", { role: "group", "aria-label": T("Comparar por") }, METRICS.map(([id, name]) => h("button.tv-fchip", { type: "button", "aria-pressed": String(id === mid),
        on: { click: () => { this.crewMetric = id; this.render(); } } }, name))),
      h("p.tv-hint", { minutes: T("Lo que tarda, por lo general, una tarea que termina bien. Menos no siempre es mejor: depende de qué se le pide."),
        stuck: T("Veces que se bloqueó, falló o se quedó dando vueltas."), first: T("Tareas que terminó en el primer intento."),
        done: T("Cada tarea cuenta una vez.") }[mid], " ", T("Se compara dentro de cada rol: trabajos distintos no se miden igual.")),
      few ? h("p.tv-hint", T("Con menos de 8 tareas todavía no alcanza para comparar: se muestra la cuenta, sin barra.")) : null,
      ...groups.map((g) => h("section.org-g", h("div.org-g__h", g.head), h("div.org-perfs", sorted(g.people).map(row)))),
      this.d.openStats ? this.btn(h("span", { html: svg("bars") }, " ", T("Ver el consumo de tokens")), "tv-btn--wide", () => this.d.openStats()) : null,
    ];
  };

  // ------------------------------------------------------------ Consejos
  P._tipText = function (a) {
    const name = (id) => { const p = this.person(id); return p ? display(p) : id; }, me = name(a.agent);
    return {
      model_bad: () => [T`${me} no puede trabajar`, a.why || T("Su modelo no está disponible."), T("Elegirle otro modelo"), "settings"],
      model_sub: () => [T`${me} trabaja con otro modelo`, T`Usa ${a.model} en lugar de ${a.wants}: ${a.why}. Cuando pueda, vuelve solo.`, T("Ver su modelo"), "settings"],
      loaded: () => [T`${me} tiene ${a.n} tareas esperando`, T`${name(a.to)} hace lo mismo y está libre: entrá a una tarea y tocá «Reasignar».`, T("Ver sus tareas"), "tasks"],
      peer: () => [T`A ${name(a.to)} le salen mejor a la primera`, T`${name(a.to)}: ${a.best}% bien a la primera. ${me}: ${a.rate}%. Para lo más difícil conviene ${name(a.to)}; a ${me} quizás le sirva otro modelo.`, T`Ver a ${me}`, "models"],
      never: () => [T`${me} nunca trabajó`, T("Dale una tarea de lo suyo o, si no lo necesitás, dalo de baja desde sus ajustes."), T`Ver a ${me}`, "settings"],
      idle: () => [T`${me} no trabaja hace ${a.days} días`, T("Si ya no lo necesitás, podés darlo de baja desde sus ajustes."), T`Ver a ${me}`, "settings"],
    }[a.kind]?.();
  };

  P._tipsBoard = function () {
    const st = this._crewStats();
    if (!st) return [skeleton("cards", 3)];
    const tips = st.advice.filter((a) => this.person(a.agent)).map((a) => [a, this._tipText(a)]).filter(([, t]) => t);
    if (!tips.length) return [this.empty(T("Todo en orden: no hay nada para mejorar por ahora."))];
    return [
      h("p.tv-hint", T("Salen de lo que hizo el equipo en los últimos 30 días. Decidís vos: nada cambia solo.")),
      h("div.tv-list", tips.map(([a, [title, text, go, tab]]) => h(`div.tv-card.org-tip${a.kind.startsWith("model") ? ".is-warn" : ""}`,
        this.avatar(this.person(a.agent), "sm"),
        h("div.org-tip__m", h("b", title), h("p", text), this.btn(go, "tv-btn--sm", () => this._openAgent(a.agent, tab)))))),
    ];
  };

  P.crewBoard = function () {
    return { perf: () => this._perfBoard(), tips: () => this._tipsBoard() }[this.crewTab]?.() || this._orgChart();
  };
}
