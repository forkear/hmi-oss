/* ============================================================
   LA PRIMERA VEZ: el idioma, tu nombre y tu contraseña, qué te gustaría hacer, el modelo de IA, y listo. A pantalla completa y por fuera del resto de la app.
   Aparece sola mientras la cuenta tenga la contraseña del instalador; el paso del modelo vuelve si se quiere hablar sin tener uno.
   ============================================================ */

import { T, LANG, LANGS, LOCALE } from "./i18n.js";
import { roleIcon } from "./roles.js";

const GB = (n) => (n / 1e9).toLocaleString(LOCALE, { maximumFractionDigits: n < 1e10 ? 1 : 0 });
const STEPS = ["lang", "you", "like", "model", "ready"];
// Lo que se puede elegir y quién lo hace. Los mismos ids que INTERESTS del servidor (interests.py).
const LIKES = [["apps", "dev", T("Aplicaciones y páginas web")], ["games", "dev", T("Juegos")], ["tools", "dev", T("Programas y herramientas")],
  ["houses", "architect", T("Planos de casas")], ["pieces", "designer", T("Diseños y piezas 3D")], ["research", "research", T("Investigar temas")],
  ["writing", "writer", T("Escribir textos")], ["security", "security", T("Seguridad informática")]];
const DOES = { dev: T("Programa"), architect: T("Dibuja planos"), designer: T("Diseña en 3D"), research: T("Investiga"), writer: T("Escribe"), security: T("Revisa la seguridad") };
const chosenLang = { get: () => { try { return sessionStorage.getItem("hmi-lang-ok"); } catch { return "1"; } }, set: () => { try { sessionStorage.setItem("hmi-lang-ok", "1"); } catch { /* sin memoria: no se vuelve a preguntar */ } } };
const GOING = ["preparando", "bajando", "comprobando", "esperando", "cargando"];
function h(tag, attrs, ...kids) {
  const [name, ...cls] = tag.split("."), e = document.createElement(name);
  if (cls.length) e.className = cls.join(" ");
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...kids.flat(5).filter((x) => x != null && x !== false));
  return e;
}

export class Welcome {
  constructor(box, d) {
    this.box = box; this.d = d;
    this.step = ""; this.setup = {}; this.local = null;
    this.first = false;                      // está recorriendo todos los pasos (y no solo el del modelo)
    this.f = { name: "", pw: "", url: "", key: "", netKey: "" };
    this.where = ""; this.net = { pid: "", model: "", step: "" };      // otra máquina o un servicio de internet, y qué se eligió ahí
    this.likes = new Set(); this.names = {}; this.team = [];
    this.busy = false; this.error = "";
  }

  open(step) { this.step = step; this.error = ""; this.busy = false; this.render(); }

  close() { this.step = ""; this.first = false; this.box.hidden = true; this.box.replaceChildren(); document.documentElement.removeAttribute("data-welcome"); }

  onSetup(m) {
    const before = this.setup;
    this.setup = m;
    if (m.temporary && !this.step) { this.first = true; this.open(chosenLang.get() ? "you" : "lang"); return; }
    if (this.step !== "model") return;
    if (!m.missing) { this.net.step = ""; this.open("ready"); return; }
    const l = m.local || {}, was = before.local || {};
    if (this.busy && m.why && m.why !== before.why) { this.busy = false; this.error = T`Lo que encontré no alcanza: ${m.why}.`; }
    if (l.status !== was.status || m.why !== before.why) this.render();
    else if (GOING.includes(l.status)) this.progress(l);
  }

  onStarted(m) {
    this.busy = false;
    if (m.error) { this.error = m.error; this.render(); return; }
    this.d.onMe(m.user);
    this.f.pw = "";
    this.open(this.setup.crew ? "like" : this.afterTeam());
  }

  afterTeam() { return this.setup.missing && this.d.can("node_add") ? "model" : "ready"; }

