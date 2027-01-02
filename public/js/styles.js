/* ============================================================
   ESTILOS — cómo se ven las aplicaciones que hacen los agentes
   Más → Estilos (página "styles"), la ficha de cada uno con su muestra (kind "style"), y elegirlo en un proyecto nuevo o en
   sus Ajustes. Los valida, los guarda y los pone en cada proyecto hmi/styles.py: acá se muestran y se piden.
   ============================================================ */

import { T, LANG } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";
import { styleDemo, styleThumb } from "./styledemo.js";

export function installStyles(TeamView, { h, field }) {
  const P = TeamView.prototype;
  const grp = (title, ...rows) => h("section.cfg-grp", title ? h("h3.more__label", title) : null, h("div.more__group", rows));
  const night = () => matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  const thumb = (s) => styleThumb(s.vars[night()], s.shape);
  const here = (v) => (v.screen.kind === "settings" && v.page === "styles") || ["style", "form", "project"].includes(v.screen.kind);

  // ------------------------------------------------------------ datos
  P._askStyles = function (web = false) {
    const key = web ? "_stWebAt" : "_stAt";
    if (Date.now() - (this[key] || 0) < 15000) return;
    this[key] = this.d.send({ type: web ? "styles_web" : "styles" }) === false ? 0 : Date.now();
    if (!this[key]) setTimeout(() => { if (here(this)) this._soft(); }, 2500);       // sin conexión: se vuelve a pedir
  };
  P.setStyles = function (m) {
    const web = m.web || (m.action === "styles_web" && !m.ok ? null : this.st?.web);
    this.st = { items: m.items, default: m.default, kinds: m.kinds, web, webError: m.action === "styles_web" && !m.ok ? m.message : m.web ? "" : this.st?.webError || "" };
    this.stBusy = "";
    if (m.message && m.action !== "styles_web") this.d.toast(m.ok ? m.message : T`No se pudo: ${m.message}.`, 5000);
    if (here(this)) m.action === "styles" || m.action === "styles_web" ? this._soft() : this.render();
  };
  P._style = function (id) { return this.st?.items.find((s) => s.id === id) || this.st?.web?.find((s) => s.id === id); };
  const act = (v, type, id) => { v.stBusy = `${type}:${id}`; v.d.send({ type, id }); v.render(); };

  // ------------------------------------------------------------ Más → Estilos
  const gallery = (v, list, note) => h("div.est-grid", list.map((s) => h("button.est-pick", { type: "button", on: { click: () => v.push({ kind: "style", id: s.id }) } }, thumb(s), h("b", s.name), note(s) ? h("small", note(s)) : null)));

  P.vStyles = function () {
    this._askStyles(); this._askStyles(true);
    const m = this.st, title = T("Estilos");
    if (!m) return { title, body: skeleton("cards", 3) };
    const mine = new Map(m.items.map((s) => [s.id, s])), more = (m.web || []).filter((s) => !mine.has(s.id));
    const newer = (s) => m.web?.find((x) => x.id === s.id && x.version > s.version);
    const opts = [["auto", T("El que mejor le quede"), T("Lo propone HMI al armar el proyecto, y lo podés cambiar")], ...m.items.map((s) => [s.id, s.name, ""]), ["none", T("Ninguno"), T("El aspecto lo dicen tus pedidos")]];
    const now = opts.find(([id]) => id === m.default) || opts[0];
    return { title, body: [
      h("p.tv-hint", T("Cómo se ven las aplicaciones que te hacen: colores, letra, tamaños y normas que los agentes siguen. Se elige en cada proyecto, o ninguno.")),
      h("section.cfg-grp", h("h3.more__label", T("Instalados")), gallery(this, m.items, (s) => newer(s) ? T("Hay una versión nueva") : s.id === m.default ? T("El de siempre") : "")),
      h("section.cfg-grp", h("h3.more__label", T("En la página de HMI")),
        more.length ? gallery(this, more, () => "") : m.web ? h("p.tv-hint", T("Ya tenés todos."))
          : m.webError ? h("div", h("p.tv-hint", m.webError), this.btn(T("Probar de nuevo"), "tv-btn--sm", () => { this._stWebAt = 0; this.st.webError = ""; this.render(); })) : skeleton("rows", 2)),
      grp(T("Para los proyectos nuevos"), h("div.cfg-pad", can("style_default")
        ? h("select.tv-input", { "aria-label": T("Para los proyectos nuevos"), on: { change: (e) => act(this, "style_default", e.target.value) } }, opts.map(([id, label]) => h("option", { value: id, selected: id === m.default }, label)))
        : h("b", now[1]), now[2] ? h("p.sy-row__s", now[2]) : null)),
    ] };
  };

  /** La ficha: la muestra para tocar, las normas y qué hacer con él. */
  P.vStyle = function (s) {
    this._askStyles();
    const m = this.st, x = this._style(s.id);
    if (!x) return { title: T("Estilo"), body: m ? this.empty(T("Ese estilo ya no está.")) : skeleton("cards", 2) };
    const own = m.items.find((i) => i.id === s.id), newer = own && m.web?.find((w) => w.id === s.id && w.version > own.version), busy = !!this.stBusy;
    s.mode = x.modes.includes(s.mode) ? s.mode : x.modes.includes(night()) ? night() : x.modes[0];
    s.demo ??= styleDemo({ sheet: `/api/style/${s.id}.css`, icons: "/api/style/iconos.svg", lang: LANG, mode: s.mode });      // se guarda: redibujar la pantalla no la reinicia
    s.demo.mode(s.mode);
    return { title: x.name, body: [
      h("p.tv-hint", x.about),
      x.modes.length > 1 ? h("div.tv-seg", { role: "tablist", "aria-label": T("Modo") }, [["light", T("Claro")], ["dark", T("Oscuro")]].map(([id, label]) =>
        h("button", { type: "button", role: "tab", "aria-selected": String(s.mode === id), on: { click: () => { s.mode = id; this.render(); } } }, label))) : null,
      s.demo.el,
      h("section.cfg-grp", h("h3.more__label", T("Sus normas")), h("ul.est-rules", x.rules.map((r) => h("li", r)))),
      own && !x.builtin && can("style_remove") ? h("div.tv-actions", this.btn(T("Quitar este estilo"), "tv-btn--danger", () => act(this, "style_remove", s.id), { disabled: busy })) : null],
    bar: !own ? this.btn(busy ? T("Instalando…") : T("Instalar"), "tv-btn--add tv-btn--wide", () => act(this, "style_install", s.id), { needs: "style_install", disabled: busy })
      : newer ? this.btn(busy ? T("Actualizando…") : T("Actualizar"), "tv-btn--add tv-btn--wide", () => act(this, "style_install", s.id), { needs: "style_install", disabled: busy }) : null };
  };

  // ------------------------------------------------------------ elegirlo en un proyecto
  const options = (v, now, pick, off = false) => h("div.est-grid.est-grid--sm", { role: "group", "aria-label": T("Estilo") }, [...v.st.items, null].map((s) => h("button.est-pick", { type: "button", disabled: off, "aria-pressed": String(now === (s ? s.id : "none")),
    on: { click: () => pick(s ? s.id : "none") } }, s ? thumb(s) : h("span.est-mini.est-mini--none", { "aria-hidden": "true" }), h("b", s ? s.name : T("Ninguno")))));

  P.styleField = function (st, kind) {
    this._askStyles();
    const m = this.st;
    if (!m) return field(T("Estilo"), skeleton("rows", 1));
    if (!m.kinds.includes(kind)) return null;
    const now = st.style || (m.default === "auto" ? m.items[0].id : m.default);
    return h("div.tv-field", h("span.tv-field__label", T("Estilo")), options(this, now, (id) => { st.style = id; this.render(); }),
      h("span.tv-hint", now === "none" ? T("Contales en la primera tarea cómo querés que se vea.") : T("Cómo se ven sus pantallas. Después se cambia en Ajustes.")));
  };

  P.styleSummary = function (p) { this._askStyles(); return !p.style ? T("Sin elegir") : p.style === "none" ? T("Ninguno") : this._style(p.style)?.name || p.style; };
  P.styleSection = function (slug, p, busy, act_) {
    if (!this.st) return skeleton("rows", 2);
    const working = this.projectTasks(slug).some((t) => t.status === "running" || t.status === "claimed");
    return h("section.tv-sec",
      h("p.tv-hint", T("Lo que esté hecho con un estilo cambia en el momento. Si pedís otra cosa en una tarea, vale lo que pediste.")),
      options(this, p.style, (id) => { if (id !== p.style) act_("style", { style: id }); }, !!busy || working),
      working ? h("p.tv-hint", T("Hay tareas trabajando: se puede cambiar cuando terminen.")) : null,
      p.style && p.style !== "none" ? h("button.tv-link", { type: "button", on: { click: () => {
        this.taskForm({ project: slug, lockProject: true });
        this.drafts.get(this.screen.key).say = T`Pasar todas las pantallas al estilo ${this._style(p.style)?.name || p.style} del proyecto: que usen su hoja y sus piezas, sin cambiar lo que hacen.`;
        this.render(true);
      } } }, T("¿Lo que ya está hecho no lo usa? Pedir que lo pasen a este estilo")) : null);
  };
}
