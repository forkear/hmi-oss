/* ============================================================
   MÁS — cinco entradas y todo adentro (TeamView, pestaña "settings")
   · Servidores: cada caja (HMI, las aplicaciones, los modelos) con su estado; tocarla la configura.
   · Agentes: el principal, qué modelo usa cada uno, skills, voces y lo programado.
   · Actualizaciones: HMI, OpenCode, Hermes y el sistema de cada máquina.
   · Personas (usersSection, team.js) y Este dispositivo (fondo, vidrio, avisos).
   Lo que ya existía sigue en su archivo (settings.js, system.js, inuse.js, voices.js, skills.js): acá solo se ordena.
   Cada cosa tiene un único lugar; desde otro lado se llega con un acceso, no con una copia.
   ============================================================ */

import { T } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const I = (d) => `<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
const ICON = {
  hmi: I('<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M8 20h8M12 16v4M7 12l3-3 2 2 4-4"/>'),
  casa: I('<rect x="4" y="4.5" width="16" height="6.5" rx="1.6"/><rect x="4" y="13" width="16" height="6.5" rx="1.6"/><path d="M7.5 7.8h.01M7.5 16.2h.01M11 7.8h5.5M11 16.2h5.5"/>'),
  chip: I('<rect x="6" y="6" width="12" height="12" rx="1.5"/><path d="M9 2.5V6M15 2.5V6M9 18v3.5M15 18v3.5M2.5 9H6M2.5 15H6M18 9h3.5M18 15h3.5"/>'),
  net: I('<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c5 5 5 12 0 17M12 3.5c-5 5-5 12 0 17"/>'),
  base: I('<ellipse cx="12" cy="6" rx="7.5" ry="3"/><path d="M4.5 6v12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3V6M4.5 12c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3"/>'),
  up: I('<path d="M12 19V6M6.5 11.5 12 6l5.5 5.5M5 21h14"/>'),
  face: I('<circle cx="12" cy="9" r="4"/><path d="M4.5 20a7.5 7.5 0 0 1 15 0"/>'),
  book: I('<path d="M12 6.5C10 5 7 4.5 3.5 4.5v13c3.5 0 6.5.5 8.5 2 2-1.5 5-2 8.5-2v-13C17 4.5 14 5 12 6.5zM12 6.5v13"/>'),
  voice: I('<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>'),
  bell: I('<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15zM10 20a2 2 0 0 0 4 0"/>'),
};
/** De qué entrada cuelga cada pantalla: ahí vuelve la flecha. */
export const PARENT = { main: "agents", models: "agents", skills: "agents", voices: "agents", notify: "device", knowspace: "know" };

export function installConfig(TeamView, k) {
  const { h, svg, display, mainName } = k;
  const P = TeamView.prototype;
  const chip = (text, kind = "") => h(`span.sy-chip${kind ? `.is-${kind}` : ""}`, text);
  const grp = (title, ...rows) => h("section.cfg-grp", title ? h("h3.more__label", title) : null, h("div.more__group", rows));
  const ic = (name) => h("span.sy-ic", { "aria-hidden": "true", html: ICON[name] });
  const tap = (name, title, sub, on, right = null, attrs = {}) => h("div.sy-row", attrs, h("button.sy-row__top.sy-row__tap", { type: "button", on: { click: on } }, ic(name),
    h("span.sy-row__main", h("span.sy-row__t", title), sub ? h("span.sy-row__s", sub) : null), h("span.sy-row__r", right, h("span.cfg-go", { "aria-hidden": "true" }))));
  const host = (u) => { try { return new URL(u).hostname; } catch { return u || ""; } };
  const short = (m) => String(m || "").split("/").pop().replace(/(-0000\d-of-0000\d)?\.gguf$/i, "");
  const go = (view, page) => view.d.openPage(page);

  /** Todo lo que estas pantallas y la portada de Más muestran, al día. */
  P.cfgAsk = function () {
    this._nodesAsked = true;
    this._csAsked = Date.now();
    if (can("backups")) this.bkAsk();
    for (const type of ["system", "versions", "nodes", "opencode", ...(can("casa") ? ["casa"] : []), ...(can("machine") ? ["machine"] : [])]) this.d.send({ type });
  };

  /** Las máquinas, si el rol puede verlas. */
  P._mcMine = function () { return (can("machine") && this._machines) || []; };

  /** Con una sola alcanza con «Infra»; con varias, cada una con su nombre. */
  P.houseTitle = function (c) { return c.name || (this._casa.casas.length > 1 ? this.houseName(c) : "Infra"); };

  // ------------------------------------------------------------ cómo está cada cosa
  /** Cada caja: { id, icon, name, sub, state: [texto, tono], bad: qué anda mal, meters }. */
  P.boxes = function () {
    const sys = this.d.system, st = sys?.health(), ms = this._mcMine(), own = ms.find((m) => m.id === "hmi"), out = [];
    const low = own && this.machineLow(own) ? T("Queda poco lugar en el disco") : "";
    out.push({ id: "hmi", icon: "hmi", name: "HMI", sub: T("Tus agentes y tus proyectos"), meters: sys?.meters() || [],
      state: !st ? null : st.kind === "bad" || low ? [T("Para revisar"), "bad"] : st.kind === "wait" ? [T("Atención"), "new"] : [T("Funciona"), "ok"],
      bad: st && st.kind !== "ok" ? st.title : low });
    const all = this._casa?.casas || [];
    for (const c of all) {
      const far = ms.find((m) => m.id === c.id), mine = this._casa.apps.filter((a) => a.casa === c.id), n = mine.filter((a) => a.versions.length).length, down = mine.filter((a) => a.state === "caida").map((a) => a.name);
      const where = c.local ? T("En la misma máquina que HMI") : host(c.address), name = this.houseTitle(c);
      const wrong = c.error ? (all.length > 1 ? T`${name} no responde` : T("Las aplicaciones no responden")) : down.length ? T`No arranca: ${down.join(", ")}` : far?.error || (far && this.machineLow(far)) ? T("La máquina de las aplicaciones necesita atención") : "";
      out.push({ id: c.id, icon: "casa", name, sub: [T("Tus aplicaciones"), name === "Infra" || c.name ? where : "", c.error ? "" : T`${n} en uso`].filter(Boolean).join(" · "),
        meters: far && !far.error ? this.machineMeters(far) : [], state: wrong ? [T("Para revisar"), "bad"] : [T("Funciona"), "ok"], bad: wrong });
    }
    for (const n of this.nodes || []) {
      const chat = n.models.filter((m) => n.info?.[m]?.chat !== false);
      out.push({ id: `node:${n.url}`, icon: "chip", name: n.name, model: true, sub: n.ok ? chat.slice(0, 2).map(short).join(", ") + (chat.length > 2 ? T` y ${chat.length - 2} más` : "") : host(n.url),
        meters: [], state: n.ok ? [T("Responde"), "ok"] : [T("No responde"), "bad"], bad: n.ok ? "" : T`${n.name} no responde` });
    }
    return out;
  };

  /** Lo que hay para instalar, en palabras. */
  P.pending = function () {
    const v = this.d.system?.versions() || {}, out = [];
    if (v.update?.status === "hay") out.push("HMI");
    if (v.opencode?.new) out.push("OpenCode");
    if (v.syndicoder?.new) out.push("Syndicoder");
    if (v.hermes?.new) out.push("Hermes");
    for (const m of this._mcMine()) if (!m.error && (m.pendientes || m.reiniciar)) out.push(m.id !== "hmi" ? T`el sistema de ${m.name || m.address}` : T("el sistema de la máquina"));
    return out;
  };

  /** Para la portada de Más: qué anda mal y una línea por entrada. */
  P.overview = function () {
    const save = this.backupLine();
    const boxes = this.boxes(), ready = !!(this.d.system?.health() && this.nodes), bad = boxes.filter((b) => b.bad), up = this.pending();
    return { ready, backups: save, bad: bad.map((b) => ({ id: b.id, text: b.bad })),
      servers: !ready ? "" : bad.length ? bad.map((b) => b.bad).join(" · ") : T`${boxes.length} funcionando`,
      updates: !this.d.system?.versions() ? "" : up.length ? T`Para instalar: ${up.join(", ")}` : T("Todo al día"), pending: up.length };
  };

  /** Llegó un estado o una versión: la tarjeta y las listas de Más se ponen al día. */
  P.onSystem = function () {
    if (this.isOpen && this.screen.kind === "settings" && this.page === "updates") {          // solo si cambió algo: no se mueve lo que se está leyendo
      const now = JSON.stringify([this.d.system?.versions(), this.d.system?.looking()]);
      if (now !== this._upWas) { this._upWas = now; this._soft(); }
      return;
    }
    if (this.isOpen && (this.screen.kind === "server" || (this.screen.kind === "settings" && this.page === "servers"))) this._soft();
  };

  const level = (l) => `is-${l}`;
  const meters = (list) => (list.length ? h("span.cfg-meters", list.map((m) => h(`span.cfg-meter.${level(m.level)}`, h("span", m.label, " ", h("b", m.text)),
    h("span.sy-gauge__bar", { "aria-hidden": "true" }, h("i", { style: `width:${Math.max(0, Math.min(100, m.used))}%` }))))) : null);
  P._box = function (b) {
    return h("button.tv-card.cfg-box", { type: "button", on: { click: () => this.push({ kind: "server", id: b.id }) } },
      h("span.cfg-box__top", ic(b.icon), h("span.sy-row__main", h("b.cfg-box__n", b.name), h("span.sy-row__s", b.sub)),
        b.state ? chip(...b.state) : null, h("span.cfg-go", { "aria-hidden": "true" })), meters(b.meters));
  };

  // ------------------------------------------------------------ Servidores
  P.vServers = function () {
    const action = this.helpBtn("equipo", "4-los-modelos");
    if (!this.d.system?.health() && !this.nodes) return { title: T("Servidores"), body: [skeleton("cards", 3)], action };
    const all = this.boxes(), c = this._casa, m = this.oc;
    const own = all.filter((b) => !b.model), models = all.filter((b) => b.model), accounts = m?.accounts?.length || 0;
    return { title: T("Servidores"), action, body: [
      h("div.cfg-boxes", own.map((b) => this._box(b))),
      c && !c.connected && can("casa_connect") ? grp("", tap("casa", T("Instalar o conectar Infra"), T("Para que las que te gusten queden siempre prendidas"), () => this.push({ kind: "inuseset" }))) : null,
      h("h3.more__label", T("Modelos")),
      this._lmState?.status && can("local_model") ? grp("", tap("chip", T("Modelo de esta máquina"), ["disponible", "falta"].includes(this._lmState.status) ? T("Tenés una placa de video: elegí uno") : this._lmState.active || this._lmState.model || "",
        () => this.push({ kind: "localmodel" }))) : null,
      this.nodes ? h("div.cfg-boxes", models.map((b) => this._box(b))) : skeleton("cards", 1),
      m ? grp("", tap("net", T("Modelos de internet"), accounts ? T`Cuentas: ${m.accounts.map((a) => a.name).join(", ")}` : T("Los gratis de OpenCode y tus cuentas con clave"), () => this.push({ kind: "server", id: "net" }))) : null,
      can("node_add") || can("casa_connect") ? h("button.sys-btn.sys-btn--go.cfg-wide", { type: "button", on: { click: () => { this.nodeForm = null; this.push({ kind: "serveradd" }); } } }, T("+ Agregar un servidor")) : null,
      h("button.sys-btn.cfg-wide", { type: "button", disabled: !!this.nodesBusy, on: { click: () => {
        this.nodesBusy = true; this.cfgAsk(); this.d.send({ type: "services", refresh: true }); this.d.send({ type: "nodes", refresh: true }); this.d.send({ type: "opencode", refresh: true }); this.render();
      } } }, this.nodesBusy ? T("Consultando…") : T("Volver a consultar los servidores")),
    ] };
  };

  P.vServer = function (s) {
    if (!s.asked) { s.asked = true; this.cfgAsk(); }
    const box = this.d.system?.box || {}, ms = this._mcMine(), all = this._casa;
    if (s.id === "hmi") {
      const m = ms.find((x) => x.id === "hmi");
      return { title: "HMI", sub: T("Tus agentes y tus proyectos"), body: [box.hero, m ? this.machineCare(m) : null, box.care] };
    }
    if (s.id === "net") return { title: T("Modelos de internet"), body: [this.oc ? this._internet(this.oc) : skeleton("rows", 3)].flat() };
    if (/^casa/.test(s.id)) {
      const c = all?.casas.find((x) => x.id === s.id);
      if (!c) return { title: "Infra", body: all ? this.empty(T("Ese servidor ya no está.")) : skeleton("cards", 2) };
      const far = ms.find((x) => x.id === c.id), apps = all.apps.filter((a) => a.casa === c.id && a.versions.length);
      return { title: this.houseTitle(c), sub: c.local ? T("En la misma máquina que HMI") : host(c.address), body: [
        c.error ? h("div.tv-card.iu-fail", h("p", c.error)) : null,
        far && !(far.error && c.error) ? this.machineCard(far) : null, far ? this.machineCare(far) : null,
        c.local ? grp("", tap("hmi", T("La máquina"), T("Es la de HMI: disco, memoria y reinicio están ahí"), () => this.push({ kind: "server", id: "hmi" }))) : null,
        apps.length ? grp(T`En uso · ${apps.length}`, apps.map((a) => tap("casa", a.name, a.state === "apagada" ? T("Apagada") : a.state === "caida" ? T("No arranca") : T("Siempre prendida"),
          () => (can("casa_do") ? this.push({ kind: "inuse", id: a.slug }) : this._csOpen(a.slug))))) : null,
        can("bases") && !c.error ? grp("", tap("base", T("Bases de datos"), T("Lo que guardan tus aplicaciones: sus tablas y sus datos"), () => this.push({ kind: "bases", id: c.id }))) : null,
        can("casa_connect") ? this.casaLink(c) : null] };
    }
    if (s.id.startsWith("net:")) return this.vService(s);
    const n = this.nodes?.find((x) => `node:${x.url}` === s.id);
    if (!n) return { title: T("Servidor"), body: this.nodes ? this.empty(T("Ese servidor ya no está.")) : skeleton("rows", 3) };
    return { title: n.name, sub: `${n.kind_label} · ${n.ok ? T("Responde") : T("No responde")}`, body: this._server(n) };
  };

  P.vServerAdd = function (s) {
    const back = () => { s.what = ""; this.render(); };
    if (s.what === "net") return { title: T("Modelo de internet"), body: [this._netForm(s, back)] };
    if (s.what === "models") return { title: T("Servidor de modelos"), body: [this._serverForm(back)] };
    const c = this._casa;
    return { title: T("Agregar un servidor"), body: [h("p.tv-hint", T("¿Para qué es?")), grp("",
      can("node_add") ? tap("chip", T("Para modelos"), T("Una computadora con llama.cpp, Ollama, LM Studio o similar"), () => { s.what = "models"; this.nodeForm = {}; this.render(); }) : null,
      can("opencode_account_add") ? tap("net", T("Un modelo de internet"), T("Claude, GPT, Gemini y otros, con tu clave"), () => { s.what = "net"; this.netError = ""; this.render(); }) : null,
      can("casa_connect") ? tap("casa", T("Para aplicaciones (Infra)"), c?.connected ? T("Sumar otra máquina donde queden andando") : T("Donde quedan andando las que usás todos los días"), () => this.push({ kind: "inuseset" })) : null)] };
  };

  // ------------------------------------------------------------ Agentes
  P.vAgentsCfg = function () {
    return { title: T("Agentes"), body: [
      grp("", tap("face", mainName(), T("Nombre, aspecto, voz, modelo y memoria"), () => go(this, "main"))),
      grp("", tap("chip", T("Qué modelo usa cada uno"), T("Y cuántos trabajan a la vez"), () => go(this, "models")),
        tap("book", T("Skills"), T("Lo que saben hacer: verlas, prenderlas y sumar las tuyas"), () => go(this, "skills")),
        tap("voice", T("Voz"), T("La de cada agente y cómo te escuchan"), () => go(this, "voices")))] };
  };

  /** Un renglón por agente: con qué trabaja; tocarlo lleva a cambiarlo. */
  P.whoUses = function () {
    if (!this.data) return null;
    const def = short(this.oc?.model);
    return grp(T("Cada agente"), tap("face", mainName(), short(this.mainNow?.model) || "…", () => { this.mainTab = "model"; go(this, "main"); }),
      this.subagents.map((p) => tap("chip", display(p), p.opencode ? short(p.opencode) : T`${def || "…"} · el de todos`, () => { (this.agentTab ??= new Map()).set(p.id, "settings"); this.push({ kind: "agent", id: p.id }); })));
  };

  // ------------------------------------------------------------ Actualizaciones
  P.vUpdates = function () {
    const box = this.d.system?.box || {}, ms = this._mcMine();
    return { title: T("Actualizaciones"), body: this.updatesBody(() => [box.versions, ms.map((m) => this.machineUpdates(m, ms.length > 1))]) };
  };

  // ------------------------------------------------------------ Este dispositivo
  P.vDevice = function () {
    return { title: T("Este dispositivo"), body: [h("p.tv-hint", T("Lo que elijas acá vale solo para este teléfono o computadora.")), this.d.look?.box,
      grp("", tap("bell", T("Avisos"), T("Cuándo y cómo enterarte de las tareas"), () => go(this, "notify")))] };
  };
}