  onTeam(m) {
    this.busy = false;
    if (m.error) { this.error = m.error; this.render(); return; }
    this.team = m.agents || [];
    if (this.step === "like") this.open(this.first ? this.afterTeam() : "ready");
  }

  onLocal(m) { this.local = m; if (this.step === "model") { if (m.error) this.error = m.error; this.render(); } }

  /** Llegaron los servicios de internet o sus modelos. */
  onNet() { if (this.step === "model" && this.where === "net") { if (this.net.step === "key" && this.netNode()) { this.busy = false; this.net.step = ""; } this.render(); } }
  /** La clave se probó: si no sirve, se dice acá mismo. */
  onDone(m) {
    if (this.step !== "model" || m.action !== "opencode_account_add") return false;
    if (m.ok) this.f.netKey = "";
    else { this.busy = false; this.net.step = ""; this.error = T`No se pudo: ${m.message}.`; this.render(); }
    return true;
  }
  onMain(m) {
    if (this.step !== "model" || this.net.step !== "try" || m.ok) return false;      // si anda, avisa setup
    this.busy = false; this.net.step = ""; this.error = T`No se pudo: ${m.message}.`; this.render();
    return true;
  }
  netNode() { return (this.d.net().online || []).find((n) => n.account === this.net.pid && n.ok && n.models.length); }

