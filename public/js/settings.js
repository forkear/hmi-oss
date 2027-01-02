/* ============================================================
   MÁS — las pantallas de configuración (TeamView, pestaña "settings")
   Cómo se ordenan y sus portadas: config.js. Acá, el agente principal (nombre, aspecto, voz, modelo y memoria, todo en una pantalla) y los modelos: qué sabe hacer
   cada uno, probarlo, quién lo usa, qué contexto le conviene y cómo repartir el trabajo entre las computadoras.
   Todas usan las mismas piezas: grupo (grp), renglón (line) y etiqueta (chip), las de Sistema.
   ============================================================ */

import { T, LANG, LOCALE } from "./i18n.js";
import { unlockAudio } from "./audio.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const n1 = (v, d = 1) => Number(v).toLocaleString(LOCALE, { maximumFractionDigits: d });
const base = (m) => String(m || "").split("/").pop();
const short = (m) => base(m).replace(/(-0000\d-of-0000\d)?\.gguf$/i, "");
const same = (a, b) => base(a) === base(b);
const host = (u) => (u || "").replace(/^https?:\/\//, "").replace(/\/v1\/?$/, "");
/** La guía de la página web para conseguir la clave de cada servicio. */
export const guide = (pid) => `https://hmi.forkear.com/${LANG === "es" ? "es/instalar/modelos-de-internet" : "en/install/online-models"}/#${pid}`;
const ICON = {
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  chip: '<rect x="6" y="6" width="12" height="12" rx="1.5"/><path d="M9 2.5V6M15 2.5V6M9 18v3.5M15 18v3.5M2.5 9H6M2.5 15H6M18 9h3.5M18 15h3.5"/>',
  tag: '<path d="M4 4h8l8 8-8 8-8-8z"/><circle cx="8.5" cy="8.5" r="1.3"/>',
  face: '<circle cx="12" cy="9" r="4"/><path d="M4.5 20a7.5 7.5 0 0 1 15 0"/>',
  voice: '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  sound: '<path d="M4 9.5v5h3.5L12 18V6L7.5 9.5zM15.5 9a4 4 0 0 1 0 6M18 6.5a7.5 7.5 0 0 1 0 11"/>',
  gear: '<path d="M5 7h9M18 7h1M5 17h3M12 17h7"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
  note: '<path d="M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h5"/>',
};
/** Lo que puede saber hacer un modelo: [clave, nombre, qué significa]. */
const ABILITY = [["vision", T("Imágenes"), T("Mira fotos y capturas")], ["tools", T("Herramientas"), T("Usa herramientas: hace falta para programar y para manejar el equipo")],
  ["thinking", T("Piensa"), T("Puede razonar antes de contestar")], ["video", T("Video"), T("Entiende video")], ["audio", T("Audio"), T("Entiende audio")]];

export function installSettings(TeamView, k) {
  const { h, svg, display, mainName, field, kib, ago } = k;
  const P = TeamView.prototype;
  const icon = (name) => h("span.sy-ic", { "aria-hidden": "true", html: `<svg viewBox="0 0 24 24">${ICON[name]}</svg>` });
  const chip = (text, kind = "") => h(`span.sy-chip${kind ? `.is-${kind}` : ""}`, text);
  const grp = (title, ...rows) => h("section.cfg-grp", title ? h("h3.more__label", title) : null, h("div.more__group", rows));
  const line = (lead, title, sub, right = null, below = null) => h("div.sy-row", h("div.sy-row__top", typeof lead === "string" ? icon(lead) : lead,
    h("div.sy-row__main", h("span.sy-row__t", title), sub ? h("span.sy-row__s", sub) : null), right ? h("div.sy-row__r", right) : null),
    below ? h("div.sy-below", below) : null);
  const tap = (lead, title, sub, on, right = null) => h("div.sy-row", h("button.sy-row__top.sy-row__tap", { type: "button", on: { click: on } },
    typeof lead === "string" ? icon(lead) : lead, h("span.sy-row__main", h("span.sy-row__t", title), sub ? h("span.sy-row__s", sub) : null),
    h("span.sy-row__r", right, h("span.cfg-go", { "aria-hidden": "true" }))));
  const bad = (text) => (text ? h("p.sy-note.is-bad", { role: "alert" }, text) : null);
  const on = (v, page) => v.screen.kind === "settings" && v.page === page;

  P._askNodes = function () { if (!this.nodes && !this._nodesAsked) { this._nodesAsked = true; this.d.send({ type: "nodes" }); } };

  P.vSettings = function () {
    const page = this.page || "models";
    if (page === "servers") return this.vServers();
    if (page === "agents") return this.vAgentsCfg();
    if (page === "updates") return this.vUpdates();
    if (page === "backups") return this.vBackups();
    if (page === "know") return this.vKnow();
    if (page === "knowspace") return this.vKnowSpace();
    if (page === "timed") return this.vTimed();
    if (page === "device") return this.vDevice();
    if (page === "main") return this.vMain();
    if (page === "notify") return this.vNotify();
    if (page === "stats") return this.statsPage();
    if (page === "users") return { title: T("Personas"), body: [this.usersSection()].flat(), action: this.helpBtn("guia", "6-cuentas-y-roles") };
    if (page === "help") return this.vHelp();
    if (page === "voices") return this.vVoices();
    if (page === "skills") return this.vSkills();
    if (page === "styles") return this.vStyles();
    return this.vModels();
  };

  // ============================================================ el agente principal: todo en una pantalla
  P.vMain = function () {
    const tab = this.mainTab || "profile";
    const seg = h("div.tv-seg", { role: "tablist" }, [["profile", T("Perfil")], ["model", T("Modelo")], ["memory", T("Memoria")]].map(([id, label]) =>
      h("button", { type: "button", role: "tab", "aria-selected": String(tab === id), on: { click: () => { this.mainTab = id; this.renderTab(); } } }, label)));
    const body = tab === "memory" ? this._mainMemory() : tab === "model" ? this._mainModel() : this._mainProfile();
    return { title: mainName(), body: [seg, body].flat(Infinity) };
  };

  P._mainProfile = function () {
    const face = this.d.face, name = mainName();
    const input = h("input.tv-input", { "data-keep": "main-name", value: name, maxLength: 40, autocomplete: "off", spellcheck: "false", "aria-label": T("Nombre"), disabled: !can("main_name") });
    const save = h("button.sys-btn.sys-btn--go", { type: "button", hidden: !can("main_name"), on: { click: () => {
      const v = input.value.trim();
      if (!v) return this.d.toast(T("Escribí un nombre."));
      if (v === mainName()) return this.d.toast(T("Ya se llama así."));
      this.d.send({ type: "main_name", name: v });
      input.blur();
    } } }, T("Guardar"));
    const styles = h("div.cfg-picks", { role: "group", "aria-label": T("Aspecto") }, face.styles.map(([id, label]) =>
      h("button.tv-fchip", { type: "button", "aria-pressed": String(face.style() === id), on: { click: () => { face.setStyle(id); this.render(); } } }, label)));
    const tryRow = (label, list, fn) => [h("p.sy-row__s", label), h("div.cfg-picks", list.map(([id, text]) => h("button.tv-fchip", { type: "button", on: { click: () => fn(id) } }, text)))];
    return [
      face.box,
      grp(T("Nombre"), h("div.cfg-pad", h("div.tv-row2", input, save), h("p.sy-row__s", T("Cambia en toda la app, y así se presenta cuando le hablás.")))),
      grp(T("Aspecto"), h("div.cfg-pad", styles, h("p.sy-row__s", T("Vale para este dispositivo. Los más simples gastan menos batería.")),
        h("details.tv-more", h("summary", T("Probar ánimos y gestos")), tryRow(T("Ánimo"), face.moods, face.mood), tryRow(T("Gestos"), face.gestures, face.play)))),
      this._mainVoice(),
    ];
  };

  P._mainVoice = function () {
    this._askVoices();
    const m = this.vox, rows = [];
    if (!m) return grp(T("Voz"), skeleton("rows", 2));
    const id = this.people.find((p) => p.main)?.id || "default", cur = m.agents[id] || {};
    const all = [...m.installed.map((v) => ({ ...v, label: `${v.name} · ${v.country}`, group: "Piper" })),
      ...m.services.flatMap((s) => s.voices.map((v) => ({ key: v.key, label: v.name, group: s.name, speakers: [] })))];
    const v = all.find((x) => x.key === cur.key);
    const pick = (key, speaker = null) => { unlockAudio(); this.voxPlaying = `${key}|${speaker ?? ""}`; this.d.send({ type: "agent_voice", agent: id, key, speaker }); this.render(); };
    const off = !can("agent_voice");
    const sel = h("select.tv-input", { "aria-label": T("Voz"), disabled: off, on: { change: (e) => { const x = all.find((o) => o.key === e.target.value); e.target.blur(); pick(x.key, x.speakers?.[0]?.id ?? null); } } },
      v ? null : h("option", { value: "", selected: true }, cur.label || T("Elegí una voz")),
      [...new Set(all.map((x) => x.group))].map((g) => h("optgroup", { label: g }, all.filter((x) => x.group === g).map((x) => h("option", { value: x.key, selected: x.key === cur.key }, x.label)))));
    const spk = v?.speakers?.length ? h("select.tv-input", { "aria-label": T("Hablante"), disabled: off, on: { change: (e) => { e.target.blur(); pick(v.key, Number(e.target.value)); } } },
      v.speakers.map((x) => h("option", { value: x.id, selected: x.id === (cur.speaker ?? v.speakers[0].id) }, /^\D/.test(x.name) && x.name.length > 3 ? x.name : T`Hablante ${x.id + 1}`))) : null;
    rows.push(h("div.cfg-pad", h("div.tv-row2", sel, cur.key ? this._listenBtn(cur.key, cur.speaker ?? null, cur.label || "") : null), spk));
    const talks = this.d.voiceOn();
    rows.push(line("sound", T("Hablar en voz alta"), T("En este dispositivo"), h("button.cfg-switch", { type: "button", role: "switch", "aria-checked": String(talks), "aria-label": T("Hablar en voz alta"),
      on: { click: () => { this.d.enableVoice(!talks); this.render(); } } })));
    if (can("voice_download")) rows.push(tap("search", T("Buscar más voces"), T("En todos los idiomas"), () => { this.voxQ = ""; this.push({ kind: "voice", id: "piper" }); }));
    return grp(T("Voz"), rows);
  };

  P._mainModel = function () {
    this._askNodes();
    if (!this.nodes) return [grp(T("Con qué piensa"), skeleton("rows", 3))];
    const now = this.mainNow || {}, st = this.mainSt ??= {}, id = (u, m) => `${u}|${base(m)}`;
    const opts = [...this.nodes, ...(this.online || [])].filter((n) => n.ok).flatMap((n) => n.models.filter((m) => n.info?.[m]?.chat !== false).map((m) => ({ v: id(n.url, m), n, m, why: n.unfit?.[m]?.main })));
    const cur = id(now.url, now.model), known = opts.some((o) => o.v === cur), chosen = st.value ?? cur;
    const o = opts.find((x) => x.v === chosen);
    const sel = h("select.tv-input", { "aria-label": T("Con qué piensa"), disabled: !!st.busy || !can("main_model"), on: { change: (e) => { this.mainSt = { value: e.target.value }; e.target.blur(); this.render(); } } },
      known ? null : h("option", { value: cur, selected: chosen === cur }, `${short(now.model) || "?"} · ${T("no responde")}`),
      opts.map((x) => h("option", { value: x.v, selected: x.v === chosen, disabled: !!x.why }, `${short(x.m)} · ${x.n.name}${x.why ? ` (${x.why})` : ""}`)));
    return [
      grp(T("Con qué piensa"), h("div.cfg-pad", sel, o ? this._abilities(o.n, o.m) : null,
        chosen !== cur ? h("p.sy-row__s", T`Primero se prueba. Si anda, ${mainName()} se reinicia y vuelve en unos segundos.`) : null,
        bad(st.error && T`No se pudo: ${st.error}.`),
        h("div.sy-acts", chosen !== cur ? h("button.sys-btn.sys-btn--go", { type: "button", disabled: !!st.busy, on: { click: () => this._useMain(o.n.url, o.m) } }, st.busy ? T("Probando…") : T("Probar y usar")) : null,
          o ? h("button.sys-btn", { type: "button", on: { click: () => this.push({ kind: "model", id: `${o.n.url}|${o.m}` }) } }, T("Ver y probar este modelo")) : null))),
      this.visionSection(),
    ];
  };

  P._useMain = function (url, model) { this.mainSt = { value: `${url}|${base(model)}`, busy: true }; this.d.send({ type: "main_model", url, model }); this.render(); };
  P.mainModelDone = function (m) {
    this.mainSt = m.ok ? {} : { ...this.mainSt, busy: false, error: m.message };
    this.d.toast(m.ok ? m.message : T`No se pudo: ${m.message}.`, 6000);
    this._soft();
  };

  P._mainMemory = function () {
    const add = h("input.tv-input", { "data-keep": "mem-add", maxLength: 600, placeholder: T("ej. En la empresa usamos PostgreSQL"), autocomplete: "off", "aria-label": T`Enseñarle algo a ${mainName()}` });
    const go = () => { const text = add.value.trim(); if (!text) return this.d.toast(T("Escribí qué tiene que recordar.")); this.memBusy = true; this.d.send({ type: "memory_add", text }); };
    return [
      h("p.tv-hint", T`Lo que ${mainName()} recuerda del equipo y la empresa. Lo tiene presente en cada charla.`),
      can("memory_add") ? grp(T("Enseñarle algo"), h("div.cfg-pad", h("form.tv-row2", { on: { submit: (e) => { e.preventDefault(); go(); } } }, add, h("button.sys-btn.sys-btn--go", { type: "submit" }, T("Anotar"))))) : null,
      this.d.memory.box,
    ];
  };
  P.memoryAdded = function (m) {
    this.memBusy = false;
    this.d.toast(m.ok ? m.message : T`No se pudo: ${m.message}.`, 5000);
    const i = this.body.querySelector('[data-keep="mem-add"]');
    if (m.ok && i) i.value = "";
  };

  // ============================================================ modelos
  /** Cómo llama OpenCode a ese modelo («proveedor/modelo»), o "" si todavía no lo tiene. */
  P._ocId = function (n, m) {
    if (n.account) return (this.oc?.models || []).includes(`${n.account}/${m}`) ? `${n.account}/${m}` : "";
    const p = (this.oc?.providers || []).find((x) => host(x.url) === host(n.url));
    return p?.models.find((x) => same(x.id, m))?.id || "";       // la instalación guarda la ruta entera del archivo
  };
  P._programs = function (p) { const id = p.opencode || this.oc?.model || "", x = (this.oc?.providers || []).find((o) => id.startsWith(`${o.id}/`));
    return x?.models.find((o) => same(o.id, id))?.id || id; };
  /** Quién usa ese modelo: nombres para mostrar. */
  P._users = function (n, m) {
    const id = this._ocId(n, m), v = this.vision?.now;
    return [this.mainNow && host(this.mainNow.url) === host(n.url) && same(this.mainNow.model, m) ? mainName() : null,
      ...(id ? this.subagents.filter((p) => this._programs(p) === id).map(display) : []), v && host(v.url) === host(n.url) && same(v.model, m) ? T("las fotos") : null].filter(Boolean);
  };
  P._abilities = function (n, m) {
    const i = n.info?.[m] || {}, list = ABILITY.filter(([key]) => i[key]);
    return list.length ? h("div.cfg-chips", list.map(([, label]) => chip(label))) : null;
  };
  P._test = function (n, m) { return this.tests?.[`${n.url}|${base(m)}`]; };

  P.vModels = function () {
    this._askNodes();
    const m = this.oc, action = this.helpBtn("equipo", "4-los-modelos");
    if (!this.nodes) return { title: T("Qué modelo usa cada uno"), body: [grp("", skeleton("rows", 3))], action };
    const def = m?.available && !m.error ? this.modelSelect(m.model) : null;
    def?.addEventListener("change", () => { def.blur(); this.d.send({ type: "opencode_model", model: def.value }); });
    if (def && !can("opencode_model")) def.disabled = true;
    return { title: T("Qué modelo usa cada uno"), action, body: [
      this._teamCard(),
      this._sharing(),
      this.whoUses(),
      def ? grp(T("Para programar"), h("div.cfg-pad", h("p.sy-row__s", T("El que usan los agentes que no tienen uno propio.")), def)) : null,
      this.visionSection(),
      h("button.sys-btn.cfg-wide", { type: "button", on: { click: () => this.d.openPage("servers") } }, T("Ver los servidores y sus modelos")),
    ].flat() };
  };

  const HOW = { lmstudio: T("Se cambia en LM Studio, al cargar el modelo («Context Length»). Con LM Studio 0.4 o más nuevo se puede desde acá."),
    llamacpp: T("En llama.cpp se cambia con -c al arrancar el servidor (se reparte entre las sesiones de -np)."),
    ollama: T("En Ollama se cambia con OLLAMA_CONTEXT_LENGTH=65536 al arrancarlo.") };

  /** Cuántos agentes trabajan a la vez, y qué falta para que sean más. */
  P._teamCard = function () {
    const c = this.nodesCap, plan = c?.plan;
    if (!c?.by_node?.length) return null;
    const who = (id) => display(this.person(id) || { id });
    const by = c.by_node.map((n) => h("li", h("b", n.name), ": ", n.agents.map(who).join(", "), n.sessions === 0 ? T(" · no responde") : n.reserved ? (c.sharing?.lend ? T` · de a ${n.usable}, y uno más cuando nadie charla` : T` · de a ${n.usable}, y un lugar queda para la charla`) : T` · de a ${n.usable}`));
    const more = plan?.moves.length > 0, full = c.by_node.reduce((t, n) => t + n.agents.length, 0) <= c.total;
    return h(`div.sy-hero.is-${more ? "wait" : "ok"}`, h("span.sy-dot"), h("div",
      h("p.sy-hero__t", c.total === 1 ? T("Trabaja 1 agente a la vez") : T`Trabajan ${c.total} agentes a la vez`),
      h("p.sy-hero__s", more ? T`Podrían ser ${plan.best} si se reparten entre tus servidores.` : full ? T("Todos pueden trabajar al mismo tiempo.") : T("Los demás esperan su turno.")),
      h("ul.sy-list.cfg-by", by),
      more && can("team_spread") ? this.spreadAsk ? h("div.sy-ask", h("p", T("Estos cambian de modelo desde su próxima tarea:")),
        h("ul.sy-list", plan.moves.map((x) => h("li", T`${who(x.agent)} pasa a ${x.short}, en ${x.node}`))),
        h("div.sy-acts", h("button.sys-btn.sys-btn--go", { type: "button", on: { click: () => { this.spreadAsk = false; this.d.send({ type: "team_spread" }); this.render(); } } }, T("Repartir")),
          h("button.sys-btn.sys-btn--ghost", { type: "button", on: { click: () => { this.spreadAsk = false; this.render(); } } }, T("Cancelar"))))
        : h("div.sy-acts", h("button.sys-btn.sys-btn--go", { type: "button", on: { click: () => { this.spreadAsk = true; this.render(); } } }, T("Repartir el trabajo"))) : null,
      !more && !full ? h("div.cfg-tips", plan?.cant.length ? plan.cant.map((x) => h("p.sy-hero__s", h("b", T`${x.name} todavía no suma: `), `${x.model ? `${x.model} ` : ""}${x.why}. `, this.nodes?.find((n) => n.url === x.url && Object.values(n.info || {}).some((i) => i.loads)) ? T("Tocá el modelo, más abajo, para cambiarlo.") : /K/.test(x.why) ? HOW[x.kind] || "" : ""))
        : h("p.sy-hero__s", T("Para que trabajen más a la vez, sumá otra computadora con un modelo en Más → Servidores.")) ) : null));
  };

  /** Qué hacer cuando no alcanza el lugar (hmi/sharing.py). Solo se muestra lo que a esta instalación le sirve. */
  P._sharing = function () {
    const c = this.nodesCap, on = c?.sharing;
    if (!on) return null;
    const own = this.nodes.filter((n) => n.models?.length), row = (key, ico, title, text) => line(ico, title, text,
      h("button.cfg-switch", { type: "button", role: "switch", "aria-checked": String(!!on[key]), "aria-label": title, disabled: !can("node_sharing"), on: { click: () => {
        on[key] = !on[key]; this.d.send({ type: "node_sharing", [key]: on[key] }); this.render(); } } }));
    const rows = [
      c.by_node?.some((n) => n.reserved) ? row("lend", "chat", T("Prestar el lugar de la charla"), T`Si nadie habla con ${mainName()} por 10 minutos, ese lugar lo usa otro agente. Al volver, la respuesta puede tardar más hasta que termine.`) : null,
      own.length > 1 ? row("other_model", "chip", T("Usar otro modelo si el suyo está ocupado"), T("También si se repite en un error. Siempre en tus servidores, nunca en internet. Si otro servidor tiene el mismo modelo, lo usa sin preguntar.")) : null,
    ].filter(Boolean);
    return rows.length ? grp(T("Cuando no alcanza el lugar"), rows) : null;
  };

  P._server = function (n) {
    const chat = n.models.filter((m) => n.info?.[m]?.chat !== false), other = n.models.filter((m) => !chat.includes(m));
    const row = (m) => {
      const i = n.info?.[m] || {}, t = this._test(n, m), users = this._users(n, m);
      return h("div.sy-row", h("button.sy-row__top.sy-row__tap", { type: "button", on: { click: () => this.push({ kind: "model", id: `${n.url}|${m}` }) } }, icon("chip"),
        h("span.sy-row__main", h("span.sy-row__t", short(m)),
          h("span.sy-row__s", [i.context ? T`${kib(i.context)} de contexto` : "", t?.tps ? T`${n1(t.tps, 0)} tokens/s` : "", users.length ? (users.length === 1 && users[0] !== T("las fotos") ? T`lo usa ${users[0]}` : T`lo usan ${users.join(", ")}`) : T("sin usar")].filter(Boolean).join(" · ")),
          this._abilities(n, m)),
        h("span.sy-row__r", h("span.cfg-go", { "aria-hidden": "true" }))));
    };
    const shown = this.shownModels?.has(n.url) ? chat : chat.slice(0, 6);
    return [grp(T("Modelos"),
      n.ok ? shown.map(row) : this._serverDown(n),
      chat.length > shown.length ? tap("search", T`Ver ${chat.length - shown.length} más`, "", () => { (this.shownModels ??= new Set()).add(n.url); this.render(); }) : null,
      n.ok && other.length ? line("search", other.map(short).join(", "), T("Para buscar en textos: no conversa ni programa")) : null),
      n.ok ? h("div.sy-acts.cfg-check", this._checkBtn(n)) : null,
      grp(T("Ajustes"), line("gear", T("Dirección"), host(n.url)), this._serverSettings(n))];
  };

  /** No responde: por qué, qué mirar, cuándo anduvo por última vez y probar de nuevo. */
  P._serverDown = function (n) {
    const [title, todo] = {
      apagada: [T("La máquina no contesta"), T("Puede estar apagada, suspendida, sin red, o con un firewall que no deja entrar. Prendela y probá de nuevo.")],
      programa: [T("La máquina está prendida, pero el programa de modelos no"), T`En ${host(n.url)} no hay nada escuchando. Abrí ahí ${n.kind ? n.kind_label : T("el programa de modelos")} y poné en marcha su servidor. Si ya está abierto, fijate que acepte conexiones de la red y que el puerto sea ese.`],
      nombre: [T("No encuentro esa máquina en la red"), T("El nombre no lleva a ninguna dirección. Si cambió, quitá el servidor y agregalo con el nuevo, o con su número (como 192.168.1.30).")],
      tarda: [T("Contesta, pero tarda demasiado"), T("Puede estar muy ocupado o cargando un modelo. Probá en un rato.")],
      cargando: [T("Está cargando el modelo"), T("Ya casi: probá en un minuto.")],
      clave: [T("No acepta la clave"), T("La clave guardada no sirve o falta. Agregá el servidor de nuevo, con la misma dirección y la clave correcta.")],
    }[n.why] || [T("Contesta, pero no como un servidor de modelos"), T("En esa dirección hay otra cosa, o al programa le falta algo. Revisá la dirección y el puerto.")];
    const users = [...new Set((n.last || []).flatMap((m) => this._users(n, m)))];
    return h("div.sy-row", h("div.sy-row__top", icon("chip"), h("div.sy-row__main", h("span.sy-row__t", title), h("span.sy-row__s", todo))),
      h("div.sy-below",
        h("p", n.seen ? T`Respondió por última vez: ${ago(n.seen)}.` : T("Todavía no lo vi responder."), n.last?.length ? ` ${T`Tenía: ${n.last.slice(0, 2).map(short).join(", ")}.`}` : ""),
        users.length ? h("p", T`Lo usan: ${users.join(", ")}. Mientras no responda, esperan o usan otro.`) : null,
        h("div.sy-acts", this._checkBtn(n, true)), n.tried ? h("p.sy-row__s", { role: "status" }, T`Lo probé ${ago(n.tried)}.`) : null));
  };
  P._checkBtn = function (n, go = false) {
    const now = this.nodeCheck === n.url;
    return h(`button.sys-btn${go ? ".sys-btn--go" : ""}`, { type: "button", disabled: now, on: { click: () => { this.nodeCheck = n.url; this.d.send({ type: "node_check", url: n.url }); this.render(); } } },
      now ? T("Probando…") : T("Volver a probar"));
  };

  P._serverSettings = function (n) {
    const d = n.declared || {}, ask = n.ok && can("node_declare") && (!n.context || !n.sessions || d.context || d.sessions);
    const ci = h("input.tv-input", { "data-keep": `ctx:${n.url}`, type: "number", min: 2, value: d.context ? Math.round(d.context / 1024) : "", placeholder: n.context ? kib(n.context) : T("ej. 64") });
    const si = h("input.tv-input", { "data-keep": `ses:${n.url}`, type: "number", min: 1, max: 64, value: d.sessions || "", placeholder: n.sessions || T("ej. 2") });
    const name = h("input.tv-input", { "data-keep": `name:${n.url}`, value: n.name, maxLength: 60, autocomplete: "off", "aria-label": T("Nombre") });
    return h("div.sy-fold",
      can("node_rename") ? h("div.tv-row2", field(T("Nombre"), name), h("button.sys-btn", { type: "button", on: { click: () => {
        const v = name.value.trim();
        if (!v || v === n.name) return this.d.toast(v ? T("Ya se llama así.") : T("Escribí un nombre."));
        name.blur(); this.d.send({ type: "node_rename", url: n.url, name: v });
      } } }, T("Guardar"))) : null,
      n.ok ? h("p", n.sessions ? T`Atiende ${n.sessions} ${n.sessions === 1 ? T("pedido") : T("pedidos")} a la vez${n.busy ? T`, ${n.busy} en uso ahora` : ""}. Contestó en ${n1(n.took || 0, 2)} s.` : T("No informa cuántos pedidos atiende a la vez: se cuenta 1.")) : null,
      n.reach === false ? bad(T("Los agentes todavía no llegan a este servidor. En la máquina, corré ./hmictl actualizar.")) : null,
      ask ? [h("div.tv-row2", field(T("Contexto (K)"), ci), field(T("Pedidos a la vez"), si)), h("p.sy-row__s", T("Solo si el servidor no lo informa. Vacío: lo que diga el servidor.")),
        h("div.sy-acts", h("button.sys-btn", { type: "button", on: { click: () => this.d.send({ type: "node_declare", url: n.url, context: ci.value ? Math.round(Number(ci.value) * 1024) : 0, sessions: si.value ? Number(si.value) : 0 }) } }, T("Guardar")))] : null,
      n.source !== "hermes" && !this._isMain(n) && can("node_remove") ? h("div.sy-acts", h("button.sys-btn.sys-btn--danger", { type: "button", on: { click: () => {
        if (this.nodeSure !== n.url) { this.nodeSure = n.url; this.render(); return; }
        this.nodeSure = ""; this.d.send({ type: "node_remove", url: n.url });
      } } }, this.nodeSure === n.url ? T("¿Quitar? Tocá de nuevo") : T("Quitar este servidor"))) : this._isMain(n) ? h("p", T`Lo usa ${mainName()}: para quitarlo, primero dale otro modelo.`) : null);
  };
  P._isMain = function (n) { return !!this.mainNow && host(this.mainNow.url) === host(n.url); };

  P._serverForm = function (back) {
    const f = this.nodeForm || {};
    const inp = (id, attrs) => h("input.tv-input", { "data-keep": `node-${id}`, value: f[id] || "", autocomplete: "off", ...attrs });
    const url = inp("url", { type: "url", inputmode: "url", autocapitalize: "none", placeholder: "http://192.168.1.30:8080/v1" });
    const name = inp("name", { maxLength: 60, placeholder: T("ej. PC del taller") });
    const key = inp("key", { type: "password", placeholder: T("solo si el servidor la pide") });
    return grp("", h("div.cfg-pad",
      h("p.sy-row__s", T("Una computadora de tu red con llama.cpp, Ollama, LM Studio, MLX o cualquier servidor compatible con OpenAI.")),
      field(T("Dirección"), url), field(T("Nombre"), name), field(T("Clave (opcional)"), key),
      h("div.sy-acts", h("button.sys-btn.sys-btn--go", { type: "button", disabled: !!this.nodesBusy, on: { click: () => {
        this.nodeForm = { url: url.value, name: name.value, key: key.value };
        this.nodesBusy = true;
        this.d.send({ type: "node_add", ...this.nodeForm });
        this.render();
      } } }, this.nodesBusy ? T("Probando…") : T("Agregar")), h("button.sys-btn.sys-btn--ghost", { type: "button", on: { click: back } }, T("Cancelar")))));
  };

  P._netNode = function (pid) { return (this.online || []).find((n) => n.account === pid); };
  P._anyNode = function (url) { return [...(this.nodes || []), ...(this.online || [])].find((n) => n.url === url); };

  /** Conectar un servicio de internet: se elige de la lista y se pega la clave. HMI ya sabe lo demás. */
  P._netForm = function (s, back) {
    if (!this.oc) { if (!s.asked) { s.asked = true; this.d.send({ type: "opencode" }); } return skeleton("rows", 3); }
    const have = new Set((this.oc.accounts || []).map((a) => a.id)), list = (this.oc.catalog || []).filter((c) => !have.has(c.id));
    if (!list.length) return this.empty(T("Ya están todos conectados."));
    if (!list.some((c) => c.id === s.pid)) s.pid = list[0].id;
    const c = list.find((x) => x.id === s.pid), name = c.name.replace(/ \(.*/, "");
    const key = h("input.tv-input", { "data-keep": "net-key", type: "password", autocomplete: "off", spellcheck: "false", value: this.netKey || "", placeholder: T("Pegala entera"), maxLength: 400, on: { input: (e) => { this.netKey = e.target.value; } } });
    return grp("", h("form.cfg-pad", { on: { submit: (e) => {
      e.preventDefault();
      if (this.accBusy) return;
      const v = key.value.trim();
      if (v.length < 8) { this.d.toast(T("Pegá la clave completa.")); key.focus(); return; }
      this.netKey = v; this.netError = ""; this.accBusy = true; key.blur();
      this.d.send({ type: "opencode_account_add", provider: c.id, key: v });
      this.render();
    } } },
    field(T("¿De quién?"), h("select.tv-input", { disabled: !!this.accBusy, on: { change: (e) => { s.pid = e.target.value; this.netKey = this.netError = ""; e.target.blur(); this.render(); } } }, list.map((x) => h("option", { value: x.id, selected: x.id === c.id }, x.name)))),
    field(T("Clave (API key)"), key),
    h("p.sy-row__s", T`La clave se crea en la página de ${name}. `, h("a", { href: guide(c.id), target: "_blank", rel: "noopener noreferrer" }, T("Cómo conseguirla, paso a paso"))),
    bad(this.netError && T`No se pudo: ${this.netError}.`),
    h("p.sy-row__s", T`Lo que lean estos modelos sale de tu casa hacia ${name}, y se paga por lo que se use. Queda conectado, pero nadie lo usa hasta que lo elijas.`),
    h("div.sy-acts", h("button.sys-btn.sys-btn--go", { type: "submit", disabled: !!this.accBusy }, this.accBusy ? T("Probando la clave…") : T("Conectar")),
      h("button.sys-btn.sys-btn--ghost", { type: "button", on: { click: back } }, T("Cancelar")))));
  };

  /** Un servicio de internet conectado: qué modelo, quién lo usa, cuánto se gastó y quitarlo. */
  P.vService = function (s) {
    this._askNodes();
    if (!this._svcAsked) { this._svcAsked = true; this.d.send({ type: "services" }); }
    const pid = s.id.slice(4), a = this.oc?.accounts?.find((x) => x.id === pid), n = this._netNode(pid), name = a?.name || n?.name || pid, svc = (this.services || []).find((x) => x.id === pid);
    if (!this.oc || !this.nodes || !this.online) return { title: name, body: skeleton("rows", 3) };
    if (!a) return { title: name, body: this.empty(T("Ese servicio ya no está conectado.")) };
    const body = [];
    if (n?.ok && n.models.length) {
      const used = [...n.models].find((m) => this._users(n, m).length);
      if (!n.models.includes(s.model)) s.model = used || n.models[0];
      const label = (m) => n.info?.[m]?.label || m, i = n.info?.[s.model] || {};
      body.push(grp(T("Modelo"), h("div.cfg-pad",
        h("select.tv-input", { "aria-label": T("Modelo"), on: { change: (e) => { s.model = e.target.value; this.mainAsk = false; this.mainSt = {}; e.target.blur(); this.render(); } } },
          n.models.map((m) => { const who = this._users(n, m); return h("option", { value: m, selected: m === s.model }, label(m) + (who.length ? ` · ${who.join(", ")}` : "")); })),
        h("div.cfg-chips", i.vision ? chip(T("Imágenes")) : null, i.tools ? chip(T("Herramientas")) : null, i.context ? chip(T`${i.context >= 1e6 ? `${n1(i.context / 1e6)}M` : `${n1(i.context / 1000, 0)}K`} de contexto`) : null))), this._modelUsers(n, s.model));
    } else if (n) {
      body.push(grp("", h("div.cfg-pad", bad(n.why === "clave" ? T("Ya no acepta la clave: puede estar vencida o borrada. Quitalo y conectalo de nuevo con otra.") : T("No contesta en este momento.")),
        h("div.sy-acts", h("button.sys-btn", { type: "button", disabled: !!this.nodesBusy, on: { click: () => { this.nodesBusy = true; this.d.send({ type: "nodes", refresh: true }); this.render(); } } }, this.nodesBusy ? T("Probando…") : T("Volver a probar"))))));
    }
    const main = n && this._isMain(n);
    body.push(svc ? grp(T("Gasto"), line("chip", T("Lo que gastó HMI"), main ? T`El tope vale para los agentes, no para las charlas con ${mainName()}. Poné uno también en la página del servicio.` : T("También podés poner un tope en la página del servicio."), null, this._service(svc))) : null,
      h("p.tv-hint", T("Lo que lean estos modelos sale de tu casa."), " ", h("a", { href: guide(pid), target: "_blank", rel: "noopener noreferrer" }, T("Claves, precios y topes"))),
      can("opencode_account_remove") ? main ? h("p.tv-hint", T`Lo usa ${mainName()}: para quitarlo, primero dale otro modelo.`) : h("button.sys-btn.sys-btn--danger.cfg-wide", { type: "button", on: { click: () => {
        if (this.netSure !== pid) { this.netSure = pid; this.render(); return; }
        this.netSure = ""; this.d.send({ type: "opencode_account_remove", provider: pid });
      } } }, this.netSure === pid ? T("¿Quitar? Tocá de nuevo") : T("Quitar este servicio")) : null);
    return { title: name, sub: !n ? T("Para programar") : n.ok ? T("Conectado") : T("No responde"), body };
  };

  /** Modelos de internet: los gratis de OpenCode y las cuentas con clave. */
  P._internet = function (m) {
    const count = (pid) => (m.models || []).filter((id) => id.startsWith(`${pid}/`)).length;
    const free = (m.models || []).filter((id) => id.startsWith("opencode/"));
    const have = new Set((m.accounts || []).map((a) => a.id)), left = (m.catalog || []).filter((c) => !have.has(c.id));
    if (!this._svcAsked) { this._svcAsked = true; this.d.send({ type: "services" }); }
    const svc = new Map((this.services || []).map((s) => [s.id, s]));
    const rows = [line("chip", T("Gratis de OpenCode"), free.length ? T`${free.length} modelos, sin cuenta: ${free.map((id) => id.slice(9)).join(", ")}` : T("No aparecen: hace falta salir a internet"), null, this._service(svc.get("opencode-free")))];
    for (const s of svc.values()) if (s.id !== "opencode-free" && !have.has(s.id)) rows.push(line("chip", s.name, T("Servidor cargado por su dirección"), null, this._service(s)));
    for (const a of m.accounts || []) rows.push(tap("chip", a.name, T`${this._netNode(a.id)?.models.length || count(a.id)} modelos`, () => this.push({ kind: "server", id: `net:${a.id}` })));
    if (left.length && can("opencode_account_add")) rows.push(tap("note", T("Conectar otro"), left.slice(0, 4).map((c) => c.name.replace(/ \(.*/, "")).join(", ") + "…", () => { this.netError = ""; this.push({ kind: "serveradd", what: "net" }); }));
    return [grp(T("De internet"), rows), h("p.tv-hint", T("Con estos, el código de la tarea sale de tu red. Se eligen en «Para programar» o en los ajustes de cada agente."))];
  };

  /** Un servicio: lo que gastó la HMI, lo que queda (si el servicio lo dice) y el tope por día. */
  P._service = function (s) {
    if (!s) return null;
    const num = (n) => n1(Math.round(n), 0);
    const say = (x) => [T`${num(x.tokens)} tokens`, x.usd >= 0.005 ? `US$ ${x.usd.toFixed(2)}` : null].filter(Boolean).join(" · ");
    const cap = s.limit, mine = can("service_limit"), d = this.svcDraft?.id === s.id ? this.svcDraft : null;
    const pct = cap ? Math.min(100, 100 * s.today[cap.unit] / cap.value) : 0;
    const save = (value) => { this.d.send({ type: "service_limit", id: s.id, unit: d?.unit || "tokens", value }); this.svcDraft = null; this.render(); };
    const val = d ? h("input.tv-input", { "data-keep": `svc-${s.id}`, type: "number", inputmode: "decimal", min: "0", step: "any", value: d.value, placeholder: d.unit === "usd" ? "2" : "500000", "aria-label": T("Tope por día"), on: { input: (e) => { d.value = e.target.value; } } }) : null;
    return [
      s.trouble ? bad(s.trouble[0].toUpperCase() + s.trouble.slice(1)) : null,
      h("p.sy-row__s", T`Gastó la HMI hoy: ${say(s.today)}. Este mes: ${say(s.month)}.`),
      s.left ? h("p.sy-row__s", s.left) : null,
      cap ? h(`div.sy-gauge.is-${s.full ? "bad" : pct > 80 ? "wait" : "ok"}.cfg-cap`, h("div.sy-gauge__bar", { role: "img", "aria-label": T`${Math.round(pct)}% del tope de hoy` }, h("i", { style: `width:${pct}%` }))) : null,
      cap ? h("p.sy-row__s", s.full ? T`Llegó al tope de hoy (${cap.unit === "usd" ? `US$ ${cap.value}` : T`${num(cap.value)} tokens`}): los agentes siguen con otro modelo hasta mañana.`
        : T`Tope por día: ${cap.unit === "usd" ? `US$ ${cap.value}` : T`${num(cap.value)} tokens`}`) : null,
      d ? [h("div.tv-row2.cfg-capform", field(T("Tope por día"), val), field(T("En"), h("select.tv-input", { on: { change: (e) => { d.unit = e.target.value; e.target.blur(); this.render(); } } },
        [["tokens", T("tokens")], ["usd", T("dólares")]].map(([v, t]) => h("option", { value: v, selected: v === d.unit }, t))))),
        h("p.sy-row__s", d.unit === "usd" ? T("Solo cuenta si OpenCode conoce el precio del modelo. Si el gasto queda en cero, usá tokens.") : T("Cuenta lo nuevo que lee el modelo y lo que escribe. Vale para los agentes, no para charlar.")),
        h("div.sy-acts", h("button.sys-btn.sys-btn--go", { type: "button", on: { click: () => save(Number(val.value) || 0) } }, T("Guardar")),
          cap ? h("button.sys-btn.sys-btn--danger", { type: "button", on: { click: () => save(0) } }, T("Sacar el tope")) : null,
          h("button.sys-btn.sys-btn--ghost", { type: "button", on: { click: () => { this.svcDraft = null; this.render(); } } }, T("Cancelar")))]
        : mine ? h("div.sy-acts", h("button.sys-btn", { type: "button", on: { click: () => { this.svcDraft = { id: s.id, unit: cap?.unit || "tokens", value: cap?.value || "" }; this.render(); } } }, cap ? T("Cambiar el tope") : T("Poner un tope por día"))) : null,
    ];
  };
  P.setServices = function (m) {
    if (m.error) { this.d.toast(m.error); return; }
    this.services = m.items || this.services;
    if (m.message) this.d.toast(m.message);
    if (on(this, "models") || ["server", "settings"].includes(this.screen.kind)) this._soft();
  };

  // ============================================================ un modelo
  P.modelTested = function (m) {
    const k = `${m.url}|${base(m.model)}`;
    this.testing ??= new Map();
    if (m.step) this.testing.set(k, { step: m.step });
    else if (m.error) this.testing.set(k, { error: m.error });
    else { this.testing.delete(k); this.tests = { ...this.tests, [k]: m.result }; }
    if (["model", "server"].includes(this.screen.kind) || on(this, "models")) this._soft();
  };

  P.vModel = function (s) {
    this._askNodes();
    const at = s.id.indexOf("|"), url = s.id.slice(0, at), m = s.id.slice(at + 1), n = this._anyNode(url);
    if (!this.nodes) return { title: short(m), body: [skeleton("rows", 3)] };
    if (!n?.ok || !n.models.includes(m)) return { title: short(m), body: [this.empty(T("Su servidor no responde o ya no tiene este modelo."))] };
    const i = n.info?.[m] || {}, t = this._test(n, m), run = this.testing?.get(`${n.url}|${base(m)}`), busy = !!run?.step;
    const cell = (label, value, unit, sub) => h("div.sy-gauge.is-ok", h("span.sy-gauge__l", label), h("b.sy-gauge__v", value, unit ? h("small", ` ${unit}`) : null), h("span.sy-gauge__s", sub));
    const can_ = ABILITY.map(([key, label, what]) => {
      const says = i[key], proved = t?.[key];
      const c = proved === true ? chip(T("Probado"), "ok") : proved === false ? chip(T("Falló la prueba"), "bad") : says === true ? chip(T("Sí"), "ok") : says === false ? chip(T("No")) : chip(T("No lo informa"));
      return line(key === "vision" ? "eye" : key === "audio" ? "sound" : "chip", label, key === "vision" && t?.seen && proved !== undefined ? T`Le mostré un dibujo. Dijo: «${t.seen}»` : what, c);
    });
    return { title: short(m), sub: n.name, body: [
      h("div.sy-hero.is-ok.cfg-one", h("div.sy-gauges",
        cell(T("Contexto"), i.context ? n1(i.context / 1024, 0) : "–", "K", i.max_context > i.context ? T`admite ${i.max_context >= 1048576 ? `${n1(i.max_context / 1048576)}M` : kib(i.max_context)}` : T("por charla")),
        cell(T("Velocidad"), t?.tps ? n1(t.tps, 0) : "–", "", t?.tps ? T("tokens/s") : T("sin probar")),
        cell(T("Empieza en"), t ? n1(t.ttft, 1) : "–", t ? "s" : "", i.quant || (i.size_gb ? `${n1(i.size_gb, 0)} GB` : "")))),
      h("div.cfg-test", h("button.sys-btn.sys-btn--go.cfg-wide", { type: "button", disabled: busy, hidden: !can("model_test"), on: { click: () => {
        (this.testing ??= new Map()).set(`${n.url}|${base(m)}`, { step: T("Empezando…") });
        this.d.send({ type: "model_test", url: n.url, model: m }); this.render();
      } } }, busy ? run.step : t ? T("Probar otra vez") : T("Probar este modelo")),
      bad(run?.error && T`No se pudo: ${run.error}.`),
      n.busy && !busy ? h("p.sy-row__s", T("El servidor está trabajando ahora: la velocidad puede dar más baja.")) : null),
      grp(T("Qué sabe hacer"), can_),
      this._modelUsers(n, m),
      this._serverContext(n, m),
      this._modelContext(n, m),
      this._modelSyndicoder(n, m),
    ] };
  };

  P._modelUsers = function (n, m) {
    const id = this._ocId(n, m), why = n.unfit?.[m] || {}, isMain = this._isMain(n) && same(this.mainNow.model, m), v = this.vision?.now;
    const eyes = v && host(v.url) === host(n.url) && same(v.model, m), rows = [], st = this.mainSt ??= {};
    const go = (label, fn, dis = false) => h("button.sys-btn", { type: "button", disabled: dis, on: { click: fn } }, label);
    rows.push(line("face", mainName(), isMain ? T("Piensa con este modelo") : why.main ? T`No alcanza: ${why.main}` : T("Piensa con otro"),
      isMain ? chip(T("En uso"), "ok") : !why.main && can("main_model") && !this.mainAsk ? go(st.busy ? T("Probando…") : T("Usar"), () => { this.mainAsk = true; this.render(); }, !!st.busy) : null,
      this.mainAsk && !isMain ? h("div.sy-ask", h("p", T`Primero se prueba. Si anda, ${mainName()} se reinicia y vuelve en unos segundos.`), h("div.sy-acts",
        h("button.sys-btn.sys-btn--go", { type: "button", on: { click: () => { this.mainAsk = false; this._useMain(n.url, m); } } }, T("Probar y usar")),
        h("button.sys-btn.sys-btn--ghost", { type: "button", on: { click: () => { this.mainAsk = false; this.render(); } } }, T("Cancelar")))) : bad(!isMain && st.error && T`No se pudo: ${st.error}.`)));
    if ((n.vision || []).includes(m)) rows.push(line("eye", T("Mirar las fotos"), eyes ? T("Las mira este modelo") : T("Las mira otro"), eyes ? chip(T("En uso"), "ok")
      : can("vision_save") ? go(this.eyesSt?.busy ? T("Probando…") : T("Usar"), () => { this.eyesSt = { value: `${n.url}|${m}`, busy: "vision_save" }; this.d.send({ type: "vision_save", url: n.url, model: m }); this.render(); }, !!this.eyesSt?.busy) : null, bad(this.eyesSt?.error)));
    if (this.subagents.length) {
      const allowed = can("agent_opencode") && id && !why.code;
      rows.push(line("chip", T("Programar"), why.code ? T`No alcanza: ${why.code}` : n.account && !id ? T("OpenCode, el programa con el que trabajan los agentes, todavía no lo conoce: para programar, elegí otro de la lista.") : T("Tocá los agentes que trabajan con este modelo. Vale desde su próxima tarea."), null,
        h("div.tv-crew", this.subagents.map((p) => {
          const uses = !!id && this._programs(p) === id;
          return h("button.tv-fchip", { type: "button", "aria-pressed": String(uses), disabled: !allowed && !uses, on: { click: () => {
            if (uses && !p.opencode) return this.d.toast(T("Es el modelo predeterminado: para cambiarlo, tocá a este agente en otro modelo."), 5000);
            p.opencode = uses ? "" : id;
            this._dirty();
            this.d.send({ type: "agent_opencode", agent: p.id, model: p.opencode });
            this.render();
          } } }, this.avatar(p, "sm"), display(p));
        }))));
    }
    return grp(T("Quién lo usa"), rows);
  };

  /** Con cuánto contexto está cargado en su servidor. LM Studio deja cambiarlo desde acá; en los demás se dice cómo. */
  P._serverContext = function (n, m) {
    const i = n.info?.[m] || {};
    if (i.chat === false || (!i.loads && !HOW[n.kind])) return null;
    const title = T("Contexto del servidor");
    if (!i.loads || !can("node_load")) return !i.loads && n.unfit?.[m]?.code ? grp(title, h("div.cfg-pad", h("p.sy-row__s", HOW[n.kind]))) : null;
    const id = `${n.url}|${m}`, st = this.loadSt?.id === id ? this.loadSt : {}, now = i.loaded === false ? 0 : i.context || 0;
    const opts = [...new Set([8, 16, 32, 48, 64, 96, 128].map((k) => k * 1024).filter((v) => v <= (i.max_context || 0)).concat(now || []))].sort((a, b) => a - b);
    const want = st.value || now || opts.find((v) => v >= 32768) || opts.at(-1), other = n.models.filter((x) => x !== m && n.info?.[x]?.loads && n.info[x].loaded);
    const sel = h("select.tv-input", { "aria-label": title, disabled: !!st.busy, on: { change: (e) => { this.loadSt = { id, value: Number(e.target.value) }; e.target.blur(); this.render(); } } },
      opts.map((v) => h("option", { value: v, selected: v === want }, `${kib(v)}${v === now ? T(" · ahora") : v < 32768 ? T(" · no alcanza para programar") : ""}`)));
    return grp(title, h("div.cfg-pad",
      h("p.sy-row__s", now ? T`LM Studio lo tiene cargado con ${kib(now)}. Para programar hacen falta 32K o más.` : T("LM Studio lo tiene descargado, pero no está cargado en memoria.")), sel,
      want !== now ? h("p.sy-row__s", T("Más contexto ocupa más memoria de video en esa computadora. El modelo se vuelve a cargar y no contesta mientras tanto; si no se puede, queda como estaba."),
        other.length ? T` Se saca de la memoria ${other.map(short).join(", ")}.` : "") : null,
      bad(st.error && T`No se pudo: ${st.error}.`),
      want !== now ? h("div.sy-acts", h("button.sys-btn.sys-btn--go", { type: "button", disabled: !!st.busy, on: { click: () => {
        this.loadSt = { id, value: want, busy: true }; this.d.send({ type: "node_load", url: n.url, model: m, context: want }); this.render();
      } } }, st.busy ? T("Cargando… puede tardar unos minutos") : T`Cargar con ${kib(want)}`)) : null));
  };

  /** Contexto para programar: cómo le fue con cada uno, y un botón para usar el que mejor anduvo. */
  P._modelContext = function (n, m) {
    const id = this._ocId(n, m), c = this.ctx, r = (c?.opencode || []).find((x) => x.model === id), a = c?.advice?.[id];
    if (!r || n.unfit?.[m]?.code) return null;
    const set = (value) => { this.ctxDraft.delete(id); this.d.send({ type: "team_context_set", model: id, value }); };
    const now = r.value || r.original || r.server || r.max, cap = (x) => T`${kib(x)} · resume la charla a los ~${kib(Math.max(0, x - Math.min(r.output || 32000, Math.max(4096, Math.floor(x / 4)))))}`;
    const tried = a?.tried || [], best = tried.find((t) => t.best), cur = tried.find((t) => t.current), mine = can("team_context_set");
    const left = (a?.enough || 8) - (cur?.runs || 0);
    const out = h("p.sy-row__s", { "aria-live": "polite" }, cap(now));
    const tasks = (x) => (x === 1 ? T("tarea") : T("tareas"));
    return grp(T("Contexto para programar"), h("div.cfg-pad",
      h("p.sy-row__s", T("Cuánta conversación aguanta un agente antes de resumirla. Más no siempre es mejor: los modelos locales se enredan en charlas largas.")),
      h("p.sy-row__t", T`Ahora: ${kib(now)}`),
      best && best.value !== now ? h("div.sy-ask", h("p", T`Con ${kib(best.value)} terminaron bien ${best.ok} de ${best.runs} tareas: es el que mejor anduvo.`),
        mine ? h("div.sy-acts", h("button.sys-btn.sys-btn--go", { type: "button", on: { click: () => set(best.value) } }, T`Usar el mejor: ${kib(best.value)}`)) : null)
        : best ? h("p", chip(T("Estás usando el que mejor anduvo"), "ok")) : null,
      left > 0 ? h("p.sy-row__s", T`Con el de ahora se ${cur?.runs === 1 ? T("hizo") : T("hicieron")} ${cur?.runs || 0} ${tasks(cur?.runs)}: faltan ${left} para poder compararlo.`) : null,
      tried.length ? h("div.cfg-bars", tried.map((t) => { const p = Math.round((t.ok / t.runs) * 100); return h(`div.tv-hbar${t.current ? ".is-now" : ""}`,
        h("span.tv-hbar__name", kib(t.value), t.current ? T(" · ahora") : ""), h("span.tv-hbar__track", h("i.is-ok", { style: `width:${Math.max(1.5, p)}%` })),
        h("span.tv-hbar__val", T`${p} % bien de ${t.runs} · ${n1(t.minutes)} min${t.loops ? T` · ${t.loops} en bucle` : ""}`)); })) : null,
      mine && a?.next && a.next !== now && left <= 0 ? h("div.sy-acts", h("button.sys-btn", { type: "button", on: { click: () => set(a.next) } }, T`Probar con ${kib(a.next)}`), h("span.sy-row__s", T("Las próximas tareas lo usan y acá se compara."))) : null,
      mine ? h("details.tv-more", h("summary", T("Elegir a mano")), h("input.tv-range", { type: "range", min: c.min, max: r.max, step: c.step, value: this.ctxDraft.get(id) ?? now, "aria-label": T("Contexto para programar"),
        on: { input: (e) => { this.ctxDraft.set(id, Number(e.target.value)); out.textContent = cap(Number(e.target.value)); }, change: (e) => { e.target.blur(); set(Number(e.target.value)); } } }), out,
      r.value ? h("div.sy-acts", h("button.sys-btn.sys-btn--ghost", { type: "button", on: { click: () => set(null) } }, T("Volver al del servidor"))) : null) : null));
  };

  /** Con qué valores trabaja Syndicoder con este modelo: los pone HMI según el contexto, y se pueden cambiar. */
  P._modelSyndicoder = function (n, m) {
    const id = this._ocId(n, m), t = this.ctx?.syndicoder?.[id];
    if (!t || !this.data?.coders?.some((c) => c.id === "syndicoder" && c.ok)) return null;
    const mine = can("syndicoder_set"), now = t.now, num = (v) => n1(v, 0), draft = (this.synDraft ??= new Map()).get(id) || t.chosen;
    const rows = [["read", T("Cuánto lee por vez"), T("letras de un archivo o de una respuesta"), num], ["remember", T("Cuánto recuerda"), T("tokens de la charla antes de olvidar lo más viejo"), num],
      ["steps", T("Hasta cuántos pasos"), T("cada archivo que lee o comando que corre es uno"), num],
      ["think", T("Piensa antes de actuar"), T("a los modelos grandes los ayuda a saber cuándo terminar; a los chicos puede trabarlos"), (v) => (v ? T("Sí") : T("No"))]];
    const send = (values) => { this.synDraft.delete(id); this.d.send({ type: "syndicoder_set", model: id, values }); };
    const set = (key, v) => this.synDraft.set(id, { ...(this.synDraft.get(id) || t.chosen), [key]: v });
    const edit = ([key, label, , show]) => h("label.cfg-pad", h("span.sy-row__t", label), key === "think"
      ? h("select.tv-input", { on: { change: (e) => { set(key, e.target.value === "" ? null : e.target.value === "1"); e.target.blur(); } } },
        [["", T`Automático (${show(t.auto[key])})`], ["1", T("Sí")], ["0", T("No")]].map(([v, text]) => h("option", { value: v, selected: v === (draft[key] == null ? "" : draft[key] ? "1" : "0") }, text)))
      : h("input.tv-input", { "data-keep": `syn:${key}:${id}`, type: "number", inputMode: "numeric", min: t.limits[key][0], max: t.limits[key][1], value: draft[key] ?? "", placeholder: T`Automático (${show(t.auto[key])})`,
        on: { input: (e) => set(key, e.target.value === "" ? null : Number(e.target.value)) } }));
    return grp(T("Syndicoder con este modelo"),
      h("div.cfg-pad", h("p.sy-row__s", T`HMI los calcula según el contexto del modelo (${kib(t.context)}). Valen para los agentes que programan con Syndicoder y para su chat.`)),
      rows.map(([key, label, what, show]) => line("gear", label, what, [h("b", show(now[key])), " ", key in t.chosen ? chip(T("Elegido"), "ok") : chip(T("Automático"))])),
      mine ? h("div.cfg-pad", h("details.tv-more", { open: !!this.synOpen, on: { toggle: (e) => { this.synOpen = e.target.open; } } }, h("summary", T("Elegir a mano")),
        rows.map(edit), h("p.sy-row__s", T("Lo que dejes vacío queda automático.")),
        h("div.sy-acts", h("button.sys-btn.sys-btn--go", { type: "button", on: { click: () => send(this.synDraft.get(id) || t.chosen) } }, T("Guardar")),
          Object.keys(t.chosen).length ? h("button.sys-btn.sys-btn--ghost", { type: "button", on: { click: () => send(null) } }, T("Volver a automático")) : null))) : null);
  };

  // ============================================================ con qué mira las fotos (eyes.py)
  P.visionDone = function (m) {
    const st = this.eyesSt || {};
    this.eyesSt = m.ok && m.saved ? null : { ...st, busy: "", error: m.ok ? "" : m.message, result: m.ok ? m : null };
    if (m.vision) this.vision = m.vision;
    if (m.ok && m.saved) this.d.toast(m.seen ? T("Listo: desde ahora mira las fotos con ese modelo.") : T("Listo: desde ahora elige sola con qué mirar."), 5000);
    if (["settings", "model"].includes(this.screen.kind)) this._soft();
  };

  P.visionSection = function () {
    const v = this.vision;
    if (!v || !this.nodes) return null;
    const st = this.eyesSt ??= {}, busy = !!st.busy, id = (x) => (x ? `${x.url}|${base(x.model)}` : "");
    const opts = [...this.nodes, ...(this.online || [])].filter((n) => n.ok).flatMap((n) => (n.vision || []).map((m) => ({ v: `${n.url}|${base(m)}`, url: n.url, m, label: `${short(m)} · ${n.name}` })));
    const now = id(v.chosen), chosen = st.value ? `${st.value.split("|")[0]}|${base(st.value.slice(st.value.indexOf("|") + 1))}` : st.value ?? now;
    if (now && !opts.some((o) => o.v === now)) opts.push({ v: now, url: v.chosen.url, m: v.chosen.model, label: `${short(v.chosen.model)} · ${T("no responde")}` });
    const o = opts.find((x) => x.v === chosen);
    const go = (type) => { Object.assign(st, { busy: type, error: "", result: null }); this.d.send({ type, url: o?.url || "", model: o?.m || "" }); this.render(); };
    if (!v.auto && !opts.length) return grp(T("Con qué ve las fotos"), line("eye", T("Ninguno de tus modelos ve imágenes"), T("En llama.cpp se agrega con --mmproj; después volvé a consultar los servidores.")));
    return grp(T("Con qué ve las fotos"), h("div.cfg-pad",
      h("p.sy-row__s", T`Lo usa ${mainName()} con la cámara y las fotos que le mandás, y los agentes que no tienen uno propio.`),
      v.down ? bad(v.now ? T`El que elegiste no responde: mientras tanto mira ${short(v.now.model)}.` : T("El que elegiste no responde.")) : null,
      h("select.tv-input", { "aria-label": T("Con qué ve las fotos"), disabled: busy || !can("vision_save"), on: { change: (e) => { this.eyesSt = { value: e.target.value }; e.target.blur(); this.render(); } } },
        [{ v: "", label: v.auto ? T`Automático (${short(v.auto.model)})` : T("Automático") }, ...opts].map((x) => h("option", { value: x.v, selected: x.v === chosen }, x.label))),
      h("div.sy-acts",
        chosen !== now && can("vision_save") ? h("button.sys-btn.sys-btn--go", { type: "button", disabled: busy, on: { click: () => go("vision_save") } }, st.busy === "vision_save" ? T("Probando…") : T("Usar este")) : null,
        can("vision_test") ? h("button.sys-btn", { type: "button", disabled: busy, on: { click: () => go("vision_test") } }, st.busy === "vision_test" ? T("Probando…") : T("Probar")) : null),
      bad(st.error && T`No se pudo: ${st.error}.`),
      st.result?.seen ? h("p.sy-row__s", { role: "status" }, T`Ve, y tardó ${n1(st.result.seconds)} s. Le mostré un círculo rojo y un cuadrado azul. Dijo: «${st.result.seen}»`) : null));
  };

  // ============================================================ avisos
  P.vNotify = function () {
    const mode = this.data?.notify || "principal", ps = this.d.push || {};
    const opts = [["principal", T`${mainName()} me lo cuenta`, T("En el chat, con voz si la tenés activada. Si está ocupada, espera.")],
      ["toast", T("Solo un aviso"), T`Un cartelito arriba; ${mainName()} se entera en tu próximo mensaje.`],
      ["off", T("Nada"), T("Sin avisos. Lo ves en el Equipo cuando entres.")]];
    return { title: T("Avisos"), body: [
      this.section(T("Cuando una tarea termina o se traba"), h("div.tv-pick.tv-pick--col", opts.map(([id, label, desc]) => h("button.tv-option", { type: "button", "aria-pressed": String(mode === id),
        on: { click: () => { if (this.data) this.data.notify = id; this.d.send({ type: "team_notify", mode: id }); this.render(); } } }, h("b", label), h("small", desc))))),
      grp(T("En este dispositivo"), line("sound", T("Avisos con la app cerrada"), ps.supported ? T("Tareas que terminan o se traban, reuniones listas para escuchar.")
        : T("Este navegador no recibe avisos. En iPhone o iPad, instalá la app en la pantalla de inicio (Safari → Compartir → Agregar a inicio) y abrila desde ahí."),
      ps.supported ? h("button.cfg-switch", { type: "button", role: "switch", "aria-checked": String(!!ps.on), "aria-label": T("Avisos con la app cerrada"), on: { click: () => this.d.pushToggle() } }) : null)),
    ] };
  };
}
