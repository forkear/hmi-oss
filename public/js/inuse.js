/* ============================================================
   EN USO — lo que se dejó andando para todos los días (hmi/casa.py, casa/)
   · En Proyectos, la pestaña «En uso» es para usarlas: cada una es un ícono, y tocarlo la abre. Nada más.
   · Se manejan desde su proyecto, en una tarjeta: Abrir, Compartir (el código y el QR) y Ajustes (quién entra, versiones,
     copias, apagarla y dejar de usarla).
   Mientras algo está en marcha se pregunta cada segundo y medio; si no, solo al abrir la pantalla.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";
import { scan } from "./scan.js";
import { progress, forget } from "./updates.js";

const STEPS = [["empezar", T("Preparando el paquete")], ["preparar", T("Instalando lo que necesita")], ["probar", T("Probándola con una copia de tus datos")],
  ["respaldar", T("Guardando una copia de tus datos")], ["cambiar", T("Dejándola lista")]];
const ORDER = { empezar: 0, recibir: 0, preparar: 1, probar: 2, respaldar: 3, cambiar: 4 };
const WHY = { diario: T("la del día"), antes: T("antes de un cambio"), manual: T("la pediste"), final: T("al quitarla") };
const SERVER = '<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4.5" width="16" height="6.5" rx="1.6"/><rect x="4" y="13" width="16" height="6.5" rx="1.6"/><path d="M7.5 7.8h.01M7.5 16.2h.01M11 7.8h5.5M11 16.2h5.5"/></svg>';
const SHARE = '<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="12" r="2.4"/><circle cx="17.5" cy="5.5" r="2.4"/><circle cx="17.5" cy="18.5" r="2.4"/><path d="m8.2 10.8 7.2-4.1M8.2 13.2l7.2 4.1"/></svg>';
const when = (t) => new Date(t * 1000).toLocaleString(LOCALE, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const size = (n) => (n < 1048576 ? T`${Math.max(1, Math.round(n / 1024))} KB` : T`${Math.round(n / 1048576)} MB`);

/** Dos toques para lo que no conviene hacer sin querer. */
export const twice = (view, label, cls, on, attrs) => view.btn(label, cls, (e) => {
  const b = e.currentTarget;
  if (b.classList.contains("is-confirm")) return on();
  const before = b.textContent;
  b.classList.add("is-confirm", "tv-btn--danger");
  b.textContent = T("¿Seguro? Tocá de nuevo");
  setTimeout(() => { if (b.isConnected && b.classList.contains("is-confirm")) { b.textContent = before; b.classList.remove("is-confirm"); view._soft(); } }, 4000);
}, attrs);