  vNet() {
    const { oc, online } = this.d.net(), list = (oc?.catalog || []).filter((c) => c.id !== "opencode"), back = this.other(T("Está en otra computadora"), () => { this.where = ""; this.error = ""; this.render(); });
    if (!oc || !online) return h("p.welcome__text", { role: "status" }, T("Un momento…"));
    if (!list.some((c) => c.id === this.net.pid)) this.net.pid = list.find((c) => (oc.accounts || []).some((a) => a.id === c.id))?.id || list[0]?.id;
    const c = list.find((x) => x.id === this.net.pid), n = this.netNode(), short = c.name.replace(/ \(.*/, "");
    const who = this.field(T("¿De quién?"), h("select", { id: "wNet", disabled: this.busy, on: { change: (e) => { this.net = { pid: e.target.value, model: "", step: "" }; this.f.netKey = this.error = ""; this.render(); } } },
      list.map((x) => h("option", { value: x.id, selected: x.id === c.id }, x.name))));
    if (!n) return this.form(() => {
      const key = this.f.netKey.trim();
      if (key.length < 8) { this.error = T("Pegá la clave completa."); this.render(); return; }
      this.error = ""; this.busy = true; this.net.step = "key";
      this.d.send({ type: "opencode_account_add", provider: c.id, key });
      this.render();
    }, who, this.field(T("Clave (API key)"), this.input("wNetKey", "netKey", { type: "password", autocomplete: "off", maxlength: 400, placeholder: T("Pegala entera") })),
    h("p.welcome__text", null, T`La clave se crea en la página de ${short}. `, h("a", { href: this.d.guide(c.id), target: "_blank", rel: "noopener noreferrer" }, T("Cómo conseguirla, paso a paso"))),
    h("p.welcome__text", null, T`Lo que hablemos sale de tu casa hacia ${short}, y se paga por lo que se use.`),
    this.err(), this.main(this.busy ? T("Probando la clave…") : T("Conectar"), { disabled: this.busy }), back);
    const fit = n.models.filter((m) => !n.unfit?.[m]?.main);
    if (!fit.includes(this.net.model)) this.net.model = fit[0] || "";
    return this.form(() => {
      if (!this.net.model) return;
      this.error = ""; this.busy = true; this.net.step = "try";
      this.d.send({ type: "main_model", url: n.url, model: this.net.model });
      this.render();
    }, who, this.field(T("Modelo"), h("select", { id: "wNetModel", disabled: this.busy, on: { change: (e) => { this.net.model = e.target.value; } } },
      fit.map((m) => h("option", { value: m, selected: m === this.net.model }, n.info?.[m]?.label || m))), T("Arriba, los más nuevos. Se puede cambiar cuando quieras.")),
    this.err(), this.busy ? h("p.welcome__text", { role: "status" }, T("Pruebo el modelo: puede tardar un minuto…")) : null,
    this.main(this.busy ? T("Probando…") : T("Usar este"), { disabled: this.busy }), back);
  }

  onNodes(m) {
    if (this.step !== "model" || !this.busy || this.where === "net") return;
    if (m.error) { this.busy = false; this.error = m.error; this.render(); }
    else if (m.message) { this.found = m.message; this.render(); }              // el servidor contesta: ahora HMI prueba el modelo y avisa (setup)
  }

  render() {
    const body = { lang: () => this.vLang(), like: () => this.vLike(), you: () => this.vYou(), model: () => this.vModel(), ready: () => this.vReady() }[this.step]?.();
    if (!body) return;
    const at = STEPS.indexOf(this.step), focus = document.activeElement?.id;
    this.box.replaceChildren(h("div.welcome__card", null,
      this.first ? h("div.welcome__dots", { "aria-label": T`Paso ${at + 1} de ${STEPS.length}` }, STEPS.map((_, i) => h(i <= at ? "i.is-on" : "i"))) : null, body));
    this.box.hidden = false;
    document.documentElement.setAttribute("data-welcome", "");
    if (focus) document.getElementById(focus)?.focus();
  }

  head(title, text) { return [h("h1.welcome__title", { id: "welcomeTitle" }, title), text ? h("p.welcome__text", null, text) : null]; }
  err() { return h("p.welcome__error", { role: "alert" }, this.error); }
  input(id, key, attrs) { return h("input", { id, value: this.f[key], autocapitalize: "none", spellcheck: "false", ...attrs, on: { input: (e) => { this.f[key] = e.target.value; } } }); }
  field(label, control, hint) { return h("label.welcome__field", null, h("span", null, label), control, hint ? h("small", null, hint) : null); }
  icon(role) { const i = h("i", { "aria-hidden": "true" }); i.innerHTML = roleIcon(role); return i; }
  main(label, attrs = {}) { return h("button.login__btn", { type: "submit", ...attrs }, label); }
  other(label, run) { return h("button.welcome__other", { type: "button", on: { click: run } }, label); }
  form(run, ...kids) { return h("form", { autocomplete: "on", on: { submit: (e) => { e.preventDefault(); if (!this.busy) run(); } } }, kids); }

  vLang() {                                  // todavía no se sabe cuál habla: va en los dos
    return h("div", null, h("h1.welcome__title", { id: "welcomeTitle" }, "¿En qué idioma hablamos?", h("small", { lang: "en" }, "What language shall we speak?")),
      h("div.welcome__langs", null, Object.entries(LANGS).map(([id, name]) => h(id === LANG ? "button.is-on" : "button", { type: "button", lang: id, disabled: this.busy,
        on: { click: () => { this.busy = true; chosenLang.set(); this.d.send({ type: "ui_lang", lang: id }); this.render(); } } }, name))),
      h("p.welcome__text", null, "Es para la pantalla, la voz y las respuestas. El teclado y el sistema de la máquina quedan como están."),
      h("p.welcome__text", { lang: "en" }, "It's for the screen, the voice and the answers. The machine's keyboard and system stay as they are."));
  }

  vLike() {
    const roles = [...new Set(["dev", ...LIKES.filter(([id]) => this.likes.has(id)).map(([, role]) => role)])], lead = this.d.name();
    const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
    for (const r of roles) this.names[r] ??= cap(this.setup.crew?.[r] || r);
    return this.form(() => {
      this.error = ""; this.busy = true;
      this.d.send({ type: "team_start", interests: [...this.likes], names: Object.fromEntries(roles.map((r) => [r, this.names[r]])) });
      this.render();
    }, this.head(T("¿Qué te gustaría hacer?"), T("Elegí todo lo que te interese. Con eso armo tu equipo; después podés sumar o sacar a quien quieras.")),
    h("div.welcome__likes", { role: "group", "aria-labelledby": "welcomeTitle" }, LIKES.map(([id, , label]) => h("button", { id: `like-${id}`, type: "button", "aria-pressed": String(this.likes.has(id)),
      on: { click: () => { this.likes.has(id) ? this.likes.delete(id) : this.likes.add(id); this.error = ""; this.render(); } } }, label))),
    h("section.welcome__box", null, h("h2", null, T("Tu equipo")), h("p", null, T`${lead} te escucha y reparte el trabajo. Si querés, cambiales el nombre.`),
      roles.map((r) => h("label.welcome__mate", null, this.icon(r), h("span", null, DOES[r]),
        h("input", { id: `mate-${r}`, value: this.names[r], maxlength: 24, autocomplete: "off", spellcheck: "false", "aria-label": T`Nombre de quien hace esto: ${DOES[r]}`, on: { input: (e) => { this.names[r] = e.target.value; } } })))),
    this.err(), this.main(this.busy ? T("Armando el equipo…") : T("Seguir"), { disabled: this.busy }),
    this.first ? null : this.other(T("Cerrar"), () => this.close()));
  }

  vYou() {
    const user = this.d.me()?.username || "";
    return this.form(() => {
      if (this.f.pw.length < 8) { this.error = T("La contraseña tiene que tener al menos 8 caracteres."); this.render(); return; }
      this.error = ""; this.busy = true;
      this.d.send({ type: "me_start", name: this.f.name, password: this.f.pw });
      this.render();
    }, this.head(T("Te doy la bienvenida"), T("HMI ya está instalada. Unas preguntas y empezamos.")),
    this.field(T("¿Cómo te llamás?"), this.input("wName", "name", { autocomplete: "name", autocapitalize: "words", maxlength: 40 })),
    h("input", { type: "text", name: "username", autocomplete: "username", value: user, hidden: true }),
    this.field(T("Elegí tu contraseña"), this.input("wPass", "pw", { type: "text", autocomplete: "new-password", maxlength: 200, placeholder: T("mínimo 8 caracteres") }),
      T`Para entrar desde otro aparato: usuario «${user}» y esta contraseña.`),
    this.err(), this.main(this.busy ? T("Guardando…") : T("Seguir"), { disabled: this.busy }));
  }

  progress(l) {
    const bar = this.box.querySelector("progress"), text = this.box.querySelector(".welcome__going");
    if (!bar || !text) return;
    bar.max = l.total || 1;
    if (l.status === "bajando" || l.status === "esperando") bar.value = l.done;
    text.textContent = this.going(l);
  }

  going(l) {
    return { preparando: T("Preparo lo que hace falta para usar la placa de video."), bajando: T`Bajando ${l.model}: ${GB(l.done)} de ${GB(l.total)} GB. Podés cerrar la app: sigue solo.`,
      comprobando: T("Compruebo que haya llegado bien."), esperando: l.message || "", cargando: T("Ya está en el disco. Lo cargo en la placa de video.") }[l.status] || "";
  }

  vModel() {
    const l = this.setup.local || {}, title = T("El modelo de IA"), later = this.other(this.first ? T("Más tarde") : T("Cerrar"), () => (this.first ? this.open("ready") : this.close()));
    if (GOING.includes(l.status)) {
      setTimeout(() => this.progress(l));
      return h("div", null, this.head(title, T("Es lo que piensa y contesta.")), h("p.welcome__text.welcome__going", null, this.going(l)), h("progress.setup-bar", { max: 1 }), later);
    }
    let mine = null;
    if (l.status === "disponible" || l.status === "fallo") {
      if (!this.asked) { this.asked = true; this.d.send({ type: "local_model" }); }
      const p = this.local?.pick, info = p && this.local.items.find((i) => i.repo === p.repo), v = info?.variants.find((x) => x.version === p.version);
      mine = h("section.welcome__box", null, h("h2", null, T("En esta máquina")),
        l.status === "fallo" ? h("p.welcome__error", null, l.message || "") : null,
        v ? [h("p", null, T`Tu placa de video alcanza para ${info.name}. Son ${GB(v.size)} GB de descarga.`),
          h("button.login__btn", { type: "button", disabled: this.busy, on: { click: () => { this.error = ""; this.d.send({ type: "local_set", repo: p.repo, version: p.version }); } } }, T("Usar el recomendado")),
          this.other(T("Ver otros"), () => { this.close(); this.d.more(); })]
          : h("p", null, this.local ? T("Hay una placa de video, pero ningún modelo de la lista le entra bien.") : T("Miro cuál le va mejor a tu placa de video…")));
    }
    const connect = this.form(() => {
      if (!this.f.url.trim()) { this.error = T("Escribí la dirección del servidor."); this.render(); return; }
      this.error = this.found = ""; this.busy = true;
      this.d.send({ type: "node_add", url: /^https?:\/\//i.test(this.f.url.trim()) ? this.f.url.trim() : `http://${this.f.url.trim()}`, name: "", key: this.f.key.trim() });
      this.render();
    }, this.field(T("Dirección"), this.input("wUrl", "url", { type: "text", inputmode: "url", autocomplete: "off", placeholder: "http://192.168.1.30:8080" })),
    this.field(T("Clave (solo si la pide)"), this.input("wKey", "key", { type: "password", autocomplete: "off", maxlength: 300 })),
    this.err(), this.busy ? h("p.welcome__text", { role: "status" }, this.found ? T("El servidor contesta. Pruebo el modelo: puede tardar un minuto…") : T("Lo busco…")) : null,
    this.main(this.busy ? T("Probando…") : T("Conectar"), { disabled: this.busy }));
    return h("div", null, this.head(title, T("Es lo que piensa y contesta. Sin uno, no puedo hablar con vos.")), mine,
      h("section.welcome__box", null, h("h2", null, this.where === "net" ? T("En internet") : mine ? T("O en otro lado") : T("¿Dónde está?")),
        this.where === "net" ? this.vNet() : [h("p", null, T("En otra computadora con llama.cpp, Ollama o LM Studio. Pruebo que conteste antes de usarlo.")), connect,
          this.d.can("opencode_account_add") ? this.other(T("Usar uno de internet: Claude, GPT, Gemini…"), () => { this.where = "net"; this.error = ""; this.d.send({ type: "opencode" }); this.d.send({ type: "nodes" }); this.render(); }) : null]), later);
  }

  vReady() {
    const miss = this.setup.missing, user = this.d.me()?.username || "";
    const row = (good, title, text) => h(good ? "li.is-ok" : "li", null, h("b", null, title), h("span", null, text));
    return h("div", null, this.head(miss ? T("Casi listo") : T("Todo listo")),
      h("ul.welcome__list", null,
        this.first ? row(true, T("Tu cuenta"), T`Usuario «${user}», con tu contraseña nueva.`) : null,
        this.team.length ? row(true, T("Tu equipo"), this.team.map((a) => `${a.name.charAt(0).toUpperCase() + a.name.slice(1)} ${(DOES[a.role] || a.role).replace(/^./, (c) => c.toLowerCase())}`).join(" · ")) : null,
        miss ? row(false, T("El modelo de IA"), T("Falta. Mientras tanto podés recorrer la app, pero no puedo contestar.")) : row(true, T("El modelo de IA"), T("Lo probé y contesta."))),
      h("button.login__btn", { type: "button", on: { click: () => this.close() } }, miss ? T("Entrar") : T`Hablar con ${this.d.name()}`),
      miss ? this.other(T("Volver al modelo"), () => this.open("model")) : null);
  }
}
