/* ============================================================
   BACKUPS (hmi/backups.py): las copias en un disco USB u otro lugar montado en la máquina.
   Dos pantallas: la de siempre (cómo va, dónde, cada cuánto, la clave) y la de recuperar (disco, copia y clave).
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const BUSY = ["copiando", "recuperando", "mirando"];
const size = (n) => (n >= 1e12 ? `${(n / 1e12).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} TB` : n >= 1e9 ? `${(n / 1e9).toLocaleString(LOCALE, { maximumFractionDigits: n < 1e10 ? 1 : 0 })} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);
const day = (t) => new Date(t * 1000).toLocaleString(LOCALE, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export function installBackups(TeamView, { h }) {
  const P = TeamView.prototype;
  const chip = (text, kind = "") => h(`span.sy-chip${kind ? `.is-${kind}` : ""}`, text);
  const grp = (title, ...rows) => h("section.cfg-grp", title ? h("h3.more__label", title) : null, h("div.more__group", rows));
  const go = (label, on, extra = {}) => h("button.sys-btn.sys-btn--go.cfg-wide", { type: "button", ...extra, on: { click: on } }, label);
  const plain = (label, on, extra = {}) => h("button.sys-btn.cfg-wide", { type: "button", ...extra, on: { click: on } }, label);
  const STEP = () => ({ mirar: T("Miro que el disco esté y tenga lugar."), juntar: T("Junto todo. HMI se corta un momento y vuelve sola."), infra: T("Copio las aplicaciones de Infra y sus datos."),
    guardar: T("Lo guardo cifrado en el disco y compruebo que se pueda leer. No lo desenchufes."), abrir: T("Compruebo la copia y la abro."), datos: T("Pongo los datos de la copia. HMI se corta un momento.") });

  P.bkAsk = function (look = false) { this.d.send({ type: "backups", look }); };
  P.onBackups = function (m) {
    this._bk = m;
    if (m.error) this.d.toast(m.error, 9000);
    clearTimeout(this._bkT);
    const here = () => this.isOpen && ((this.screen.kind === "settings" && this.page === "backups") || this.screen.kind === "recover");
    if (here()) {
      if (BUSY.includes(m.state.status)) this._bkT = setTimeout(() => here() && this.bkAsk(), 3000);
      this.screen.kind === "settings" && !this._bkPick ? this.render() : this._soft();
    }
    this.d.overview?.();
  };
  /** Para la portada de Más. */
  P.backupLine = function () {
    const b = this._bk;
    if (!b) return null;
    if (!b.config.on) return { text: b.last.when ? T("Apagados") : T("Todavía no hay: elegí un disco"), bad: false };
    if (b.state.status === "fallo" || b.late) return { text: T("El último no se pudo hacer"), bad: true };
    return { text: b.last.when ? T`El último: ${day(b.last.when)}` : T`El primero: ${day(b.next)}`, bad: false };
  };

  const progress = (s) => h("div.tv-card", h("b", s.status === "recuperando" ? T("Recuperando") : s.status === "mirando" ? T("Mirando el disco") : T("Haciendo el backup")),
    h("p.tv-hint", STEP()[s.step] || T("Empezando…")), h("progress.setup-bar", { max: 1 }));

  /** Los discos para elegir. */
  P._bkPlaces = function (b, chosen, on) {
    const gone = chosen && !b.places.some((p) => p.id === chosen);
    return h("section.cfg-grp", h("h3.more__label", T("Dónde")),
      b.places.length || gone ? h("div.more__group", { role: "radiogroup", "aria-label": T("Dónde") },
        gone ? h("div.lm-ver", h("span.sy-row__main", h("b", b.config.name || T("El disco elegido")), h("small", T("No está enchufado"))), chip(T("Falta"), "bad")) : null,
        b.places.map((p) => h("label.lm-ver", h("input", { type: "radio", name: "bkp", checked: p.id === chosen, on: { change: () => on(p.id) } }),
          h("span.sy-row__main", h("b", p.name), h("small", [p.kind === "usb" ? "USB" : T("Montado en la máquina"), p.kind === "usb" && p.model !== p.name ? p.model : "", size(p.size), p.free != null ? T`${size(p.free)} libres` : ""].filter(Boolean).join(" · "))))))
        : h("div.tv-card", h("p", T("No veo ningún disco. Enchufá un pendrive o un disco USB en la máquina de HMI.")), h("p.tv-hint", T("Si es nuevo y no aparece, formatealo antes en una computadora (exFAT anda bien)."))),
      plain(T("Buscar discos"), () => this.bkAsk(true)));
  };

  P.vBackups = function () {
    const title = "Backups", b = this._bk;
    if (!this._bkAsked) { this._bkAsked = true; this.bkAsk(true); }
    if (!b) return { title, body: skeleton("cards", 3) };
    if (!b.service) return { title, body: h("div.tv-card.iu-fail", h("p", T("Falta un servicio en la máquina de HMI. En la carpeta de HMI, corré ./instalar una vez."))) };
    const c = b.config, s = b.state, l = b.last, busy = BUSY.includes(s.status), set = (x) => { Object.assign(c, x); this.d.send({ type: "backups_set", ...x }); this.render(); };
    const seg = (name, hint, key, opts) => h("div.lm-set", h("b", name), hint ? h("small", hint) : null, h("div.lm-seg", { role: "radiogroup", "aria-label": name }, opts.map(([v, label]) =>
      h(`button${c[key] === v ? ".is-on" : ""}`, { type: "button", role: "radio", "aria-checked": String(c[key] === v), on: { click: () => set({ [key]: v }) } }, label))));
    const hours = h("select.tv-input.bk-hour", { "aria-label": T("A qué hora"), on: { change: (e) => set({ hour: +e.target.value }) } },
      Array.from({ length: 24 }, (_, i) => h("option", { value: i, selected: i === c.hour }, `${String(i).padStart(2, "0")}:00`)));
    const news = s.status === "recuperado" ? h("div.tv-card", h("b", T("Listo: volvió todo lo de la copia")), s.detail === "sin_infra" ? h("p", T("Las aplicaciones de Infra no: esta máquina no tiene Infra. Instalala y recuperá de nuevo."))
      : s.detail ? h("p", T`Estas aplicaciones no se pudieron prender: ${s.detail}`) : null) : null;
    if (!c.place) return { title, body: [
      busy ? progress(s) : news,
      h("p.tv-hint", T("Una copia de todo en otro disco: tus proyectos, las conversaciones, la configuración, y las aplicaciones de Infra con sus datos. Si esta máquina se rompe, la recuperás en otra.")),
      this._bkPlaces(b, this._bkPick, (id) => { this._bkPick = id; this.render(); }),
      go(T("Usar este disco"), () => { this.d.send({ type: "backups_set", place: this._bkPick, on: true }); this._bkPick = ""; }, { disabled: !this._bkPick }),
      h("p.tv-hint", T("No se borra nada de lo que tenga: la copia va en una carpeta aparte, cifrada.")),
      plain(T("Recuperar desde un backup"), () => this.push({ kind: "recover" }))] };
    const pick = this._bkPick || c.place;
    return { title, body: [
      busy ? progress(s) : news || h(`div.tv-card${s.status === "fallo" || b.late ? ".iu-fail" : ""}`,
        h("div.lm-one__top", h("b", l.when ? T`Último backup: ${day(l.when)}` : T("Todavía no hay ninguno")), s.status === "fallo" || b.late ? chip(T("Para revisar"), "bad") : l.when ? chip(T("Al día"), "ok") : null),
        s.status === "fallo" ? h("p", s.message) : null,
        l.when ? h("p.tv-hint", [size(l.bytes), T`${l.copies} guardados`, T`${size(l.free)} libres`].join(" · ")) : null,
        l.when && !l.infra ? h("p.tv-hint", T("Sin aplicaciones: esta máquina no tiene Infra.")) : null,
        l.missed?.length ? h("p.iu-warn", T`No se pudo copiar: ${l.missed.join(", ")}`) : null,
        c.on ? h("p.tv-hint", T`El próximo: ${day(b.next)}`) : null),
      b.far?.length ? h("p.iu-warn", T`Las aplicaciones de ${b.far.join(", ")} están en otra máquina y no entran en este backup.`) : null,
      go(T("Hacer uno ahora"), () => this.d.send({ type: "backups_now" }), { disabled: busy }),
      h("p.tv-hint", T("HMI se corta alrededor de un minuto. Tus aplicaciones siguen andando.")),
      this.keyCard(b),
      this._bkPlaces(b, pick, (id) => { this._bkPick = id; this.render(); }),
      pick !== c.place ? go(T("Usar este disco"), () => { this.d.send({ type: "backups_set", place: pick }); this._bkPick = ""; }) : null,
      grp(T("Cuándo"), seg(T("Backup automático"), "", "on", [[true, T("Sí")], [false, T("No")]]),
        ...(c.on ? [seg(T("Cada cuánto"), "", "every", [[1, T("Todos los días")], [2, T("Cada 2 días")], [7, T("Cada semana")], [30, T("Cada mes")]]),
          h("label.lm-num", h("span", h("b", T("A qué hora")), h("small", T("Mejor cuando no la usás. Si hay agentes trabajando, espera."))), hours)] : []),
        seg(T("Cuántos guardar"), T("Al pasarse, borra el más viejo."), "keep", [3, 7, 14, 30].map((n) => [n, String(n)]))),
      plain(T("Recuperar desde un backup"), () => this.push({ kind: "recover" }))] };
  };

  P.keyCard = function (b) {
    const seen = this._bkKey || !b.last.when;                                     // la primera vez, a la vista: sin ella la copia no sirve
    return h("div.tv-card.bk-key", h("b", T("Clave de recuperación")), h("p.tv-hint", T("Guardala fuera de esta máquina: en un papel o en el teléfono. Sin ella, nadie puede abrir los backups, ni vos.")),
      seen ? h("code", b.key) : null,
      h("div.tv-actions", seen ? this.btn(T("Copiar"), "", async (e) => { const x = e.currentTarget; try { await navigator.clipboard.writeText(b.key); x.textContent = T("Copiado"); } catch { this.d.toast(T("Seleccionala y copiala a mano.")); } })
        : this.btn(T("Ver la clave"), "", () => { this._bkKey = true; this.render(); })));
  };

  P.vRecover = function (s) {
    const title = T("Recuperar"), b = this._bk;
    if (!s.asked) { s.asked = true; this.bkAsk(true); }
    if (!b) return { title, body: skeleton("cards", 2) };
    const st = b.state, busy = BUSY.includes(st.status);
    if (busy && st.status !== "mirando") return { title, body: progress(st) };
    const found = s.place && !busy ? b.found : [], chosen = found.find((x) => x.id === s.which);
    return { title, body: [
      st.status === "fallo" && st.what !== "hacer" ? h("div.tv-card.iu-fail", h("p", st.message)) : null,
      h("p.tv-hint", T("Vuelve todo como estaba en la copia que elijas. Lo de ahora no se borra: queda guardado en la máquina.")),
      this._bkPlaces(b, s.place, (id) => { s.place = id; s.which = ""; this.d.send({ type: "backups_look", place: id }); this.render(); }),
      busy ? progress(st) : s.place && st.status === "listo" && st.what === "ver" ? h("section.cfg-grp", h("h3.more__label", T("Qué copia")), found.length ? h("div.more__group", { role: "radiogroup", "aria-label": T("Qué copia") }, found.map((x) =>
        h("label.lm-ver", h("input", { type: "radio", name: "bkc", checked: x.id === s.which, on: { change: () => { s.which = x.id; this.render(); } } }),
          h("span.sy-row__main", h("b", day(x.when)), h("small", [x.machine.replace(/-[0-9a-f]{6}$/, ""), size(x.bytes), x.infra ? T("Con las aplicaciones") : T("Sin aplicaciones")].join(" · "))))))
        : h("div.tv-card", h("p", T("Ese disco no tiene backups de HMI.")))) : null,
      chosen ? h("form.tv-card.bk-form", { on: { submit: (e) => { e.preventDefault(); s.key = e.target.elements.k.value.trim(); if (!s.sure) { s.sure = true; return this.render(); } this.d.send({ type: "backups_recover", place: s.place, which: s.which, key: s.key }); s.sure = false; } } },
        h("b", T("Clave de recuperación")), h("input.tv-input", { name: "k", value: s.key || "", placeholder: "ABCD-EFGH-…", "aria-label": T("Clave de recuperación"), autocomplete: "off", autocapitalize: "characters", spellcheck: "false" }),
        h("p.tv-hint", T("Después entrás con el usuario y la contraseña que tenías en esa copia.")),
        h("button.sys-btn.sys-btn--go.cfg-wide", { type: "submit" }, s.sure ? T("¿Seguro? Tocá de nuevo") : T("Recuperar"))) : null] };
  };
  P.backupsAllowed = () => can("backups");
}
