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
  const at = (v, page) => v.isOpen && v.screen.kind === "settings" && (v.page === page || v.page === `${page}space`);
  const typing = (v) => v.root?.contains?.(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);

  // ------------------------------------------------------------ lo que sabemos

  const set = (v, x) => v.d.send({ type: "know_set", ...x });
  const size = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${Math.round(b / 1e6)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);
  const lasts = (s) => (s < 90 ? T("menos de 2 min") : s < 5400 ? T`unos ${Math.round(s / 60)} min` : T`unas ${Math.round(s / 3600)} h`);
  const project = (v, x) => (x.scope === "negocio" ? "" : v._kn.projects?.[x.scope.slice(9)] || x.scope.slice(9));
  const openable = (x) => x.open && h("a.tv-btn", { href: `/api/saber/${x.item || x.id}${x.page ? `#page=${x.page}` : ""}`, target: "_blank", rel: "noopener" }, x.page ? T`Abrir en la página ${x.page}` : T("Abrir"));

  P.knowAsk = function () { this._knLast = Date.now(); this.d.send({ type: "know" }); };
  P.onKnow = function (m) {
    if (m.error) this.d.toast(m.error, 8000);
    else if (m.done) this.d.toast(m.done, 5000);
    this._kn = { ...m, error: undefined, done: undefined };
    this._knMini = m.study;
    if (at(this, "know")) this.render();
  };
  P.knowChanged = function () {
    if (!at(this, "know")) return;
    if (!typing(this)) return this.knowAsk();
    clearTimeout(this._knLater);                         // está escribiendo: no se le mueve la pantalla
    this._knLater = setTimeout(() => this.knowChanged(), 2500);
  };
  /** Cómo viene el estudio llega seguido: se cambia solo esa franja. */
  P.onKnowState = function (m) {
    this._knMini = m.study;
    this.d.changed?.();
    if (!this._kn) return;
    this._kn.study = m.study;
    const old = at(this, "know") && this.root?.querySelector?.(".kn-study");
    if (old) old.replaceWith(this._knStudy() || h("div.kn-study", { hidden: true }));
  };
  /** Lo que dice Más sin entrar. */
  P.knowBrief = function () {
    const st = this._knMini;
    return !st ? null : st.ask_me ? { text: st.ask_me === 1 ? T("1 cosa para confirmar") : T`${st.ask_me} cosas para confirmar`, hot: true }
      : st.state === "pausa" ? { text: T("El estudio está en pausa") } : st.new || st.docs ? { text: T("Estudiando documentos nuevos…") }
      : st.items ? { text: st.items === 1 ? T("1 documento") : T`${st.items} documentos` } : { text: T("Tu negocio y tus documentos, para todo el equipo") };
  };
  P.onKnowFound = function (m) { this._knFound = m; this._knFinding = false; if (at(this, "know")) this.render(); };

  /** Más → Lo que sabemos, ya parada en un proyecto. */
  P.openKnow = function (slug) { this._knTo = slug; this._knSee = `proyecto:${slug}`; this.d.openPage("know"); };

  const sendFile = (f, slug, step) => new Promise((done) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/saber?name=${encodeURIComponent(f.name)}&slug=${encodeURIComponent(slug)}`);
    x.upload.onprogress = (e) => e.lengthComputable && step(e.loaded / e.total);
    x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText); } catch { /* sin detalle */ } done(x.status < 300 ? "" : d.error || T("no se pudo subir")); };
    x.onerror = () => done(T("se cortó la conexión. Probá de nuevo."));
    x.send(f);
  });
  P._knUpload = async function (files) {
    if (!files.length || this._knUp) return;
    const bad = [], slug = this._knTo || "";
    for (const [n, f] of files.entries()) {
      const show = (part) => { const b = this.root?.querySelector?.(".kn-up"); if (b) b.textContent = `${files.length > 1 ? T`Subiendo ${n + 1} de ${files.length}` : T("Subiendo")} · ${Math.round(part * 100)} %`; };
      if (!this._knUp) { this._knUp = true; this.render(); }
      show(0);
      const why = f.size > (this._kn.most || 2e8) ? T`el archivo es muy grande: hasta ${size(this._kn.most || 2e8)}` : await sendFile(f, slug, show);
      if (why) bad.push(`${f.name}: ${why}`);
    }
    this._knUp = false;
    if (bad.length) this.d.toast(bad.slice(0, 3).join(" · ") + (bad.length > 3 ? T` y ${bad.length - 3} más` : ""), 10000);
    else this.d.toast(files.length === 1 ? T("Recibido. Ya lo está leyendo.") : T`Recibidos los ${files.length}. Ya los está leyendo.`, 5000);
    this.knowAsk();
  };

  /** Una sola tarjeta para agregar: archivos, un enlace o un dato; también se pueden soltar archivos encima. */
  P._knAdd = function () {
    const k = this._kn, how = this._knHow || "", list = Object.entries(k.projects || {});
    const file = h("input", { type: "file", multiple: true, hidden: true, accept: k.kinds.join(","), on: { change: (e) => this._knUpload([...e.target.files]) } });
    const pick = (id) => () => { this._knHow = how === id ? "" : id; this.render(); this.root?.querySelector?.(".kn-line input")?.focus?.(); };
    const text = h("input.tv-input", how === "link" ? { type: "url", inputmode: "url", autocapitalize: "off", value: this._knText || "", placeholder: "https://…", "aria-label": T("El enlace"), maxlength: 1000, on: { input: (e) => { this._knText = e.target.value; } } }
      : { value: this._knText || "", placeholder: T("Ej.: cerramos a las 20"), "aria-label": T("Un dato"), maxlength: 600, on: { input: (e) => { this._knText = e.target.value; } } });
    const save = (e) => { e.preventDefault(); const v = text.value.trim(); if (!v) return; set(this, how === "link" ? { do: "link", url: v, slug: this._knTo || "" } : { do: "add", text: v, slug: this._knTo || "" }); this._knText = ""; this._knHow = ""; text.blur(); };
    const over = (on) => (e) => { e.preventDefault(); e.currentTarget.classList.toggle("is-over", on); };
    return h("section.tv-card.kn-add", { on: { dragover: over(true), dragleave: over(false), drop: (e) => { over(false)(e); this._knUpload([...e.dataTransfer.files]); } } },
      h("b", T("Enseñarle algo")), file,
      h("button.sys-btn.sys-btn--go.cfg-wide.kn-up", { type: "button", disabled: !!this._knUp, on: { click: () => file.click() } }, this._knUp ? T("Subiendo") : T("Subir archivos")),
      h("div.kn-two", h(`button.tv-btn${how === "link" ? ".is-on" : ""}`, { type: "button", "aria-expanded": String(how === "link"), on: { click: pick("link") } }, T("Pegar un enlace")),
        h(`button.tv-btn${how === "fact" ? ".is-on" : ""}`, { type: "button", "aria-expanded": String(how === "fact"), on: { click: pick("fact") } }, T("Anotar un dato"))),
      how ? h("form.kn-line", { on: { submit: save } }, text, h("button.tv-btn.tv-btn--primary", { type: "submit" }, how === "link" ? T("Estudiar") : T("Anotar"))) : null,
      list.length ? h("label.kn-where", h("span", T("Para")), h("select.tv-input", { on: { change: (e) => { this._knTo = e.target.value; } } },
        h("option", { value: "", selected: !this._knTo }, T("Todo el negocio")), list.map(([slug, name]) => h("option", { value: slug, selected: this._knTo === slug }, T`Solo «${name}»`)))) : null,
      h("p.tv-hint", T("PDF, Word, texto o CSV. Quedan en esta máquina.")));
  };

  /** Cómo viene el estudio: qué falta, cuánto es, y frenarlo. Al día no ocupa lugar. */
  P._knStudy = function () {
    const st = this._kn.study;
    if (!st || st.state === "aldia") return null;
    const total = st.parts * 2 || 1, done = Math.max(0, Math.min(100, Math.round(100 * (1 - (st.see + st.ask) / total)))), paused = st.state === "pausa";
    const what = st.new ? (st.new === 1 ? T("Leyendo un documento") : T`Leyendo ${st.new} documentos`) : st.docs ? (st.docs === 1 ? T("Estudiando un documento") : T`Estudiando ${st.docs} documentos`) : T("Repasando, para encontrar mejor");
    const why = paused ? T("En pausa") : st.state === "espera" ? T("Sigue cuando la máquina esté tranquila") : "";
    return h("section.tv-card.kn-study", { role: "status" }, h("div.kn-study__t", h("b", what), h("span", `${done} %`)), h("progress.setup-bar", { max: 100, value: done, "aria-label": what }),
      h("div.kn-study__b", h("small", [why, st.left ? T`trabajo que falta: ${lasts(st.left)}` : ""].filter(Boolean).join(" · ") || T("Ya se puede usar mientras tanto")),
        can("know_set") ? h("button.tv-link", { type: "button", on: { click: () => set(this, { do: paused ? "go" : "pause" }) } }, paused ? T("Seguir") : T("Pausar")) : null));
  };

  P._knAsked = function (x) {
    const fixing = this._knFix === x.id;
    const text = h("textarea.tv-input", { rows: 2, "aria-label": T("Corregir") }, x.text);
    return h("div.tv-card.kn-ask", h("small", T("Entendí esto. ¿Lo recuerdo?")), fixing ? text : h("p", x.text), x.before ? h("p.tv-hint", T`Reemplaza a: «${x.before}»`) : null,
      h("div.tv-actions", this.btn(fixing ? T("Guardar") : T("Sí"), "tv-btn--primary", () => { set(this, { do: "yes", id: x.id, ...(fixing ? { text: text.value } : {}) }); this._knFix = ""; }),
        fixing ? null : this.btn(T("Corregir"), "", () => { this._knFix = x.id; this.render(); }), this.btn("No", "", () => set(this, { do: "no", id: x.id }))));
  };

  P._knSearch = function () {
    const f = this._knFound, text = h("input.tv-input", { type: "search", value: this._knQ || "", placeholder: T("Buscar en lo que sabemos"), "aria-label": T("Buscar en lo que sabemos"), maxlength: 400, enterkeyhint: "search",
      on: { input: (e) => { this._knQ = e.target.value; if (!e.target.value && this._knFound) { this._knFound = null; this.render(); } } } });
    const go = (e) => { e.preventDefault(); if (!text.value.trim()) return; this._knFinding = true; text.blur(); this.d.send({ type: "know_find", q: text.value, slug: "*" }); this.render(); };
    return h("section.kn-find", h("form.kn-line", { role: "search", on: { submit: go } }, text, h("button.tv-btn", { type: "submit", ...(this._knFinding ? { "aria-busy": "true" } : {}) }, this._knFinding ? T("Buscando…") : T("Buscar"))),
      f ? h("div.kn-hits", { "aria-live": "polite" }, f.hits.length ? f.hits.map((x) => h("article.tv-card.kn-hit", h("p", x.text), h("div.kn-hit__b", h("small", [x.from, project(this, x)].filter(Boolean).join(" · ")), openable(x))))
        : h("p.tv-hint", T("No sabemos nada de eso todavía. Cuando no lo sabe, lo dice: no lo inventa.")),
        h("button.tv-link", { type: "button", on: { click: () => { this._knFound = null; this._knQ = ""; this.render(); } } }, T("Cerrar la búsqueda"))) : null);
  };

  P._knRow = function (x) {
    const open = this._knOpen === x.id, doc = x.kind === "documento", mine = can("know_set"), close = () => { this._knOpen = ""; this._knSure = ""; };
    const state = x.status === "bajando" ? chip(T("Bajando…")) : x.status === "leyendo" ? chip(T("Leyendo…")) : x.status === "problema" ? chip(T("Para revisar"), "bad") : doc && x.seen < x.parts ? chip(T`Estudiando ${Math.round(100 * x.seen / x.parts)} %`) : null;
    const sub = [project(this, x), day(x.created)].filter(Boolean).join(" · ");
    const text = open && !doc && mine ? h("textarea.tv-input", { rows: 3, "aria-label": T("Corregir") }, x.text) : null;
    const sure = this._knSure === x.id;
    return h("div.sy-row", h("button.sy-row__top.sy-row__tap", { type: "button", "aria-expanded": String(open), on: { click: () => { if (open) close(); else { this._knOpen = x.id; this._knSure = ""; } this.render(); } } },
      h("span.sy-row__main", h("span.sy-row__t.kn-text", doc ? x.title : x.text), h("span.sy-row__s", sub)), state ? h("span.sy-row__r", state) : null),
    x.problem ? h("p.sy-note.is-bad", x.problem) : null,
    open ? h("div.sy-below", text,
      doc && x.parts ? h("p", [x.uses ? (x.uses === 1 ? T("Sirvió 1 vez") : T`Sirvió ${x.uses} veces`) : T("Todavía no se usó"), x.size ? size(x.size) : T("sin el archivo: quedó lo aprendido"), x.by].filter(Boolean).join(" · ")) : null,
      x.url ? h("a.kn-url", { href: x.url, target: "_blank", rel: "noopener noreferrer" }, x.url) : null,
      h("div.tv-actions", doc && x.status === "vale" ? openable(x) : null, text ? this.btn(T("Guardar"), "tv-btn--primary", () => { if (text.value.trim() !== x.text) set(this, { do: "edit", id: x.id, text: text.value }); close(); this.render(); }) : null,
        mine && x.status === "problema" ? this.btn(T("Probar de nuevo"), "", () => set(this, { do: "again", id: x.id })) : null,
        mine ? this.btn(sure ? T("¿Seguro? Tocá de nuevo") : T("Borrar"), "tv-btn--danger", () => { if (!sure) { this._knSure = x.id; return this.render(); } set(this, { do: "forget", ids: [x.id] }); close(); }) : null)) : null);
  };

  /** Documentos o datos, de a poco: con muchos, se filtra por nombre. */
  P._knList = function (id, title, rows) {
    if (!rows.length) return null;
    const most = (this._knMore ||= {})[id] || 8, show = rows.slice(0, most);
    return h("section.cfg-grp", h("h3.more__label", `${title} · ${rows.length}`), h("div.more__group.kn-list", show.map((x) => this._knRow(x))),
      rows.length > most ? h("button.sys-btn.cfg-wide", { type: "button", on: { click: () => { this._knMore[id] = most + 30; this.render(); } } }, T`Ver más (${rows.length - most})`) : null);
  };

  P.vKnow = function () {
    const k = this._kn;
    if (!this._knLast || Date.now() - this._knLast > 4000) this.knowAsk();
    if (!k) return { title: T("Lo que sabemos"), body: skeleton("cards", 3) };
    const mine = can("know_set"), asked = k.items.filter((x) => x.status === "propuesto"), all = k.items.filter((x) => x.status !== "propuesto");
    const scopes = [...new Set(all.map((x) => x.scope))], see = scopes.includes(this._knSee) || this._knSee === `proyecto:${this._knTo}` ? this._knSee || "" : "";
    const q = (this._knName || "").toLowerCase(), rows = all.filter((x) => (!see || x.scope === see) && (!q || `${x.title} ${x.text}`.toLowerCase().includes(q)));
    const docs = rows.filter((x) => x.kind === "documento"), facts = rows.filter((x) => x.kind === "dato");
    const filter = all.length > 12 ? h("input.tv-input", { type: "search", value: this._knName || "", placeholder: T("Filtrar por nombre"), "aria-label": T("Filtrar por nombre"), on: { change: (e) => { this._knName = e.target.value; this.render(); } } }) : null;
    const tabs = scopes.length > 1 || see ? h("div.lm-seg.kn-scopes", { role: "radiogroup", "aria-label": T("De quién") }, [["", T("Todo")], ["negocio", T("El negocio")], ...[...new Set([...scopes, ...(see ? [see] : [])])].filter((x) => x !== "negocio").map((x) => [x, project(this, { scope: x })])]
      .map(([id, label]) => h(`button${see === id ? ".is-on" : ""}`, { type: "button", role: "radio", "aria-checked": String(see === id), on: { click: () => { this._knSee = id; this._knTo = id.startsWith("proyecto:") ? id.slice(9) : ""; this.render(); } } }, label))) : null;
    if (this._knFound) return { title: T("Lo que sabemos"), body: this._knSearch() };
    return { title: T("Lo que sabemos"), body: [
      all.length ? this._knSearch() : null,
      all.length ? null : h("section.tv-card.kn-hello", h("b", T`Que ${mainName()} conozca tu trabajo`), h("p", T("Subí tus normas, procedimientos, listas o apuntes. Los estudia y los tiene en cuenta cuando charlan y en cada proyecto.")),
        h("ul", h("li", T("«Un cliente quiere devolver algo, ¿qué plazo tiene?»")), h("li", T("«Hacé la app de turnos según nuestro reglamento»")), h("li", T("«Explicame el tema 3 del apunte de álgebra»")))),
      k.vectors ? null : h("p.iu-warn", T("Falta el buscador por significado: por ahora busca solo por palabras. Actualizá HMI.")),
      k.outside ? h("p.iu-warn", T("Tu modelo principal es de internet: las partes que use para contestar salen de tu casa.")) : null,
      mine && asked.length ? h("section.cfg-grp", asked.slice(0, 3).map((x) => this._knAsked(x)), asked.length > 3 ? h("p.tv-hint", T`Y ${asked.length - 3} más, cuando contestes estas.`) : null) : null,
      mine ? this._knAdd() : null,
      this._knStudy() || h("div.kn-study", { hidden: true }),
      tabs, filter,
      this._knList("docs", T("Documentos"), docs), this._knList("facts", T("Datos"), facts),
      all.length && !rows.length ? h("p.tv-hint", T("Nada por acá.")) : null,
      all.some((x) => x.kind === "documento") ? grp("", h("button.more__item", { type: "button", on: { click: () => { this._knPick = new Set(); this._knSure = ""; this.d.openPage("knowspace"); } } },
        h("span.more__main", h("b", T("Espacio y limpieza")), h("small", T`${size(k.study.files + k.study.learned)} en el disco`)))) : null,
      h("p.tv-hint", T("Lo de cada persona va aparte, en Personas."))] };
  };

  // ------------------------------------------------------------ el lugar que ocupa

  P.vKnowSpace = function () {
    if (!this._kn) { this.knowAsk(); return { title: T("Espacio y limpieza"), body: skeleton("cards", 2) }; }
    const k = this._kn, st = k.study, pick = (this._knPick ||= new Set()), now = Date.now() / 1000;
    const docs = k.items.filter((x) => x.kind === "documento" && x.status === "vale"), last = (x) => Math.max(x.used, x.created), old = docs.filter((x) => now - last(x) > k.old);
    const by = this._knBy || "size", rows = [...docs].sort(by === "size" ? (a, b) => b.size - a.size : (a, b) => last(a) - last(b)).slice(0, this._knMost || 40);
    const on = docs.filter((x) => pick.has(x.id)), heavy = on.filter((x) => x.size), free = on.reduce((n, x) => n + x.size, 0), ids = (list) => list.map((x) => x.id), sure = this._knSure === "all";
    const flip = (x) => () => { pick.has(x.id) ? pick.delete(x.id) : pick.add(x.id); this._knSure = ""; this.render(); };
    return { title: T("Espacio y limpieza"), body: [
      h("div.tv-card.kn-size", h("div", h("b", size(st.files)), h("small", T("los archivos originales"))), h("div", h("b", size(st.learned)), h("small", T("lo aprendido")))),
      h("p.tv-hint", T("Para contestar alcanza con lo aprendido. El original solo hace falta para volver a abrirlo.")),
      can("know_set") ? h("label.tv-card.kn-keep", h("span", h("b", T("Guardar los originales")), h("small", T("Apagado, cada archivo nuevo se borra apenas se lee."))),
        h("input", { type: "checkbox", role: "switch", checked: k.keep, on: { change: (e) => set(this, { do: "keep", on: e.target.checked }) } })) : null,
      h("div.lm-seg", { role: "radiogroup", "aria-label": T("Ordenar") }, [["size", T("Los más pesados")], ["used", T("Los menos usados")]].map(([id, label]) =>
        h(`button${by === id ? ".is-on" : ""}`, { type: "button", role: "radio", "aria-checked": String(by === id), on: { click: () => { this._knBy = id; this.render(); } } }, label))),
      old.length ? h("button.tv-link", { type: "button", on: { click: () => { this._knPick = new Set(ids(old)); this._knBy = "used"; this.render(); } } }, old.length === 1 ? T("Elegir el que no se usa hace 3 meses") : T`Elegir los ${old.length} que no se usan hace 3 meses`) : null,
      h("div.more__group.kn-list", rows.map((x) => h("label.sy-row.kn-pick", h("input", { type: "checkbox", checked: pick.has(x.id), on: { change: flip(x) } }),
        h("span.sy-row__main", h("span.sy-row__t.kn-text", x.title), h("span.sy-row__s", [x.size ? size(x.size) : T("sin el archivo"), x.used ? T`usado el ${day(x.used)}` : T("sin usar")].join(" · ")))))),
      docs.length > rows.length ? h("button.sys-btn.cfg-wide", { type: "button", on: { click: () => { this._knMost = (this._knMost || 40) + 60; this.render(); } } }, T`Ver más (${docs.length - rows.length})`) : null,
      can("know_set") && on.length ? h("div.tv-card.kn-do", h("b", on.length === 1 ? T("1 elegido") : T`${on.length} elegidos`),
        heavy.length ? this.btn(T`Quitar solo los archivos (${size(free)})`, "tv-btn--primary", () => { set(this, { do: "drop_file", ids: ids(heavy) }); pick.clear(); }) : null,
        this.btn(sure ? T("¿Seguro? Se olvida todo") : T("Olvidarlos del todo"), "tv-btn--danger", () => { if (!sure) { this._knSure = "all"; return this.render(); } set(this, { do: "forget", ids: ids(on) }); pick.clear(); this._knSure = ""; })) : null] };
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
      t.items.length ? grp("", t.items.map((x) => this._tmRow(x))) : this._tmNew ? null : h("section.cfg-grp", h("h3.more__label", T("Para empezar")), h("div.more__group.kn-list", [
        [T("Avisarme si cambia el dólar"), T("Mira una página cada hora"), { kind: "pagina", how: "cada", every: 60, text: T("dólar oficial, valor de venta"), name: T("Dólar") }],
        [T("Recordarme un vencimiento"), T("Un día y una hora"), { kind: "recordar", how: "fecha", text: "" }],
        [T("Un repaso cada mañana de lunes a viernes"), T("A la hora que elijas"), { kind: "recordar", how: "hora", days: [0, 1, 2, 3, 4], text: T("Mirar las tareas del día") }]]
        .map(([name, sub, n]) => h("button.more__item", { type: "button", on: { click: () => { this._tmNew = { kind: "recordar", how: "hora", hour: "09:00", days: [0, 1, 2, 3, 4, 5, 6], every: 60, tell: "cambio", ...n }; this.render(); } } },
          h("span.more__main", h("b", name), h("small", sub))))))] };
  };
}
