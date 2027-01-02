/* ============================================================
   LO QUE SABEMOS (hmi/knowledge.py) y TAREAS PROGRAMADAS (hmi/scheduled.py).
   Lo que sabemos es una libreta: lo que HMI entendió y pregunta, los documentos y los datos. Todo se lee, se corrige y se borra.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { mainName } from "./names.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const day = (t) => new Date(t * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "short", year: "numeric" });
const moment = (t) => new Date(t * 1000).toLocaleString(LOCALE, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export function installKnow(TeamView, { h }) {
  const P = TeamView.prototype;
  const chip = (text, kind = "") => h(`span.sy-chip${kind ? `.is-${kind}` : ""}`, text);
  const grp = (title, ...rows) => h("section.cfg-grp", title ? h("h3.more__label", title) : null, h("div.more__group.kn-list", rows));
  const go = (label, on, extra = {}) => h("button.sys-btn.sys-btn--go.cfg-wide", { type: "button", ...extra, on: { click: on } }, label);
  const at = (v, page) => v.isOpen && v.screen.kind === "settings" && v.page === page;
  const typing = (v) => v.root?.contains?.(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);

  // ------------------------------------------------------------ lo que sabemos

  P.knowAsk = function () { this.d.send({ type: "know" }); };
  P.onKnow = function (m) {
    if (m.error) this.d.toast(m.error, 8000);
    else if (m.done) this.d.toast(m.done, 5000);
    this._kn = { ...m, error: undefined, done: undefined };
    if (at(this, "know")) this.render();
  };
  P.knowChanged = function () { if (at(this, "know") && !typing(this)) this.knowAsk(); };
  P.onKnowFound = function (m) { this._knFound = m; if (at(this, "know")) this.render(); };
  const set = (v, x) => v.d.send({ type: "know_set", ...x });

  P._knUpload = async function (files) {
    for (const f of files) {
      this._knUp = f.name;
      this.render();
      try {
        const r = await fetch(`/api/saber?name=${encodeURIComponent(f.name)}&slug=${encodeURIComponent(this._knTo || "")}`, { method: "POST", body: f });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) this.d.toast(`${f.name}: ${d.error || T("no se pudo subir")}`, 9000);
      } catch { this.d.toast(T`${f.name}: se cortó la conexión. Probá de nuevo.`, 9000); }
    }
    this._knUp = "";
    this.knowAsk();
  };

  const belongs = (v, x) => (x.scope === "negocio" ? "" : v._kn.projects?.[x.scope.slice(9)] || x.scope.slice(9));

  /** A quién pertenece lo que se agrega: todo el negocio o un proyecto. */
  P._knWhere = function () {
    const list = Object.entries(this._kn.projects || {});
    if (!list.length) return null;
    return h("label.kn-where", h("span", T("Para")), h("select.tv-input", { on: { change: (e) => { this._knTo = e.target.value; } } },
      h("option", { value: "", selected: !this._knTo }, T("Todo el negocio")), list.map(([slug, name]) => h("option", { value: slug, selected: this._knTo === slug }, T`Solo «${name}»`))));
  };

  P._knAsked = function (x) {
    const fixing = this._knFix === x.id;
    const text = h("textarea.tv-input", { rows: 2, "aria-label": T("Corregir") }, x.text);
    return h("div.tv-card.kn-ask", h("small", T("Entendí esto. ¿Lo recuerdo?")), fixing ? text : h("p", x.text), x.before ? h("p.tv-hint", T`Reemplaza a: «${x.before}»`) : null,
      h("div.tv-actions", this.btn(fixing ? T("Guardar") : T("Sí"), "tv-btn--primary", () => { set(this, { do: "yes", id: x.id, ...(fixing ? { text: text.value } : {}) }); this._knFix = ""; }),
        fixing ? null : this.btn(T("Corregir"), "", () => { this._knFix = x.id; this.render(); }), this.btn("No", "", () => set(this, { do: "no", id: x.id }))));
  };

  P._knRow = function (x) {
    const open = this._knOpen === x.id, doc = x.kind === "documento", mine = can("know_set");
    const state = x.status === "leyendo" ? chip(T("Leyendo…")) : x.status === "problema" ? chip(T("Para revisar"), "bad") : doc && x.asked < x.parts ? chip(T`Estudiando ${Math.round(100 * x.asked / x.parts)} %`) : null;
    const sub = [belongs(this, x), doc && x.parts ? T`${x.parts} partes` : "", day(x.created)].filter(Boolean).join(" · ");
    const text = open && !doc && mine ? h("textarea.tv-input", { rows: 3, "aria-label": T("Corregir") }, x.text) : null;
    return h("div.sy-row", h("button.sy-row__top.sy-row__tap", { type: "button", "aria-expanded": String(open), on: { click: () => { this._knOpen = open ? "" : x.id; this._knSure = ""; this.render(); } } },
      h("span.sy-row__main", h("span.sy-row__t.kn-text", doc ? x.title : x.text), h("span.sy-row__s", sub)), state ? h("span.sy-row__r", state) : null),
    x.problem ? h("p.sy-note.is-bad", x.problem) : null,
    open && mine ? h("div.sy-below", text, h("div.tv-actions", text ? this.btn(T("Guardar"), "tv-btn--primary", () => { if (text.value.trim() !== x.text) set(this, { do: "edit", id: x.id, text: text.value }); this._knOpen = ""; }) : null,
      this.btn(this._knSure === x.id ? T("¿Seguro? Tocá de nuevo") : T("Borrar"), "tv-btn--danger", () => { if (this._knSure !== x.id) { this._knSure = x.id; return this.render(); } set(this, { do: "forget", id: x.id }); this._knOpen = ""; }))) : null);
  };

  P.vKnow = function () {
    const title = T("Lo que sabemos"), k = this._kn;
    if (!this._knLast || Date.now() - this._knLast > 4000) { this._knLast = Date.now(); this.knowAsk(); }
    if (!k) return { title, body: skeleton("cards", 3) };
    const mine = can("know_set"), asked = k.items.filter((x) => x.status === "propuesto"), docs = k.items.filter((x) => x.kind === "documento"),
      facts = k.items.filter((x) => x.kind === "dato" && x.status === "vale"), found = this._knFound;
    const business = facts.filter((x) => x.scope === "negocio"), rest = facts.filter((x) => x.scope !== "negocio"), more = this._knAll ? rest : rest.slice(0, 5);
    const file = h("input", { type: "file", multiple: true, hidden: true, accept: k.kinds.join(","), on: { change: (e) => this._knUpload([...e.target.files]) } });
    const fact = h("input.tv-input", { placeholder: T("Ej.: cerramos a las 20"), "aria-label": T("Un dato"), maxlength: 600 });
    const ask = h("input.tv-input", { value: found?.q || "", placeholder: T("Preguntá algo para ver qué encuentra"), "aria-label": T("Probar"), maxlength: 400 });
    return { title, body: [
      h("p.tv-hint", T("Tu negocio, tus normas y tu forma de trabajar. Lo tienen en cuenta cuando charlás y en cada proyecto.")),
      k.vectors ? null : h("p.iu-warn", T("Falta el buscador por significado: por ahora busca solo por palabras. Actualizá HMI.")),
      k.outside ? h("p.iu-warn", T("Tu modelo principal es de internet: las partes que use para contestar salen de tu casa.")) : null,
      mine && asked.length ? h("section.cfg-grp", asked.slice(0, 5).map((x) => this._knAsked(x))) : null,
      mine ? h("div.tv-card.kn-add", h("b", T("Agregar")), this._knWhere(), file,
        go(this._knUp ? T`Subiendo ${this._knUp}…` : T("Subir documentos"), () => file.click(), { disabled: !!this._knUp }), h("p.tv-hint", T("PDF, Word, texto o CSV. Quedan en esta máquina.")),
        h("form.kn-line", { on: { submit: (e) => { e.preventDefault(); if (fact.value.trim()) set(this, { do: "add", text: fact.value, slug: this._knTo || "" }); } } }, fact, h("button.tv-btn", { type: "submit" }, T("Anotar")))) : null,
      docs.length ? grp(T("Documentos"), docs.map((x) => this._knRow(x))) : null,
      business.length ? grp(T("Del negocio"), business.map((x) => this._knRow(x))) : null,
      rest.length ? grp(T("De los proyectos"), more.map((x) => this._knRow(x))) : null,
      rest.length > more.length ? h("button.sys-btn.cfg-wide", { type: "button", on: { click: () => { this._knAll = true; this.render(); } } }, T`Ver los ${rest.length}`) : null,
      docs.length || facts.length ? h("section.cfg-grp", h("h3.more__label", T("Probar")), h("form.kn-line", { on: { submit: (e) => { e.preventDefault(); this.d.send({ type: "know_find", q: ask.value, slug: "*" }); } } }, ask, h("button.tv-btn", { type: "submit" }, T("Buscar"))),
        found ? found.hits.length ? found.hits.map((x) => h("div.tv-card.kn-hit", h("p", x.text), h("small", x.from))) : h("p.tv-hint", T("No hay nada de eso: cuando no lo sabe, lo dice.")) : null)
        : asked.length ? null : h("p.tv-hint", T("Todavía no hay nada. Subí un procedimiento, una norma o una lista, o contale a tu agente cómo trabajan.")),
      h("p.tv-hint", T("Lo de cada persona va aparte, en Personas."))] };
  };

  // ------------------------------------------------------------ tareas programadas

  P.timedAsk = function () { this.d.send({ type: "timed" }); };
  P.onTimed = function (m) {
    if (m.error) this.d.toast(m.error, 8000);
    this._tm = m;
    if (m.made) { this._tmNew = null; this._tmOpen = m.made; }
    this._tmBusy = false;
    if (at(this, "timed")) this.render();
  };
  P.timedChanged = function () { if (at(this, "timed") && !this._tmNew) this.timedAsk(); };

  const DAYS = Array.from({ length: 7 }, (_, i) => new Date(2024, 0, 1 + i));       // un lunes
  const short = (i) => DAYS[i].toLocaleDateString(LOCALE, { weekday: "short" });
  const often = (w) => (w.at ? T("Una sola vez") : w.every ? (w.every % 1440 === 0 ? (w.every === 1440 ? T("Una vez por día") : T`Cada ${w.every / 1440} días`) : w.every % 60 === 0 ? (w.every === 60 ? T("Cada hora") : T`Cada ${w.every / 60} horas`) : T`Cada ${w.every} minutos`)
    : `${w.days.length === 7 ? T("Todos los días") : w.days.map(short).join(", ")} · ${w.hour}`);

  P._tmRow = function (x) {
    const open = this._tmOpen === x.id, doing = (act) => () => { this._tmBusy = act === "run"; this.d.send({ type: "timed_set", do: act, id: x.id }); this.render(); };
    return h("div.sy-row", h("button.sy-row__top.sy-row__tap", { type: "button", "aria-expanded": String(open), on: { click: () => { this._tmOpen = open ? "" : x.id; this._tmSure = ""; this.render(); } } },
      h("span.sy-row__main", h("span.sy-row__t", x.name), h("span.sy-row__s", [often(x.when), x.on && x.next ? T`próxima: ${moment(x.next)}` : "", x.own ? "" : x.user].filter(Boolean).join(" · ")), x.value ? h("b.kn-value", x.value) : null),
      h("span.sy-row__r", x.fails ? chip(T("Falló"), "bad") : x.on ? chip(T("Activa"), "ok") : chip(x.when.at && x.last ? T("Hecha") : T("Pausada")))),
    open ? h("div.sy-below", x.url ? h("a.kn-url", { href: x.url, target: "_blank", rel: "noopener noreferrer" }, x.url) : null,
      x.log.length ? h("ol.kn-log", x.log.slice(0, 12).map((l) => h(`li${l.bad ? ".is-bad" : ""}`, h("time", moment(l.at)), h("span", l.text), l.told && x.kind === "pagina" ? chip(T("Avisó"), "ok") : null))) : h("p.tv-hint", T("Todavía no corrió.")),
      h("div.tv-actions", this.btn(this._tmBusy ? T("Mirando…") : T("Hacerla ahora"), "", doing("run"), { disabled: !!this._tmBusy }), x.when.at && x.last ? null : this.btn(x.on ? T("Pausar") : T("Reanudar"), "", doing(x.on ? "off" : "on")),
        this.btn(this._tmSure === x.id ? T("¿Seguro? Tocá de nuevo") : T("Borrar"), "tv-btn--danger", () => { if (this._tmSure !== x.id) { this._tmSure = x.id; return this.render(); } doing("forget")(); }))) : null);
  };

  P._tmForm = function () {
    const n = this._tmNew, put = (k) => (e) => { n[k] = e.target.value; }, pick = (k, v) => () => { n[k] = v; this.render(); };
    const seg = (name, key, opts) => h("div.lm-seg", { role: "radiogroup", "aria-label": name }, opts.map(([v, label]) =>
      h(`button${n[key] === v ? ".is-on" : ""}`, { type: "button", role: "radio", "aria-checked": String(n[key] === v), on: { click: pick(key, v) } }, label)));
    const page = n.kind === "pagina";
    const field = (label, el) => h("label.kn-field", h("span", label), el);
    const save = (e) => {
      e.preventDefault();
      this._tmBusy = true;
      this.d.send({ type: "timed_set", do: "add", kind: n.kind, text: n.text, name: n.name || "", url: page ? n.url : "", always: n.tell === "siempre",
        ...(n.how === "cada" ? { every: +n.every } : n.how === "hora" ? { hour: n.hour, days: n.days } : { hour: n.hour, date: n.date }) });
      this.render();
    };
    return h("form.tv-card.kn-form", { on: { submit: save } }, seg(T("Qué hace"), "kind", [["recordar", T("Recordarme algo")], ["pagina", T("Mirar una página")]]),
      page ? field(T("La página"), h("input.tv-input", { value: n.url || "", placeholder: "https://…", inputmode: "url", required: true, autocapitalize: "off", on: { input: put("url") } })) : null,
      field(page ? T("Qué dato mirar") : T("Qué recordar"), h("input.tv-input", { value: n.text || "", required: true, maxlength: 400, placeholder: page ? T("Ej.: el dólar oficial, valor de venta") : T("Ej.: pagar el alquiler"), on: { input: put("text") } })),
      seg(T("Cuándo"), "how", [["cada", T("Cada tanto")], ["hora", T("A una hora")], ["fecha", T("Una vez")]]),
      n.how === "cada" ? field(T("Cada cuánto"), h("select.tv-input", { on: { change: put("every") } }, [[15, T("15 minutos")], [60, T("1 hora")], [240, T("4 horas")], [1440, T("1 día")], [10080, T("1 semana")]].map(([v, l]) => h("option", { value: v, selected: +n.every === v }, l)))) : null,
      n.how === "fecha" ? field(T("Qué día"), h("input.tv-input", { type: "date", value: n.date || "", required: true, on: { input: put("date") } })) : null,
      n.how !== "cada" ? field(T("A qué hora"), h("input.tv-input", { type: "time", value: n.hour, required: true, on: { input: put("hour") } })) : null,
      n.how === "hora" ? h("div.kn-days", { role: "group", "aria-label": T("Qué días") }, DAYS.map((_, i) => h(`button${n.days.includes(i) ? ".is-on" : ""}`, { type: "button", "aria-pressed": String(n.days.includes(i)),
        on: { click: () => { n.days = n.days.includes(i) ? n.days.filter((d) => d !== i) : [...n.days, i].sort(); this.render(); } } }, short(i)))) : null,
      page ? field(T("Avisarme"), seg(T("Avisarme"), "tell", [["cambio", T("Si cambia")], ["siempre", T("Siempre")]])) : null,
      h("div.tv-actions", h("button.tv-btn.tv-btn--primary", { type: "submit", disabled: !!this._tmBusy, ...(this._tmBusy ? { "aria-busy": "true" } : {}) }, this._tmBusy ? T("Probando…") : T("Programarla")), this.btn(T("Cancelar"), "", () => { this._tmNew = null; this.render(); })));
  };

  P.vTimed = function () {
    const title = T("Tareas programadas"), t = this._tm;
    if (!this._tmLast || Date.now() - this._tmLast > 4000) { this._tmLast = Date.now(); this.timedAsk(); }
    if (!t) return { title, body: skeleton("cards", 2) };
    return { title, body: [
      h("p.tv-hint", T`HMI te recuerda algo, o mira una página y te avisa si cambió lo que te importa. También se lo podés pedir a ${mainName()}: «avisame si cambia el dólar».`),
      t.push ? null : h("p.iu-warn", T("Este usuario no tiene avisos en el teléfono: los vas a ver con HMI abierta. Se activan en Este dispositivo.")),
      this._tmNew ? this._tmForm() : go(T("Programar una tarea"), () => { this._tmNew = { kind: "recordar", how: "hora", hour: "09:00", days: [0, 1, 2, 3, 4, 5, 6], every: 60, tell: "cambio" }; this.render(); }),
      t.items.length ? grp("", t.items.map((x) => this._tmRow(x))) : this._tmNew ? null : h("p.tv-hint", T("Todavía no hay ninguna."))] };
  };
}
