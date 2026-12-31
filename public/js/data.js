/* ============================================================
   BASES DE DATOS (TeamView): qué guarda cada aplicación. Solo mirar (hmi/databases.py).
   bases → base (sus tablas) → basetable (sus filas; tocar una la muestra entera)
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const size = (b) => (b >= 1e9 ? `${(b / 1e9).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} GB` : b >= 1e6 ? `${(b / 1e6).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);
const num = (n) => Number(n).toLocaleString(LOCALE);
const count = (n, one, many) => (n === 1 ? T`1 ${one}` : T`${num(n)} ${many}`);
const MAX = 400;

export function installData(TeamView, k) {
  const { h, svg } = k;
  const P = TeamView.prototype;
  const ENGINE = { postgres: "Postgres", sqlite: "SQLite" };
  const row = (title, sub, on) => h("div.sy-row", h("button.sy-row__top.sy-row__tap", { type: "button", on: { click: on } },
    h("span.sy-row__main", h("span.sy-row__t", title), sub ? h("span.sy-row__s", sub) : null), h("span.sy-row__r", h("span.cfg-go", { "aria-hidden": "true" }))));
  const grp = (title, ...rows) => h("section.cfg-grp", title ? h("h3.more__label", title) : null, h("div.more__group", rows));

  /** Lo que se pide lleva una marca: si mientras tanto se pidió otra cosa, la respuesta vieja no pisa nada. */
  P._dbAsk = function (s, msg) {
    s.ask = `${Date.now()}.${Math.random()}`;
    s.busy = true;
    this.d.send({ ...msg, ask: s.ask });
  };
  P.onBases = function (m) {
    const s = this.stack.find((x) => x.ask && x.ask === m.ask);
    if (!s) return;
    Object.assign(s, { busy: false, error: m.error || "" });
    if (!m.error) s.got = m.type === "bases" ? m.places : m.data;
    if (this.isOpen && this.screen === s) this.render();
  };
  P._dbError = function (s, again) {
    return h("div.tv-card.iu-fail", h("p", s.error), h("div.tv-actions", this.btn(T("Volver a probar"), "tv-btn--sm", () => { s.error = ""; again(); this.render(); })));
  };

  P.vBases = function (s) {
    const ask = () => this._dbAsk(s, { type: "bases" });
    if (!s.ask) ask();
    const title = T("Bases de datos");
    if (s.error) return { title, body: [this._dbError(s, ask)] };
    if (!s.got) return { title, body: [skeleton("rows", 3)] };
    const mine = s.got.filter((x) => x.id === s.id || x.id === "taller");
    const label = (x) => (x.id === "taller" ? T("En desarrollo") : T("En uso"));
    return { title, sub: T("Solo para mirar: acá no se cambia nada"), body: mine.map((x) => (x.error ? h("div.tv-card.iu-fail", h("p", x.error))
      : grp(label(x), x.items.length ? x.items.map((b) => row(b.name, [ENGINE[b.engine], b.file, size(b.bytes)].filter(Boolean).join(" · "),
        () => this.push({ kind: "base", id: `${x.id}/${b.slug}/${b.file}`, where: x.id, slug: b.slug, file: b.file, name: b.name })))
        : h("p.tv-hint.db-none", T("Ninguna aplicación guarda datos en una base todavía.")))))
      .concat(mine.some((x) => x.id === "taller") ? h("p.tv-hint", T("«En desarrollo» son los datos de prueba de tus proyectos: al publicar, la aplicación empieza con una base nueva.")) : []) };
  };

  P.vBase = function (s) {
    const ask = () => this._dbAsk(s, { type: "base_look", where: s.where, slug: s.slug, file: s.file });
    if (!s.ask) ask();
    const head = { title: s.name || s.slug, sub: s.file || "Postgres" };
    if (s.error) return { ...head, body: [this._dbError(s, ask)] };
    if (!s.got) return { ...head, body: [skeleton("rows", 4)] };
    const all = s.got.tablas;
    if (!all.length) return { ...head, body: [this.empty(T("Todavía no tiene tablas: las crea la aplicación la primera vez que arranca."))] };
    return { ...head, body: [grp(T`Tablas · ${all.length}`, all.map((t) => row(t.esquema && t.esquema !== "public" ? `${t.esquema}.${t.nombre}` : t.nombre,
      [t.vista ? T("Vista") : t.sin_contar ? "" : t.filas > 1e4 && s.file ? T("más de 10.000 filas") : count(t.filas, T("fila"), T("filas")), count(t.columnas.length, T("columna"), T("columnas")), t.bytes ? size(t.bytes) : ""].filter(Boolean).join(" · "),
      () => this.push({ kind: "basetable", id: `${s.id}/${t.id}`, where: s.where, slug: s.slug, file: s.file, table: t.id, name: t.nombre, page: 0, find: "" })))),
    s.file ? null : h("p.tv-hint", T("La cantidad de filas es aproximada; al abrir la tabla se cuenta de verdad."))] };
  };

  P.vBaseTable = function (s) {
    const ask = () => this._dbAsk(s, { type: "base_look", where: s.where, slug: s.slug, file: s.file, table: s.table, find: s.find, sort: s.sort ?? null, down: !!s.down, page: s.page });
    const again = () => { ask(); this.render(); };
    if (!s.ask) ask();
    const g = s.got, total = g && (g.total > g.tope ? T("más de 10.000 filas") : count(g.total, T("fila"), T("filas")));
    const head = { title: s.name, sub: g ? total : "" };
    if (s.error) return { ...head, body: [this._dbError(s, ask)] };
    if (!g) return { ...head, body: [skeleton("rows", 6)] };
    const cols = g.tabla.columnas, last = Math.max(1, Math.ceil(Math.min(g.total, g.tope) / g.por_pagina)), more = g.total > g.tope;
    const cell = (v) => (v == null ? h("i.db-null", T("vacío")) : v.length > 80 ? `${v.slice(0, 80)}…` : v);
    const find = h("form.db-find", { on: { submit: (e) => { e.preventDefault(); s.find = e.target.q.value.trim(); s.page = 0; s.open = null; again(); } } },
      h("input.tv-input", { name: "q", type: "search", value: s.find, placeholder: T("Buscar en esta tabla"), "aria-label": T("Buscar en esta tabla"), autocomplete: "off", enterkeyhint: "search",
        on: { search: (e) => { if (!e.target.value && s.find) e.target.form.requestSubmit(); } } }), this.btn(T("Buscar"), "tv-btn--sm", (e) => e?.currentTarget?.form?.requestSubmit()));
    const sort = (i) => { if (s.sort === i) s.down = !s.down; else { s.sort = i; s.down = false; } s.page = 0; s.open = null; again(); };
    const full = (f) => h("dl.db-row", cols.map((c, i) => [h("dt", c.nombre, h("small", c.clave ? T`${c.tipo} · clave` : c.apunta ? `${c.tipo} → ${c.apunta}` : c.tipo)),
      h("dd", f[i] == null ? h("i.db-null", T("vacío")) : f[i].length > MAX ? [f[i].slice(0, MAX), h("i.db-null", T(" … (sigue)"))] : f[i])]));
    const table = h(`div.db-scroll${s.busy ? ".is-busy" : ""}`, { tabindex: "0", role: "region", "aria-label": s.name }, h("table.db-t",
      h("thead", h("tr", cols.map((c, i) => h("th", { "aria-sort": s.sort === i ? (s.down ? "descending" : "ascending") : "none" }, c.secreta ? c.nombre
        : h("button", { type: "button", on: { click: () => sort(i) } }, c.nombre, s.sort === i ? h("span", { "aria-hidden": "true" }, s.down ? " ↓" : " ↑") : null))))),
      h("tbody", g.filas.map((f, n) => [h(`tr${s.open === n ? ".is-open" : ""}`, { on: { click: () => { if (!String(getSelection())) { s.open = s.open === n ? null : n; this.render(); } } } }, f.map((v, i) => h("td", i ? cell(v)
        : h("button", { type: "button", "aria-expanded": String(s.open === n), "aria-label": T`Ver la fila ${g.pagina * g.por_pagina + n + 1} entera` }, cell(v))))),
      s.open === n ? h("tr.db-full", h("td", { colspan: cols.length }, full(f))) : null]))));
    const go = (d) => () => { s.page += d; s.open = null; again(); this.body.scrollTo({ top: 0 }); };
    return { ...head, body: [find,
      g.filas.length ? table : this.empty(s.find ? T`Nada coincide con «${s.find}».` : T("Esta tabla está vacía.")),
      last > 1 || more ? h("div.db-pages", this.btn(T("Anterior"), "tv-btn--sm", go(-1), { disabled: s.busy || !s.page }), h("span", T`${num(g.pagina * g.por_pagina + 1)} a ${num(g.pagina * g.por_pagina + g.filas.length)}`),
        this.btn(T("Siguiente"), "tv-btn--sm", go(1), { disabled: s.busy || g.filas.length < g.por_pagina || (!more && s.page + 1 >= last) })) : null,
      cols.some((c) => c.secreta) ? h("p.tv-hint", T("Las contraseñas y las claves van tapadas.")) : null] };
  };

  // ------------------------------------------------------------ la inteligencia artificial de un proyecto (hmi/app_ai.py)
  P.onProjectAI = function (m) {
    (this.ai ??= new Map()).set(m.slug, m.ai);
    if (this.isOpen && this.screen.kind === "projectai" && this.screen.id === m.slug) this.render();
  };
  P.vProjectAI = function (s) {
    if (!s.asked) { s.asked = true; this.d.send({ type: "project_ai", slug: s.id }); }
    const title = T("Inteligencia artificial"), a = this.ai?.get(s.id);
    if (!a) return { title, sub: s.name, body: [skeleton("rows", 4)] };
    const WHAT = [["texto", T("Texto"), T("Resumir, clasificar, sacar datos, contestar")], ["vision", T("Fotos"), T("Entender un ticket, una planta, un documento")],
      ["escucha", T("Escuchar"), T("Pasar la voz a texto")], ["voz", T("Hablar"), T("Decir un texto en voz alta")]];
    const set = (key, name, hint) => h("label.ai-set", h("span", h("b", name), h("small", hint)), h("input", { type: "checkbox", checked: a[key], disabled: !can("project_ai_set"),
      on: { change: (e) => { a[key] = e.target.checked; this.d.send({ type: "project_ai_set", slug: s.id, [key]: e.target.checked }); this.render(); } } }));
    return { title, sub: s.name, body: [h("p.tv-hint", T("Esta aplicación puede usar los modelos y las voces que ya tenés en HMI. Pedilo como quieras: «que le saque una foto al ticket y anote el gasto».")),
      h("section.cfg-grp", h("div.more__group", set("on", T("Puede usarla"), T("Si la apagás, la aplicación sigue andando sin esto")),
        a.on ? set("net", T("También la de internet"), T("Puede costar, y los datos salen de tu red")) : null)),
      a.on ? grp(T("Qué hay ahora"), WHAT.map(([id, name, hint]) => h("div.sy-row", h("div.sy-row__top", h("span.sy-row__main", h("span.sy-row__t", name), h("span.sy-row__s", hint)),
        h("span.sy-row__r", a.used[id] ? h("small.ai-n", T`${num(a.used[id])} este mes`) : null, h(`span.sy-chip${a.has[id] ? ".is-ok" : ""}`, a.has[id] ? T("Lista") : T("No hay"))))))) : null,
      a.on && !a.has.vision ? h("p.tv-hint", T("Para fotos hace falta un modelo que vea imágenes, y que esté prendido: se agrega en Más → Servidores.")) : null] };
  };

  /** Desde un proyecto: directo a la suya. */
  P.projectBase = function (slug, name) { this.push({ kind: "base", id: `taller/${slug}/`, where: "taller", slug, file: "", name }); };
}
