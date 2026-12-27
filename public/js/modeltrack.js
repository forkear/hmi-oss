/* ============================================================
   SEGUIMIENTO — con qué modelo trabajó un agente y por qué cambió (TeamView, pestaña de cada agente)
   Se dibuja como la historia de un repositorio Git, de lo más nuevo a lo más viejo: la línea principal es el modelo
   que tiene elegido; cuando otro lo reemplaza sale una rama, y al volver se une. Los datos los arma hmi/model_log.py.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { tokens } from "./usage.js";
import { mainName } from "./names.js";
import { skeleton } from "./skeleton.js";

const FRESH = 15000;
const COLORS = 5;                 // del sexto modelo en adelante comparten el gris (.is-c5)
const CAUSE = { quota: T("Sin cupo"), limit: T("Tope del día"), balance: T("Sin saldo"), key: T("Clave rechazada"),
  context: T("Poco contexto"), down: T("No respondía"), none: T("Se detuvo"),
  busy: T("Servidor ocupado"), stuck: T("Se repetía el error") };

const day = (d) => { const a = new Date(), b = new Date(a); b.setDate(a.getDate() - 1);
  return d.toDateString() === a.toDateString() ? T("hoy") : d.toDateString() === b.toDateString() ? T("ayer") : d.toLocaleDateString(LOCALE, { day: "numeric", month: "short" }); };
const hour = (d) => d.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const capital = (t) => (t ? t[0].toUpperCase() + t.slice(1) : "");
function span(from, to) {
  const a = new Date(from * 1000), b = to && new Date(to * 1000);
  return `${day(a)} ${hour(a)} → ${!b ? T("ahora") : b.toDateString() === a.toDateString() ? hour(b) : `${day(b)} ${hour(b)}`}`;
}

export function installModelTrack(TeamView, k) {
  const { h, svg } = k;
  const P = TeamView.prototype;

  P.setModelLog = function (m) { (this.modelLog ??= new Map()).set(m.key, { ...m, got: Date.now() }); this._soft(); };

  P._modelLog = function (agent) {
    this.usageDays ??= 30;
    const key = `${agent}|${this.usageDays}`, have = this.modelLog?.get(key);
    this._modelLogAsked ??= new Map();
    if ((!have || Date.now() - have.got > FRESH) && Date.now() - (this._modelLogAsked.get(key) || 0) > FRESH) {
      this._modelLogAsked.set(key, Date.now());
      this.d.send({ type: "model_log", key, agent, days: this.usageDays });
    }
    return have;
  };

  const where = (m) => (m.local ? m.server || T("local") : T("internet"));

  /** Por qué está con ese modelo, en una frase. */
  function reason(s) {
    switch (s.kind) {
      case "start": return T("Era el elegido cuando se empezó a anotar.");
      case "choice": return s.who ? T`Lo eligió ${s.who}.` : T("Cambió el modelo elegido.");
      case "asked": return s.who ? T`Lo cambió ${mainName()}, a pedido de ${s.who}.` : T`Lo cambió ${mainName()}.`;
      case "spread": return s.who ? T`${s.who} repartió el equipo entre los servidores.` : T("Se repartió el equipo entre los servidores.");
      case "default": return s.who ? T`${s.who} cambió el modelo predeterminado del equipo.` : T("Cambió el modelo predeterminado del equipo.");
      case "task": return T("La tarea pedía este modelo.");
      case "back": return T("Volvió a su modelo elegido.");
      case "past": return T("De antes de anotar los cambios: se sabe qué modelo usó, no por qué.");
      case "none": return T`${capital(s.why) || T("Su modelo no atendía")}. No había otro para seguir.`;
      case "busy": case "stuck": return `${capital(s.why)}.`;
      default: if (!s.side) return T`El modelo que pedía la tarea no atendía: ${s.why || T("sin respuesta")}.`;
        return s.why ? T`Reemplaza a ${s.chosen}: ${s.why}.` : T`Reemplaza a ${s.chosen}, que no atendía.`;
    }
  }

  P.modelTrack = function (p) {
    const u = this._modelLog(p.id), range = this._usageRange();
    if (!u) return [range, skeleton("items", 4)];
    if (!u.items.length) return [range, this.empty(T("Todavía no hay cambios de modelo anotados."))];
    const color = (model) => `.is-c${Math.min(COLORS, Math.max(0, u.order.indexOf(model)))}`;
    const calls = u.models.reduce((n, m) => n + m.calls, 0);
    const share = (m) => { const n = Math.round((m.calls / calls) * 100); return n < 1 ? "<1 %" : `${n} %`; };

    const summary = calls ? h("div.tv-chart",
      h("h4.tv-sublabel", T("Cuánto trabajó con cada uno")),
      h("div.tk-bar", { "aria-hidden": "true" }, u.models.map((m) => h(`i${color(m.model)}`, { style: `flex-grow:${m.calls}` }))),
      h("div.tk-legend", u.models.map((m) => h("div.tk-legend__i", h(`i${color(m.model)}`), h("span", h("b", m.name), ` · ${where(m)}`), h("em", share(m)))))) : null;

    const row = (s) => {
      const i = u.items.indexOf(s), older = u.items[i + 1];
      const lane = s.side ? 1 : 0, below = older ? (older.side ? 1 : 0) : null, c = color(s.model);
      const line = (cls, col = "") => h(`i.tk-line.${cls}${col}`);
      const graph = h("span.tk-graph", { "aria-hidden": "true" },
        s.side ? line("is-main.is-idle") : null,                                              // el elegido sigue ahí, sin uso
        i > 0 || !s.until ? line(`is-up.is-l${lane}`, c) : null,
        below === null ? null : below === lane ? line(`is-down.is-l${lane}`, color(older.model)) : [
          h(`span.tk-curve${color(older.side ? older.model : s.model)}`, { html: `<svg viewBox="0 0 20 28"><path d="${lane ? "M18 0C18 16 2 12 2 28" : "M2 0C2 16 18 12 18 28"}"/></svg>` }),
          older.side ? line("is-main.is-low.is-idle") : line("is-rest.is-l0", color(older.model)),
          older.side ? line("is-rest.is-l1", color(older.model)) : null],
        h(`i.tk-dot.is-l${lane}${c}${s.until ? "" : ".is-now"}${s.kind === "none" ? ".is-stop" : ""}`));
      return h("div.tk-row", graph, h("div.tk-main",
        h("p.tk-top", h("b", s.name), CAUSE[s.kind] ? h(`span.tk-cause${s.kind === "none" ? ".is-bad" : ""}`, CAUSE[s.kind]) : null),
        h("p.tk-when", span(s.at, s.until), ` · ${where(s)}`),
        h("p.tk-why", reason(s)),
        s.kind === "none" && !s.calls ? null : h("p.tk-when", s.calls ? T`${s.calls.toLocaleString(LOCALE)} pedidos · ${tokens(s.tokens)} tokens` : s.until ? T("No llegó a usarlo.") : T("Todavía no lo usó.")),
        s.task && s.kind !== "past" ? h("button.tv-link.tk-task", { type: "button", on: { click: () => this.push({ kind: "task", id: s.task }) } }, s.title || s.task, h("span.tv-chev", { html: svg("chev") })) : null));
    };
    return [range, summary,
      h("div.tv-chart", h("h4.tv-sublabel", T("Cambios de modelo")),
        h("p.tv-hint", T("La línea de la izquierda es el modelo elegido. Cuando otro lo reemplaza, se abre una rama.")),
        this.paged(u.items, `track:${p.id}:${u.days}`, 15, row))];
  };
}