export function installInUse(TeamView, k) {
  const { h, svg, ago, field } = k;
  const P = TeamView.prototype;
  const running = (a) => !!a?.job?.step;
  const host = (u) => new URL(u).hostname;

  P._cs = function (fresh = false) {
    if (!can("casa")) return null;
    if (fresh || !this._csAsked) { this._csAsked = Date.now(); this.d.send({ type: "casa" }); }
    return this._casa || null;
  };
  /** Puede haber varias casas; cada aplicación dice en cuál vive (`casa`). */
  P._csHouse = function (id) { return this._casa?.casas.find((c) => c.id === id) || null; };
  P.houseName = (c) => (!c ? "" : c.name || (c.local ? T("La máquina de HMI") : host(c.address)));
  P._csApp = function (slug) { return this._casa?.apps.find((a) => a.slug === slug) || null; };
  P._csDo = function (slug, action, extra = {}) {
    const a = this._csApp(slug);
    if (["close", "remove"].includes(action)) this._csShare = null;          // esos códigos ya no sirven
    if (["publish", "back", "off", "on", "remove", "backup"].includes(action)) {
      const job = { step: "empezar", since: Date.now() / 1000, mine: true };
      if (a) a.job = job; else this._casa?.apps.push({ slug, name: slug, state: "nueva", versions: [], backups: [], devices: [], job, casa: extra.casa || this._casa.casas[0]?.id });
      (this._csWait ??= new Map()).set(slug, { action, at: this._csApp(slug)?.casa });
    }
    this.d.send({ type: "casa_do", slug, action, ...extra });
    this.render();
  };

  P.onInUse = function (m) {
    if (m.casa) {
      this._casa = m.casa;
      for (const [slug, { action, at }] of this._csWait || []) {
        const a = this._csApp(slug);
        if (running(a)) continue;
        this._csWait.delete(slug);
        if (m.error || a?.job?.error || this._csHouse(at)?.error) continue;
        const name = a?.name || slug;
        this.d.toast({ publish: T`${name} ya está en uso.`, back: T`${name} volvió a esa versión.`, off: T`${name} se apagó.`, on: T`${name} está prendida.`,
          backup: T("Copia guardada."), remove: T("Ya no está en uso.") }[action], 4500);
        if (action === "remove" && this.screen.kind === "inuse" && this.screen.id === slug) { this.stack.pop(); this.render(); }
      }
      clearTimeout(this._csTimer);
      if (m.casa.apps.some(running)) this._csTimer = setTimeout(() => this._cs(true), 1500);
    }
    if (m.error) this.d.toast(m.error, 6000);
    if (m.type === "casa_open") {
      const w = this._csWin;
      this._csWin = null;
      if (m.url && w && !w.closed) w.location.href = m.url; else if (m.url) window.open(m.url, "_blank"); else w?.close();
      return;
    }
    if (m.type === "casa_share" && m.share) this._csShare = { slug: m.slug, ...m.share };
    if (m.type === "casa_do" && m.log != null) this._csLog = { slug: m.slug, text: m.log };
    if (m.type === "casa_connect") {
      this._csBusy = false;
      if (m.done && this.screen.kind === "inuseset") { this._csForm = null; this.d.toast(m.casa.connected ? T("Conectada. Ya podés dejar aplicaciones andando.") : T("Desconectada."), 4000); this.stack.pop(); if (this.screen.kind === "serveradd") this.stack.pop(); return this.render(); }
      if (m.done && this.screen.kind === "server" && !this._csHouse(this.screen.id)) { this.d.toast(T("Desconectada."), 4000); this.stack.pop(); return this.render(); }
      if (m.done && this.screen.kind === "server") { this.houseForm = null; this.d.toast(T("Guardado."), 2500); }
    }
    if (["projects", "project", "inuse", "inushare", "inuseset", "inusewhere", "server", "serveradd", "settings"].includes(this.screen.kind)) this._soft();
    if (m.casa) this.d.overview?.();
  };

  P._csOpen = function (slug) {
    this._csWin = window.open("about:blank", "_blank");         // en el toque: después el teléfono ya no deja abrir pestañas
    this.d.send({ type: "casa_open", slug });
  };

  // ------------------------------------------------------------ piezas
  /** Por dónde va, o por qué no se pudo. */
  P._csJob = function (a) {
    if (running(a)) {
      const at = ORDER[a.job.step] ?? 0, isPublish = (this._csWait?.get(a.slug)?.action || "publish") === "publish";
      if (!isPublish) return h("p.tv-hint.iu-wait", h("span.iu-spin"), T("Un momento…"));
      const steps = h("ol.iu-steps", STEPS.map(([id, label], i) => h(`li${i < at ? ".is-done" : i === at ? ".is-now" : ""}`, h("span.iu-steps__i", i < at ? "✓" : ""), label)));
      return a.versions.length || a.kind === "sitio" ? steps : [steps, h("p.tv-hint", T("Empieza sin datos: los que cargaste para probar quedan en el taller."))];
    }
    if (a?.job?.error) {
      const web = this._csFixable(a);
      return h("div.iu-fail", h("p", h("b", a.job.error)), a.versions.length ? h("p.tv-hint", T("La que venías usando sigue igual, con sus datos.")) : null,
        a.job.detail ? h("details.tv-more", h("summary", T("Qué dijo el programa")), h("pre.tv-code.tv-code--log", a.job.detail)) : null,
        h("div.tv-actions", web ? this.btn(T("Pedir que lo arreglen"), "tv-btn--sm tv-btn--primary", () => {
          this.taskForm({ project: a.slug, lockProject: true, title: T("Que funcione al publicarla"), body: T`Al publicarla para usarla todos los días, falla: ${a.job.error}`.trim() + `\n\n${(a.job.detail || "").slice(-1800)}\n\n` + T("Allá corre con una instalación nueva y su carpeta es de solo lectura: lo que guarda va en su base de datos o en media/. Todas las dependencias tienen que estar anotadas.") });
        }, { needs: "team_task" }) : null,
        this.btn(T("Entendido"), "tv-btn--sm", () => { a.job = null; this._csDo(a.slug, "seen"); }, { needs: "casa_do" })));
    }
    return null;
  };
  P._csFixable = (a) => a.project && !!a.job?.detail;

  const state = (a) => (a.state === "apagada" ? T("Apagada") : a.state === "caida" ? T("Se cayó: vuelve sola en un momento") : T("Siempre prendida"));

  /** La primera vez: con una sola casa va ahí; con varias, se elige. */
  P._csPublish = function (slug) {
    const up = this._casa.casas;
    if (!up.length) return this.push({ kind: "inuseset", project: slug });
    if (up.length === 1) return this._csDo(slug, "publish", { casa: up[0].id });
    if (can("machine")) this._mcAsk();
    this.push({ kind: "inusewhere", id: slug });
  };
  P.vInUseWhere = function (s) {
    const c = this._casa, ms = this._machines || [];
    if (!c) return { title: T("¿Dónde la dejamos?"), body: skeleton("cards", 2) };
    return { title: T("¿Dónde la dejamos?"), sub: this.projectName(s.id), body: [h("p.tv-hint", T("Queda siempre prendida ahí, con sus datos. Para mudarla después hay que dejar de usarla y volver a ponerla.")),
      h("div.tv-pick.tv-pick--col", c.casas.map((x) => {
        const m = can("machine") ? ms.find((y) => y.id === (x.local ? "hmi" : x.id)) : null, n = c.apps.filter((a) => a.casa === x.id && a.versions.length).length;
        return h("button.tv-option", { type: "button", disabled: !!x.error, on: { click: () => { this.stack.pop(); this._csDo(s.id, "publish", { casa: x.id }); } } }, h("b", this.houseName(x)),
          h("small", x.error ? T("No responde") : [T`${n} en uso`, m && !m.error ? T`${gb(m.libre)} libres` : ""].filter(Boolean).join(" · ")));
      }))] };
  };

  /** ¿El proyecto tiene cambios que no están en la publicada? Mientras se publica, no. */
  P._csFresh = function (slug, p) {
    const a = this._csApp(slug), cur = a?.versions.find((v) => v.n === a.current), last = p.history?.[0]?.hash;
    return !!(cur && last && !running(a) && cur.hash !== last && p.history.findIndex((x) => x.hash === cur.hash) !== 0);
  };

  /** En la ficha del proyecto. `shop`: lo nuevo se prueba y se publica desde la tarjeta del taller. */
  P.inUseCard = function (slug, p, shop = false) {
    const kind = p.preview?.kind;
    if (!["static", "server"].includes(kind)) return null;
    const c = this._cs();
    if (!c || (!c.connected && !can("casa_connect"))) return null;
    const a = this._csApp(slug);
    if (!a && c.lost[slug]) return h("div.tv-card.iu-fail", h("p", T`Está en uso en ${this.houseName(this._csHouse(c.lost[slug]))}, que ahora no responde.`));
    if (!a) {
      if (!can("casa_do")) return null;
      return h("div.tv-actions.iu-row", this.btn(h("span", { html: SERVER }, T("Usar todos los días")), "", () => this._csPublish(slug),
        { title: T("Queda siempre prendida, con su dirección y sus propios datos") }));
    }
    const cur = a.versions.find((v) => v.n === a.current), fresh = !shop && this._csFresh(slug, p);
    const job = this._csJob(a);
    return h(`div.tv-card.tv-pv.iu-card${a.state === "bien" ? ".is-on" : ""}`,
      h("div.tv-pv__head", h(`span.tv-pv__dot${a.state === "bien" ? ".is-on" : ""}`), h("b", T("En uso")), h("small", cur ? state(a) : "")),
      job,
      !running(a) && cur ? h("div.tv-actions.iu-three",
        a.state !== "apagada" ? this.btn(h("span", { html: svg("ext") }, T("Abrir")), "tv-btn--primary", () => this._csOpen(slug)) : null,
        a.state !== "apagada" ? this.btn(h("span", { html: SHARE }, T("Compartir")), "", () => this.push({ kind: "inushare", id: slug }), { needs: "casa_share" }) : null,
        this.btn(h("span", { html: svg("gear") }, T("Ajustes")), "", () => this.push({ kind: "inuse", id: slug }), { needs: "casa_do" })) : null,
      !running(a) && fresh && !job ? h("div.iu-fresh", h("p.tv-hint", T("El equipo hizo cambios que todavía no están en la que usás.")), this.btn(T("Publicar"), "tv-btn--sm", () => this._csDo(slug, "publish"), { needs: "casa_do" })) : null,
      !running(a) && !cur && a.job?.error ? this.btn(T("Probar de nuevo"), "tv-btn--sm", () => this._csDo(slug, "publish"), { needs: "casa_do" }) : null);
  };

  /** El filtro «En uso» de Proyectos: `list` son esos proyectos; acá va lo demás de Infra. */
  P.inUseTab = function (list) {
    const c = this._casa;
    if (!c) return [skeleton("cards", 3)];
    if (!c.connected) return [this.empty(T("Acá quedan las aplicaciones que usás todos los días: siempre prendidas, con su dirección fija y sus datos guardados. Falta decirle a HMI dónde van a vivir."),
      can("casa_connect") ? this.btn(T("Elegir dónde"), "tv-btn--primary", () => this.push({ kind: "inuseset" })) : null)];
    const apps = c.apps.filter((a) => a.versions.length), lost = can("casa_do") ? c.apps.filter((a) => !a.project && (a.versions.length || a.job)) : [];
    const down = c.casas.filter((x) => x.error), several = c.casas.length > 1;
    return [down.map((x) => h("div.tv-card.iu-fail", several ? h("p", h("b", this.houseName(x))) : null, h("p", x.error))),
      apps.length ? list
        : down.length ? null : this.empty(T("Todavía no hay ninguna. Entrá a un proyecto que te guste y tocá «Usar todos los días».")),
      lost.length ? this.section(T("Sin proyecto"), h("ul.iu-list", lost.map((a) => h("li", h("span", h("b", a.name), h("small", a.job?.error || T("Su proyecto ya no está en HMI."))),
        this.btn(T("Ajustes"), "tv-btn--sm", () => this.push({ kind: "inuse", id: a.slug })))))) : null,
      this.machineRow(),
      can("casa_connect") ? h("button.tv-link.iu-where", { type: "button", on: { click: () => (several ? this.d.openPage("servers") : this.push({ kind: "server", id: c.casas[0].id })) } },
        several ? T`Viven en ${c.casas.length} servidores` : c.casas[0].local ? T("Viven en esta máquina") : T`Viven en ${this.houseName(c.casas[0])}`) : null];
  };

  // ------------------------------------------------------------ una aplicación
  P.vInUse = function (s) {
    if (!s.asked) { s.asked = true; this._csLog = null; this._cs(true); }
    const a = this._csApp(s.id), c = this._casa;
    if (!c) return { title: T("En uso"), body: skeleton("cards", 3) };
    if (!a) return { title: T("En uso"), body: this.empty(c.lost[s.id] ? T`${this.houseName(this._csHouse(c.lost[s.id]))} no responde.` : T("Esa aplicación no está publicada.")) };
    const lead = can("casa_do"), off = a.state === "apagada", log = this._csLog?.slug === a.slug ? this._csLog.text : null;
    const cur = a.versions.find((v) => v.n === a.current), blocked = running(a);
    const people = !lead ? null : this.section(T("Quién entra"),
      h("div.tv-pick.tv-pick--col", [["pase", T("Con permiso"), T("Cada teléfono o computadora entra una vez con un enlace o un código, y queda.")],
        ["red", T("Cualquiera en tu red"), T("Sin pedir nada, a quien esté en tu wifi o tu VPN.")]].map(([id, label, desc]) => h("button.tv-option", { type: "button", "aria-pressed": String(a.access === id),
          on: { click: () => { if (a.access !== id) { a.access = id; this._csDo(a.slug, "access", { open: id === "red" }); } } } }, h("b", label), h("small", desc)))),
      a.access === "pase" && !off ? this.btn(h("span", { html: SHARE }, T("Compartir")), "tv-btn--wide", () => this.push({ kind: "inushare", id: a.slug }), { needs: "casa_share" }) : null,
      a.access === "pase" && a.devices.length ? h("details.tv-more", h("summary", a.devices.length === 1 ? T("1 dispositivo puede entrar") : T`${a.devices.length} dispositivos pueden entrar`),
        h("ul.iu-list", a.devices.slice(0, 30).map((d) => h("li", h("b", d.name), h("small", T`última vez ${ago(d.seen)}`)))),
        twice(this, T("Que todos vuelvan a pedir permiso"), "tv-btn--sm", () => this._csDo(a.slug, "close"))) : null);
    const versions = a.versions.length > 1 || a.backups.length ? this.section(T("Versiones y copias"),
      h("ul.iu-list", a.versions.map((v) => h("li", h("span", h("b", T`Versión ${v.n}`), v.n === a.current ? h("span.tv-chip.tv-chip--done", T("la que usás")) : null, h("small", [v.subject, when(v.at)].filter(Boolean).join(" · "))),
        v.n !== a.current && lead ? twice(this, T("Volver a esta"), "tv-btn--sm", () => this._csDo(a.slug, "back", { n: v.n }), { disabled: blocked }) : null))),
      a.versions.length > 1 && a.kind === "web" ? h("p.tv-hint", T("Volver a una versión no toca tus datos: siguen los de ahora.")) : null,
      a.kind === "web" ? h("details.tv-more", h("summary", a.backups.length === 1 ? T("1 copia de tus datos") : T`${a.backups.length} copias de tus datos`),
        h("ul.iu-list", a.backups.map((b) => h("li", h("span", h("b", when(b.at)), h("small", [WHY[b.why] || b.why, size(b.bytes)].join(" · "))),
          lead && a.versions.some((v) => v.n === b.version) ? twice(this, T("Volver a estos datos"), "tv-btn--sm", () => this._csDo(a.slug, "back", { n: b.version, backup: b.id }), { disabled: blocked }) : null))),
        h("p.tv-hint", T("Se hace una por día y una antes de cada cambio. Al volver a una, lo de ahora también queda guardado.")),
        lead ? this.btn(T("Hacer una copia ahora"), "tv-btn--sm", () => this._csDo(a.slug, "backup"), { disabled: blocked }) : null) : null) : null;
    return {
      title: a.name, sub: [T("Ajustes"), cur ? state(a).toLowerCase() : "", c.casas.length > 1 ? this.houseName(this._csHouse(a.casa)) : ""].filter(Boolean).join(" · "),
      body: [(a.also || []).map((id) => h("div.tv-card.iu-home", h("p", h("b", T`También está en ${this.houseName(this._csHouse(id))}`)), h("p.tv-hint", T("Es otra instalación, con sus propios datos. Acá se maneja una sola: conviene quitar la que no uses.")),
        lead ? twice(this, T("Quitar la otra"), "tv-btn--sm", () => {
          this.d.send({ type: "casa_do", slug: a.slug, action: "remove", casa: id });
          this.d.toast(T("Quitándola. Se guarda una última copia de sus datos."), 4500);
          setTimeout(() => this._cs(true), 5000);
        }, { disabled: blocked }) : null)),
        this._csJob(a) ? h("div.tv-card", this._csJob(a)) : null,
        people, versions,
        lead && cur ? this.section(T("Si algo anda mal"),
          log != null ? h("pre.tv-code.tv-code--log", log || T("No dijo nada todavía.")) : null,
          h("div.tv-actions", a.kind === "web" && log == null ? this.btn(T("Ver qué dice el programa"), "tv-btn--sm", () => this._csDo(a.slug, "log")) : null,
            this.btn(h("span", { html: svg("power") }, off ? T("Prender") : T("Apagar")), "tv-btn--sm", () => this._csDo(a.slug, off ? "on" : "off"), { disabled: blocked }))) : null,
        lead && cur ? this.section(T("Dejar de usarla"),
          h("p.tv-hint", [T("Se apaga y sale de «En uso»."), a.project ? T("El proyecto queda como está y lo podés seguir programando.") : "", a.kind === "web" ? T("Se guarda una última copia de sus datos, pero si la volvés a poner en uso empieza vacía.") : ""].filter(Boolean).join(" ")),
          twice(this, T("Dejar de usarla"), "tv-btn--sm", () => this._csDo(a.slug, "remove"), { disabled: blocked })) : null],
    };
  };

  // ------------------------------------------------------------ compartirla
  P.vInUseShare = function (s) {
    if (!s.asked) {
      s.asked = true;
      const old = this._csShare;                 // el que ya se pidió sigue valiendo: no hace falta otro cada vez que se entra
      if (old?.slug !== s.id || old.until * 1000 < Date.now() + 3600e3) { this._csShare = null; this.d.send({ type: "casa_share", slug: s.id }); }
    }
    const a = this._csApp(s.id), sh = this._csShare?.slug === s.id ? this._csShare : null;
    const copy = (text, done) => async (e) => { const b = e.currentTarget; try { await navigator.clipboard.writeText(text); b.textContent = done; } catch { this.d.toast(T("Seleccionala y copiala a mano.")); } };
    if (!a || !sh) return { title: T("Compartir"), body: skeleton("cards", 2) };
    const open = a.access === "red", link = open ? sh.url : sh.link;
    return {
      title: T("Compartir"), sub: a.name,
      body: [
        h("div.tv-card.iu-share",
          h("p", T("En el otro dispositivo, abrí esta dirección:")), h("b.iu-addr", sh.url.replace("https://", "")),
          open ? h("p.tv-hint", T("Entra cualquiera que esté en tu wifi o tu VPN, sin código."))
            : [h("p", T("Código para entrar")), h("b.iu-code", sh.code), h("p.tv-hint", T("Se escribe una sola vez, dentro de las próximas 24 horas. Después ese dispositivo queda habilitado y no lo pide más."))]),
        h("div.tv-card.iu-share",
          sh.qr?.path ? h("div.iu-qr", { html: `<svg viewBox="-3 -3 ${sh.qr.size + 6} ${sh.qr.size + 6}" role="img" aria-label="QR"><path fill="#fff" d="M-3-3h${sh.qr.size + 6}v${sh.qr.size + 6}h-${sh.qr.size + 6}z"/><path d="${sh.qr.path}"/></svg>` }) : null,
          h("p", T("O más fácil: que lea este QR con la cámara, y entra directo.")),
          h("div.tv-actions", navigator.share ? this.btn(T("Mandar el enlace"), "tv-btn--sm tv-btn--primary", () => navigator.share({ title: a.name, url: link }).catch(() => {})) : null,
            this.btn(T("Copiar el enlace"), "tv-btn--sm", copy(link, T("¡Copiado!"))))),
        h("p.tv-hint", T("Para tenerla a mano: abrila en el teléfono y, en el menú del navegador, «Agregar a inicio»."), " ", open ? "" : T("El ícono puede pedir el código una vez más.")),
      ],
    };
  };

  // ------------------------------------------------------------ el servidor
  const busy = (m) => ["trabajando", "reiniciando"].includes(m.situacion);
  const gb = (n) => T`${n >= 1e10 ? Math.round(n / 1e9) : (n / 1e9).toFixed(1).replace(".", (0.5).toLocaleString(LOCALE)[1])} GB`;
  const up = (s) => (s < 7200 ? T`${Math.max(1, Math.round(s / 60))} min` : s < 172800 ? T`${Math.round(s / 3600)} horas` : T`${Math.round(s / 86400)} días`);
  P._mcAsk = function () { if (can("machine")) this.d.send({ type: "machine" }); };
  P.onMachine = function (m) {
    const was = this._machines || [];
    this._machines = m.machines;
    this._mcLost = false;
    if (m.error) this.d.toast(m.error, 6000);
    for (const x of m.machines) if (busy(was.find((w) => w.id === x.id) || {}) && x.situacion === "bien" && !x.error) this.d.toast(x.mensaje || T("Listo: la máquina está al día."), 5000);
    clearTimeout(this._mcTimer);
    if (["server", "settings"].includes(this.screen.kind) && m.machines.some(busy)) this._mcTimer = setTimeout(() => this._mcAsk(), 3000);
    if (["projects", "server", "settings"].includes(this.screen.kind)) this._soft();
    this.d.overview?.();
  };
  /** Lo que hay para decir de una, en una línea. */
  const word = (m) => (m.error ? T("No contesta") : m.situacion === "reiniciando" ? T("Reiniciando…") : m.situacion === "trabajando" ? T("Actualizando…") : m.situacion === "fallo" ? T("Algo no se pudo hacer")
    : m.libre < 5e9 || m.libre < m.disco * 0.08 ? T("Queda poco lugar en el disco") : m.reiniciar ? T("Hay que reiniciarla") : m.seguridad ? T("Hay actualizaciones de seguridad") : m.pendientes ? T("Hay actualizaciones") : m.servicio ? T("Todo al día") : T`${gb(m.libre)} libres`);
  P.machineRow = function () {
    if (!can("machine")) return null;
    if (this._mcTabAt !== this.projTab) { this._mcTabAt = this.projTab; this._mcAsk(); }
    if (!this._machines?.length) return null;
    const bad = this._machines.find((m) => word(m) !== T("Todo al día")) || this._machines[0];
    return h("button.tv-card.iu-srv", { type: "button", on: { click: () => this.push({ kind: "server", id: bad.id }) } }, h("span.iu-srv__i", { html: SERVER }), h("span", h("b", T("Servidor")), h("small", word(bad))), h("span.iu-srv__go", { html: svg("chev") || "›" }));
  };
  const meter = (label, used, total, free) => h("div.iu-meter", h("p", h("b", label), h("small", T`${gb(free)} libres de ${gb(total)}`)),
    h("div.tm-meter", { role: "img", "aria-label": T`${Math.round((used / total) * 100)}% usado` }, h("i", { style: `width:${Math.round((used / total) * 100)}%` })));
  P.machineLow = (m) => !m.error && (m.libre < 5e9 || m.libre < m.disco * 0.08);
  P.machineMeters = (m) => [{ label: T("Disco"), text: T`${gb(m.libre)} libres`, used: 100 * (1 - m.libre / m.disco), level: P.machineLow(m) ? "bad" : "ok" },
    m.memoria ? { label: T("Memoria"), text: T`${gb(m.memoria_libre)} libres`, used: 100 * (1 - m.memoria_libre / m.memoria), level: "ok" } : null].filter(Boolean);
  P._mcRun = function (m, order) {
    return () => { m.situacion = order === "reiniciar" ? "reiniciando" : "trabajando"; m.mensaje = ""; this.d.send({ type: "machine_do", id: m.id, order }); this.render(); };
  };
  const waiting = (m) => (busy(m) ? h("div.tv-card", h("p.tv-hint.iu-wait", h("span.iu-spin"), m.situacion === "reiniciando" ? T("Reiniciando. Vuelve sola en unos minutos.") : m.mensaje || T("Un momento…")),
    m.situacion === "trabajando" && m.avance ? progress({ from: m.avance, to: Math.min(99, m.avance + 4), secs: 20 }, `mc:${m.id}`) : null) : (forget(`mc:${m.id}`), null));

  P.machineCard = function (m) {
    if (m.error) return h("div.tv-card.iu-fail", h("p", m.error));
    return h("div.tv-card.iu-mach", meter(T("Disco"), m.disco - m.libre, m.disco, m.libre), m.memoria ? meter(T("Memoria"), m.memoria - m.memoria_libre, m.memoria, m.memoria_libre) : null);
  };
  /** En la pantalla de cada servidor: qué sistema tiene, si le falta algo y reiniciarla. Instalar es de Actualizaciones. */
  P.machineCare = function (m) {
    if (m.error) return null;
    return this.section(T("La máquina"), waiting(m), h("div.tv-card.iu-home",
      h("p.tv-hint", [m.sistema, m.prendida ? T`prendida hace ${up(m.prendida)}` : ""].filter(Boolean).join(" · ")),
      m.reiniciar ? h("p", h("b", T("Hay que reiniciarla")), " ", T("para que empiece a usar lo que ya se instaló.")) : null,
      h("div.tv-actions", this.btn(m.pendientes ? T`Ver actualizaciones (${m.pendientes})` : T("Ver actualizaciones"), "tv-btn--sm", () => this.d.openPage("updates")),
        m.servicio ? twice(this, T("Reiniciar"), "tv-btn--sm", this._mcRun(m, "reiniciar"), { disabled: busy(m) }) : null),
      m.servicio ? h("p.tv-hint", m.casa ? T("Al reiniciarla se apagan también tus aplicaciones. Todo vuelve solo en unos minutos.") : T("Al reiniciarla todo se apaga unos minutos y vuelve solo.")) : null));
  };
  /** En Actualizaciones: el sistema de cada máquina. */
  P.machineUpdates = function (m, several = false) {
    const where = m.id !== "hmi" ? m.name || m.address : several ? "HMI" : "", title = where ? T`Sistema de ${where}` : T("Sistema de la máquina");
    if (m.error) return this.section(title, h("div.tv-card.iu-fail", h("p", m.error)));
    const now = busy(m), n = m.pendientes, off = { disabled: now }, run = (order) => this._mcRun(m, order);
    return this.section(title, waiting(m),
      !m.servicio ? h("div.tv-card.iu-home", h("p", T("Para actualizarla y reiniciarla desde acá falta un servicio. En esa máquina, en la carpeta de HMI, una sola vez:")), h("pre.tv-code.iu-cmd", h("code", "sudo deploy/instalar-servidor.sh"))) : null,
      m.servicio && !now ? h("div.tv-card.iu-home",
        m.situacion === "fallo" ? h("p.iu-warn", m.mensaje || T("Algo no se pudo hacer")) : m.mensaje ? h("p.tv-hint", m.mensaje) : null,
        h("p", h("b", m.sistema || "Linux")),
        m.reiniciar ? h("p", h("b", T("Hay que reiniciarla")), " ", T("para que empiece a usar lo que ya se instaló. Todo se apaga unos minutos y vuelve solo.")) : null,
        m.apt ? h("p", !n ? T("El sistema está al día.") : m.seguridad ? T`Actualizaciones pendientes: ${n}. De seguridad: ${m.seguridad}.` : T`Actualizaciones pendientes: ${n}.`) : h("p.tv-hint", T("Este sistema se actualiza por su cuenta: desde acá solo se renuevan los contenedores de tus aplicaciones.")),
        m.apt ? [this.machinePkgs(m), this.machineLast(m)] : null,
        h("div.tv-actions", twice(this, T("Actualizar"), n ? "tv-btn--sm tv-btn--primary" : "tv-btn--sm", run("actualizar"), off),
          m.reiniciar ? twice(this, T("Reiniciar"), `tv-btn--sm${n ? "" : " tv-btn--primary"}`, run("reiniciar"), off) : null,
          m.apt ? this.btn(T("Buscar de nuevo"), "tv-btn--sm", run("mirar"), off) : null),
        h("p.tv-hint", m.casa ? T("Actualiza el sistema y los contenedores de tus aplicaciones. Cada una se corta unos segundos.") : T("Actualiza el sistema. Puede cortarse un momento.")),
        !m.apt ? null : m.automaticas ? h("p.tv-hint", T("✓ Las actualizaciones de seguridad del sistema se instalan solas.")) : h("div.iu-home", h("p", T("Las actualizaciones de seguridad no se instalan solas en esta máquina.")), this.btn(T("Que se instalen solas"), "tv-btn--sm", run("automaticas"), off))) : null);
  };

  /** Cómo se llama esa casa, dónde está, y soltarla. */
  P.casaLink = function (c) {
    const st = (this.houseForm ??= { id: c.id, name: c.name });
    if (st.id !== c.id) Object.assign(st, { id: c.id, name: c.name });
    return this.section(T("Conexión"), h("div.tv-card.iu-home", h("p", h("b", c.local ? T("En la misma máquina que HMI") : host(c.address))), h("p.tv-hint", c.error || T("Conectada y funcionando.")),
      field(T("Nombre"), h("input.tv-input", { value: st.name, maxLength: 40, placeholder: this.houseName({ ...c, name: "" }), autocomplete: "off", on: { input: (e) => { st.name = e.target.value; } } })),
      h("div.tv-actions", this.btn(T("Guardar"), "tv-btn--sm", () => this.d.send({ type: "casa_connect", id: c.id, name: st.name })),
        twice(this, T("Desconectar"), "tv-btn--sm", () => this.d.send({ type: "casa_connect", forget: true, id: c.id }))), h("p.tv-hint", T("Desconectarla no apaga nada: lo publicado sigue andando."))));
  };

  // ------------------------------------------------------------ dónde viven
  const QR = /^https:\/\/[a-z0-9.-]+:\d+\/v\/[a-z0-9]{8}\/[0-9a-f]{32}$/i;           // casa/vinculo.py
  P._csConnect = function (o) {
    this._csBusy = true;
    this.d.send({ type: "casa_connect", ...o });
    this.render();
  };
  P._csScan = async function () {
    const qr = await scan({ title: T("Escaneá el QR de Infra"), hint: T("Apuntá a la pantalla de la máquina donde instalaste Infra."),
      valid: (t) => QR.test(t.trim()), wrong: T("Ese QR no es de una Infra.") });
    if (qr) this._csConnect({ address: qr.trim() });
  };
  P.vInUseSetup = function (s) {
    const c = this._casa, st = (this._csForm ??= { address: "", key: "", name: "" }), cmd = (x) => h("pre.tv-code.iu-cmd", h("code", x)), off = { disabled: !!this._csBusy };
    const send = () => {
      if (!st.address.trim() || !st.key.trim()) return this.d.toast(T("Faltan la dirección y el código."));
      this._csConnect({ address: st.address, key: st.key, name: st.name });
    };
    const input = (key, attrs) => h("input.tv-input", { value: st[key], autocomplete: "off", autocapitalize: "off", spellcheck: "false", ...attrs, on: { input: (e) => { st[key] = e.target.value; } } });
    return {
      title: c?.connected ? T("Sumar otra Infra") : T("Conectar Infra"),
      body: [
        h("p.tv-hint", c?.connected ? T`Hoy viven en: ${c.casas.map((x) => this.houseName(x)).join(", ")}. Si sumás otro lugar, al poner algo en uso elegís en cuál queda.`
          : T("HMI es el taller. Lo que te gusta y querés usar todos los días se muda a un lugar aparte, que sigue andando aunque HMI esté apagada o actualizándose.")),
        this.section(T("Conectarla"), h("div.tv-card.iu-home",
          h("p", T("Al terminar de instalarse, Infra muestra un QR en su pantalla.")),
          this.btn(this._csBusy ? T("Conectando…") : T("Escanear el QR"), "tv-btn--primary", () => this._csScan(), off)),
        h("details.tv-more.iu-form", { open: !!st.open, on: { toggle: (e) => { st.open = e.target.open; } } }, h("summary", T("Escribir la dirección y el código")),
          field(T("Dirección"), input("address", { placeholder: "https://192.168.1.50:8490", inputmode: "url" })),
          field(T("Código"), input("key", { placeholder: "K7M4-9TXQ" })),
          field(T("Nombre"), input("name", { maxLength: 40, placeholder: T("Opcional. Ej.: la del garaje") })),
          this.btn(this._csBusy ? T("Conectando…") : T("Conectar"), "", send, off))),
        this.section(T("¿Todavía no la instalaste?"),
          c?.casas.some((x) => x.local) ? null : h("details.tv-more", h("summary", T("En la misma máquina que HMI")), h("p.tv-hint", T("Lo más simple. En la carpeta de HMI, una sola vez:")), cmd(T("./hmictl infra instalar")), h("p.tv-hint", T("Se conecta sola."))),
          h("details.tv-more", h("summary", T("En otra máquina")), h("p.tv-hint", T("Una que quede siempre prendida; no necesita placa de video. Con el pendrive de HMI, elegí «Solo aplicaciones». Si ya tiene Linux, bajá HMI ahí y corré:")), cmd(T("./instalar --infra")),
            h("p.tv-hint", T("Para volver a ver el QR, en esa máquina:")), cmd(T("./hmictl infra clave")))),
      ],
    };
  };
}
