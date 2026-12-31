/* ============================================================
   EL MODELO DE ESTA MÁQUINA (hmi/local_model.py): cuál usar, si entra en la placa y con qué opciones.
   Tres pantallas: la del modelo (cómo va, la lista, un enlace de Hugging Face, los bajados), la de uno (sus versiones) y los ajustes.
   ============================================================ */

import { T, LANG, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const WORK = 0.9e9, KV = { f16: 1, q8_0: 0.53, q4_0: 0.28 };                  // los de hmi/model_shop.py
const RAM_KEEP = 9e9;
const gb = (n) => (n / 1e9).toLocaleString(LOCALE, { maximumFractionDigits: n < 1e10 ? 1 : 0 });
const gib = (n) => (n / 2 ** 30).toLocaleString(LOCALE, { maximumFractionDigits: n < 1e10 ? 1 : 0 });          // la memoria: como la cuenta el fabricante
const card = (n) => Math.round(n / 2 ** 30);                                   // la de una placa se dice en GB «de fábrica»
const kilo = (n) => (n >= 1048576 ? `${Math.round(n / 1048576)}M` : `${Math.round(n / 1024)}K`);
export const LOCAL_BUSY = ["preparando", "bajando", "comprobando", "esperando", "cargando"];

export function installLocalModel(TeamView, { h }) {
  const P = TeamView.prototype;
  const chip = (text, kind = "") => h(`span.sy-chip${kind ? `.is-${kind}` : ""}`, text);
  const grp = (title, ...rows) => h("section.cfg-grp", title ? h("h3.more__label", title) : null, h("div.more__group", rows));
  const FITS = { bien: () => chip(T("Entra bien"), "ok"), mezcla: () => chip(T("Entra, más lento"), "new"), lento: () => chip(T("Muy lento"), "bad"), no: () => chip(T("No entra"), "bad") };
  const go = (label, on, extra = {}) => h("button.sys-btn.sys-btn--go.cfg-wide", { type: "button", ...extra, on: { click: on } }, label);
  const plain = (label, on, extra = {}) => h("button.sys-btn.cfg-wide", { type: "button", ...extra, on: { click: on } }, label);

  /** Cuánto ocupa con esas opciones, y si entra. */
  const weigh = (info, v, o, m) => {
    const model = v.load + (o.photos ? info.eyes : 0), chat = info.kv * (+o.context || 0) * (+o.sessions || 1) * (KV[o.kv] || 1), total = model + chat + WORK;
    const fits = total <= m.memory ? "bien" : total <= m.memory + Math.max(0, m.ram - RAM_KEEP) ? (info.moe ? "mezcla" : "lento") : "no";
    return { model, chat, total, fits };
  };
  const bar = (info, v, o, m) => {
    const w = weigh(info, v, o, m), full = Math.max(w.total, m.memory), pct = (n) => `width:${(n / full) * 100}%`;
    return h("div.lm-mem", h("div.lm-mem__top", h("span", T`Ocupa ${gib(w.total)} de ${gib(m.memory)} GB de la placa`), FITS[w.fits]()),
      h("div.lm-bar", { role: "img", "aria-label": T`Modelo ${gib(w.model)} GB, charla ${gib(w.chat)} GB` }, h("i.is-model", { style: pct(w.model) }), h("i.is-chat", { style: pct(w.chat) }), h("i.is-work", { style: pct(WORK) })),
      h("p.lm-key", h("span.is-model", T`Modelo ${gib(w.model)}`), h("span.is-chat", T`Charla ${gib(w.chat)}`), h("span.is-work", T`Trabajo ${gib(WORK)}`)),
      w.fits === "bien" ? null : h("p.tv-hint", w.fits === "mezcla" ? T("Lo que no entra en la placa usa la memoria de la computadora: anda, más despacio.")
        : w.fits === "lento" ? T("No entra entero en la placa, y este tipo de modelo lo sufre mucho. Elegí una versión más chica o charlas más cortas.") : T("No alcanza la memoria. Elegí una versión más chica o charlas más cortas.")));
  };

  P.lmAsk = function () { this.d.send({ type: "local_model" }); };
  P.onLocalModel = function (m) {
    if (m.type === "local_found") {
      this._lmBusy = false; this._lmError = m.error || "";
      if (m.info) { this.push({ kind: "localone", info: m.info }); return; }
    } else {
      this._lm = m;
      if (m.error) this.d.toast(m.error, 8000);
      const s = this.screen;
      if (m.ordered && (s.kind === "localone" || s.kind === "localset")) { this.stack.pop(); }
    }
    if (this.isOpen && /^(local|settings$)/.test(this.screen.kind)) this.render();
  };
  /** Llegó otro estado (setup): si se está mirando, se pide de nuevo. */
  P.lmTouch = function (l) {
    if (!this._lm) return;
    const was = this._lm.state?.status;
    if (l) this._lm.state = l;
    if (this.isOpen && this.screen.kind === "localmodel") { if (l && l.status !== was) this.lmAsk(); this._soft(); }
  };

  const doing = (l) => ({ preparando: T("Preparo lo que hace falta para usar la placa de video."), bajando: T`Bajando ${l.model}: ${gb(l.done)} de ${gb(l.total)} GB. Podés cerrar la app: sigue solo.`,
    comprobando: T("Compruebo que haya llegado bien."), esperando: l.message, cargando: T("Ya está en el disco. Lo cargo en la placa de video.") }[l.status] || "");
  P.lmProgress = function (l) {
    const b = h("progress.setup-bar", { max: l.total || 1 });
    if (l.status === "bajando" || l.status === "esperando") b.value = l.done;
    return h("div.tv-card", h("b", T("Preparando el modelo de IA de esta máquina")), h("p.tv-hint", doing(l)), b, l.active && l.active !== l.model ? h("p.tv-hint", T`Mientras tanto sigue contestando ${l.active}.`) : null);
  };

  const row = (i, m, on, star) => {
    const v = i.variants.find((x) => x.version === (star?.version || i.best)) || i.variants[0];
    return h(`button.tv-card.lm-one${star ? ".is-star" : ""}`, { type: "button", on: { click: on } },
      star ? h("span.lm-star", T("Recomendado para tu placa")) : null,
      h("span.lm-one__top", h("b", i.name), FITS[v.fits]()), i.about ? h("span.lm-one__d", i.about[LANG.startsWith("en") ? "en" : "es"]) : null,
      h("span.lm-tags", h("small", T`${gb(v.size)} GB de descarga`), i.vision ? h("small", T("Ve fotos")) : null, h("small", T`Charlas de hasta ${kilo(i.context)}`)));
  };

  P.vLocalModel = function (s) {
    const title = T("Modelo de esta máquina");
    if (!s.asked) { s.asked = true; this.lmAsk(); }
    const d = this._lm;
    if (!d) return { title, body: skeleton("cards", 3) };
    const l = d.state, m = d.machine, may = can("local_set"), cur = d.current;
    if (!l.status) return { title, body: this.empty(T("Esta máquina no tiene una placa de video que alcance para un modelo. HMI puede usar el de otra: Más → Servidores → Agregar un servidor.")) };
    const sub = [m.gpu, m.memory ? `${card(m.memory)} GB` : ""].filter(Boolean).join(" · ");
    if (!m.memory || l.status === "falta") return { title, sub, body: h("div.tv-card.iu-fail", h("p", l.message || T("Todavía no se puede usar la placa de video."))) };
    const busy = LOCAL_BUSY.includes(l.status), using = cur && cur.info.repo, pick = d.pick && d.items.find((i) => i.repo === d.pick.repo);
    const open = (i, version) => this.push({ kind: "localone", info: i, version });
    const others = d.items.filter((i) => i !== pick || using === i.repo).filter((i) => i.repo !== using);
    return { title, sub, body: [
      l.notice ? h("div.tv-card.iu-fail", h("p", l.notice)) : null,
      l.status === "fallo" ? h("div.tv-card.iu-fail", h("b", T("No se pudo poner el modelo")), h("p", l.message)) : null,
      busy ? this.lmProgress(l) : null,
      cur ? h("div.tv-card.lm-now", h("div.lm-one__top", h("b", cur.info.name), l.status === "listo" ? chip(T("Funciona"), "ok") : null), h("small.tv-hint", T`Versión ${cur.version}`),
        bar(cur.info, cur.info.variants[0], cur.options, m), may ? plain(T("Ajustes"), () => this.push({ kind: "localset" }), { disabled: busy }) : null) : null,
      pick && pick.repo !== using ? row(pick, m, () => open(pick, d.pick.version), d.pick) : null,
      others.length ? h("section.cfg-grp", h("h3.more__label", cur || pick ? T("Otros") : T("Para elegir")), h("div.lm-list", others.map((i) => row(i, m, () => open(i))))) : null,
      may ? h("section.cfg-grp", h("h3.more__label", T("Uno de Hugging Face")), h("div.tv-card", h("p.tv-hint", T("Pegá la dirección de un modelo GGUF y te digo si anda en esta máquina, sin bajarlo.")),
        h("form.lm-find", { on: { submit: (e) => { e.preventDefault(); const text = e.target.elements.u.value.trim(); if (!text || this._lmBusy) return;
          this._lmText = text; this._lmBusy = true; this._lmError = ""; this.d.send({ type: "local_find", text }); this.render(); } } },
          h("input.tv-input", { name: "u", value: this._lmText || "", placeholder: "huggingface.co/autor/modelo-GGUF", "aria-label": T("Dirección del modelo"), autocapitalize: "off", autocomplete: "off", spellcheck: "false" }),
          h("button.sys-btn.sys-btn--go", { type: "submit", disabled: !!this._lmBusy }, this._lmBusy ? T("Mirando…") : T("Mirar"))), this._lmError ? h("p.iu-warn", { role: "alert" }, this._lmError) : null)) : null,
      d.saved.length ? grp(T`Bajados · ${gb(m.disk)} GB libres en el disco`, d.saved.map((x) => h("div.sy-row", h("div.sy-row__top", h("span.sy-row__main", h("span.sy-row__t", x.name), h("span.sy-row__s", `${gb(x.size)} GB`)),
        h("span.sy-row__r", x.using ? chip(T("En uso"), "ok") : may ? h("button.sys-btn", { type: "button", on: { click: () => { if (confirm(T`¿Borro ${x.name}? Para volver a usarlo habría que bajarlo de nuevo.`)) this.d.send({ type: "local_remove", id: x.id }); } } }, T("Borrar")) : null))))) : null,
    ] };
  };

  P.vLocalOne = function (s) {
    const i = s.info, d = this._lm;
    if (!d) { this.lmAsk(); return { title: i.name, body: skeleton("cards", 2) }; }
    const m = d.machine; s.version ??= i.want || i.best;
    const v = i.variants.find((x) => x.version === s.version) || i.variants[0], w = weigh(i, v, v.options, m), have = d.current;
    const same = have && have.info.repo === i.repo && have.version === v.version, shown = s.all || i.variants.length <= 6 ? i.variants : i.variants.filter((x) => x === v || x.version === i.best || /Q4_K_M|Q4_K_XL|Q5_K_M|Q6_K$|Q8_0/.test(x.version)).slice(0, 7);
    const warn = [!i.known && T("Esta versión de llama.cpp todavía no conoce ese modelo."), !i.tools && T("No sabe usar herramientas: los agentes no van a poder trabajar con él."),
      i.short && T`Sus charlas llegan a ${kilo(i.context)} y los agentes necesitan 64K: sirve para tus aplicaciones, no para el equipo.`].filter(Boolean);
    return { title: i.name, sub: i.repo.split("/")[0], body: [
      i.about ? h("p.tv-hint", i.about[LANG.startsWith("en") ? "en" : "es"]) : null, warn.length ? h("div.tv-card.iu-fail", warn.map((x) => h("p", x))) : null,
      h("div.tv-card", bar(i, v, v.options, m), h("p.tv-hint", T`Con charlas de ${kilo(v.options.context)}, ${v.options.sessions} a la vez. Después lo podés cambiar en Ajustes.`)),
      h("section.cfg-grp", h("h3.more__label", T("Versión")), h("p.tv-hint", T("Es el mismo modelo, más o menos comprimido: más grande contesta mejor y ocupa más.")),
        h("div.more__group", { role: "radiogroup", "aria-label": T("Versión") }, shown.map((x) => h("label.lm-ver", h("input", { type: "radio", name: "lmv", checked: x === v, on: { change: () => { s.version = x.version; this.render(); } } }),
          h("span.sy-row__main", h("b", x.version, x.version === i.best ? h("small", ` · ${T("la que conviene")}`) : null), h("small", T`${gb(x.size)} GB de descarga`)), FITS[x.fits]()))),
        shown.length < i.variants.length ? plain(T`Ver las ${i.variants.length} versiones`, () => { s.all = true; this.render(); }) : null),
      can("local_set") ? go(same ? T("Es el que estás usando") : T("Instalar"), () => {
        if (w.fits === "no" && !confirm(T("Lo más probable es que no arranque. ¿Lo instalo igual?"))) return;
        this.d.send({ type: "local_set", repo: i.repo, version: v.version });
      }, { disabled: same || !i.known }) : null,
      have && !same ? h("p.tv-hint", T`Mientras se baja, ${have.info.name} sigue contestando. Si el nuevo no arranca, vuelve solo.`) : null,
      i.license ? h("p.tv-hint", T`Licencia: ${i.license}`) : null] };
  };

  P.vLocalSet = function (s) {
    const title = T("Ajustes del modelo"), d = this._lm, cur = d?.current;
    if (!cur) { if (!d) this.lmAsk(); return { title, body: d ? this.empty(T("Todavía no hay un modelo en esta máquina.")) : skeleton("rows", 4) }; }
    const i = cur.info, v = i.variants[0], m = d.machine, o = (s.o ??= { ...cur.options }), max = i.context || 1048576;
    const seg = (key, name, hint, opts) => h("div.lm-set", h("b", name), h("small", hint), h("div.lm-seg", { role: "radiogroup", "aria-label": name }, opts.map(([val, label]) =>
      h(`button${o[key] === val ? ".is-on" : ""}`, { type: "button", role: "radio", "aria-checked": String(o[key] === val), on: { click: () => { o[key] = val; this.render(); } } }, label))));
    const sizes = [32768, 65536, 98304, 131072, 262144].filter((n) => n <= max);
    if (!sizes.includes(o.context)) sizes.push(+o.context), sizes.sort((a, b) => a - b);
    const num = (key, name, flag, hint) => h("label.lm-num", h("span", h("b", name), h("code", flag), hint ? h("small", hint) : null),
      h("input.tv-input.tv-input--sm", { inputmode: "decimal", value: o[key] ?? "", placeholder: T("solo"), "aria-label": name, on: { change: (e) => { const x = e.target.value.trim().replace(",", "."); o[key] = x === "" ? null : x; } } }));
    const changed = JSON.stringify(o) !== JSON.stringify(cur.options);
    return { title, sub: i.name, body: [
      h("div.tv-card", bar(i, v, o, m)),
      h("div.more__group", seg("context", T("Largo de cada charla"), T("Cuánto recuerda sin resumir. Los agentes necesitan 64K o más."), sizes.map((n) => [n, kilo(n)])),
        seg("sessions", T("Charlas a la vez"), T("Cuántos pueden usarlo al mismo tiempo. Cada una ocupa memoria."), [1, 2, 3, 4].map((n) => [n, String(n)])),
        i.vision ? seg("photos", T("Fotos"), T("Entender imágenes ocupa un poco más."), [[true, T("Sí")], [false, T("No")]]) : null),
      h("details.tv-more", { open: !!s.adv, on: { toggle: (e) => { s.adv = e.target.open; } } }, h("summary", T("Avanzado")),
        h("p.tv-hint", T("Son los parámetros de llama.cpp. Lo que dejes vacío lo decide solo, y suele acertar.")),
        h("div.more__group", seg("kv", T("Compresión de la charla"), T("Comprimida ocupa la mitad y pierde un poco de precisión."), [["f16", T("Sin comprimir")], ["q8_0", "Q8"], ["q4_0", "Q4"]]),
          num("temp", T("Temperatura"), "--temp", T("Más baja, más predecible")), num("top_p", "Top P", "--top-p"), num("top_k", "Top K", "--top-k"), num("min_p", "Min P", "--min-p"),
          num("gpu_layers", T("Capas en la placa"), "-ngl"), i.moe ? num("cpu_moe", T("Capas de expertos en la memoria"), "-ncmoe") : null,
          num("batch", T("Lote"), "-b"), num("ubatch", T("Lote físico"), "-ub"), num("threads", T("Hilos del procesador"), "-t")),
        h("label.lm-extra", h("b", T("Otros parámetros")), h("small", T("Como en la terminal. Si alguno está mal, vuelve solo a como estaba.")),
          h("textarea.tv-input", { rows: 4, spellcheck: "false", autocapitalize: "off", placeholder: "--flash-attn on --cache-reuse 256", on: { change: (e) => { o.extra = e.target.value; } } }, o.extra || "")),
        plain(T("Volver a lo recomendado"), () => { s.o = { ...v.options }; this.render(); })),
      go(T("Guardar"), () => this.d.send({ type: "local_set", repo: i.repo, version: cur.version, options: o })),
      h("p.tv-hint", changed ? T("Al guardar, el modelo se reinicia: tarda alrededor de un minuto y corta lo que esté contestando.") : T("Guardar reinicia el modelo.")),
      changed ? plain(T("Descartar cambios"), () => { s.o = null; this.render(); }) : null] };
  };
}
