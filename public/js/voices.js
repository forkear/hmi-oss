/* ============================================================
   VOZ — pantallas de Más → Voz (TeamView, kind "voice")
   En qué idioma habla cada persona, con qué la escucha la HMI (su Whisper o un servidor), qué voz usa cada agente, los servicios de voz (servidor propio, ElevenLabs)
   y las voces de Piper: instaladas y el catálogo en todos sus idiomas.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { unlockAudio } from "./audio.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const num = (n) => Number(n || 0).toLocaleString(LOCALE);
const fold = (t) => (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const SHOWN = 40;

/** Agrega las pantallas de voz a TeamView. `k`: piezas de team.js. */
export function installVoices(TeamView, k) {
  const { h, svg, display, mainName, field } = k;
  const P = TeamView.prototype;
  const here = (v) => (v.screen.kind === "settings" && ["voices", "main"].includes(v.page)) || v.screen.kind === "voice";

  P._askVoices = function () { if (!this.vox && !this._voxAsked) { this._voxAsked = true; this.d.send({ type: "voices" }); } };
  P.setVoices = function (m) {
    this.vox = m;
    this.voxPct ??= {};
    for (const x of Object.keys(this.voxPct)) if (!m.downloading.includes(x)) delete this.voxPct[x];
    for (const x of m.downloading) this.voxPct[x] ??= 0;
    if (here(this)) this._soft();
  };
  P.voiceProgress = function (m) {
    this.voxPct ??= {};
    if (m.pct == null) { delete this.voxPct[m.key]; if (here(this)) this._soft(); return; }
    this.voxPct[m.key] = m.pct;
    const el = this.body.querySelector(`[data-voice="${CSS.escape(m.key)}"] .tv-row__meta`);
    if (el) el.textContent = T`Descargando… ${m.pct} %`;
  };
  P.voiceDemoDone = function () { this.voxPlaying = ""; if (here(this)) this._soft(); };
  P.voiceServiceDone = function (m) {
    const st = this.voxSvc;
    if (st) st.busy = false;
    if (!m.ok && this.screen.kind === "voice" && st) { st.error = m.message; this.render(); this.body.scrollTop = 0; return; }
    this.d.toast(m.ok ? m.message : T`No se pudo: ${m.message}.`, 5000);
    if (m.ok && this.screen.kind === "voice" && st?.leave) { this.voxSvc = null; this.stack.pop(); }
    if (here(this)) this.render();
  };

  P.sttDone = function (m) {
    const st = this.voxStt, here_ = this.screen.kind === "voice" && this.screen.id === "stt";
    if (st) Object.assign(st, { busy: "", error: m.ok ? "" : m.message, result: m.ok && m.heard ? m : null });
    if (m.ok && m.saved) {
      this.d.toast(m.heard ? T`Listo: desde ahora te escucha ese servidor. Entendió «${m.heard}» en ${num(m.seconds)} s.` : T("Listo: desde ahora te escucha el Whisper de la HMI."), 6000);
      this.voxStt = null;
      if (here_) this.stack.pop();
    } else if (!here_) this.d.toast(m.ok ? T`Entendió «${m.heard}» en ${num(m.seconds)} s.` : T`No se pudo: ${m.message}.`, 5000);
    if (here(this)) { this.render(); if (here_) this.body.scrollTop = 0; }
  };

  P._listen = function (key, speaker = null) {
    const id = `${key}|${speaker ?? ""}`;
    unlockAudio();
    this.voxPlaying = id;
    this.d.send({ type: "voice_demo", key, speaker });
    this.render();
    clearTimeout(this._voxT);
    this._voxT = setTimeout(() => { if (this.voxPlaying === id) this.voiceDemoDone(); }, 35000);
  };
  P._listenBtn = function (key, speaker, name) {
    const on = this.voxPlaying === `${key}|${speaker ?? ""}`;
    return this.btn(on ? "…" : h("span", { html: svg("play") }), "tv-btn--sm tv-vox__play", () => this._listen(key, speaker),
      { disabled: on, "aria-label": T`Escuchar ${name}`, needs: key.startsWith("srv:") ? "agent_voice" : "voice_demo" });
  };
  P._link = function (icon, title, sub, on, extra = null) {
    return h("button.tv-row.tv-acct", { type: "button", on: { click: on } }, h("span.tv-acct__i", { html: svg(icon) }),
      h("span.tv-row__main", h("span.tv-row__title", title), h("span.tv-row__meta", sub)), extra, h("span.tv-chev", { html: svg("chev") }));
  };

  // ------------------------------------------------------------ portada
  P.vVoices = function () {
    this._askVoices();
    const m = this.vox;
    const action = this.helpBtn("equipo", "21-voces-idiomas-y-servicios");
    if (!m) return { title: T("Voz"), body: [skeleton("rows", 5)], action };
    const langs = Object.entries(m.langs).sort((a, b) => a[1].localeCompare(b[1], LOCALE));
    const mine = h("select.tv-input", { "aria-label": T("En qué idioma hablás"), on: { change: (e) => this.d.send({ type: "speech_lang", lang: e.target.value }) } },
      h("option", { value: "", selected: !m.lang }, T`${m.langs[m.default_lang] || m.default_lang} (el de esta instalación)`),
      h("option", { value: "auto", selected: m.lang === "auto" }, T("Detectarlo solo")),
      langs.filter(([c]) => c !== m.default_lang).map(([c, n]) => h("option", { value: c, selected: m.lang === c }, n)));
    const agents = this.people.map((p) => {
      const v = m.agents[p.id] || {};
      return h("button.tv-row.tv-acct", { type: "button", disabled: !can("agent_voice"), on: { click: () => this.push({ kind: "voice", id: `agent:${p.id}` }) } }, this.avatar(p, "sm"),
        h("span.tv-row__main", h("span.tv-row__title", display(p)), h("span.tv-row__meta", v.label || "")),
        can("agent_voice") ? h("span.tv-chev", { html: svg("chev") }) : null);
    });
    const svc = m.services.map((s) => this._link("server", s.name, s.problem ? T`Ahora ${s.problem}` : `${s.voices.length} ${s.voices.length === 1 ? T("voz") : T("voces")}${s.cap ? T` · ${num(s.used)} de ${num(s.cap)} caracteres este mes` : ""}`,
      () => { this.voxSvc = { cap: s.cap || "" }; this.push({ kind: "voice", id: `service:${s.id}` }); }));
    return { title: T("Voz"), action, body: [
      can("speech_lang") ? this.section(T("En qué idioma hablás"), mine, h("p.tv-hint", T("Así te escucha la app cuando usás el micrófono. Es solo para tu cuenta. ")
        + (m.lang === "auto" ? T("Detectarlo solo puede fallar con frases muy cortas.") : ""))) : null,
      can("stt_save") ? this.section(T("Con qué te escucha"), h("div.tv-list",
        this._link("server", m.stt.mode === "server" ? T("Servidor de transcripción") : T("Whisper de la HMI"),
          m.stt.mode !== "server" ? T("Corre en la HMI, sin internet") : m.stt.problem ? T`Ahora ${m.stt.problem}: escucha el Whisper de la HMI` : m.stt.url,
          () => { this.voxStt = null; this.push({ kind: "voice", id: "stt" }); }))) : null,
      this.section(T("La voz de cada agente"), h("div.tv-list", agents)),
      can("voice_service_add") ? this.section(T("Servicios de voz"),
        h("p.tv-hint", T("Además de Piper, que viene incluido, podés usar un servidor de voz tuyo o tu cuenta de ElevenLabs. Si uno falla, el agente sigue hablando con Piper.")),
        svc.length ? h("div.tv-list", svc) : null,
        this.btn(h("span", { html: T`${svg("plus")} Sumar un servicio` }), "tv-btn--add tv-btn--wide", () => { this.voxSvc = { kind: "openai" }; this.push({ kind: "voice", id: "add" }); })) : null,
      this.section(T("Voces de Piper"), h("div.tv-list",
        this._link("download", T("Instaladas y catálogo"), T`${m.installed.length} ${m.installed.length === 1 ? T("instalada") : T("instaladas")} · ${m.available.length} para descargar`, () => { this.voxQ = ""; this.push({ kind: "voice", id: "piper" }); }))),
    ] };
  };

  P.vVoice = function (s) {
    this._askVoices();
    if (!this.vox) return { title: T("Voz"), body: [skeleton("rows", 5)] };
    const [what, id] = [s.id.split(":")[0], s.id.slice(s.id.indexOf(":") + 1)];
    return what === "agent" ? this.vVoicePick(id) : what === "piper" ? this.vPiper() : what === "stt" ? this.vStt() : what === "add" ? this.vServiceAdd() : this.vService(id);
  };

  P._voxSearch = function (placeholder) {
    return h("input.tv-input.tv-vox__q", { type: "search", value: this.voxQ || "", placeholder, "aria-label": placeholder, on: { input: (e) => {
      this.voxQ = e.target.value;
      clearTimeout(this._voxQT);
      this._voxQT = setTimeout(() => { this.render(); const i = this.body.querySelector(".tv-vox__q"); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 250);
    } } });
  };
  const piperName = (v) => `${v.name} · ${v.country}`;

  // ------------------------------------------------------------ elegir la voz de un agente
  P.vVoicePick = function (agent) {
    const m = this.vox, p = this.person(agent) || { id: agent }, cur = m.agents[agent] || {}, q = fold(this.voxQ);
    const pick = (key, speaker = null) => { unlockAudio(); this.voxPlaying = `${key}|${speaker ?? ""}`; this.d.send({ type: "agent_voice", agent, key, speaker }); this.render(); };
    const row = (key, name, sub, speakers = []) => {
      const on = cur.key === key;
      const spk = on ? cur.speaker ?? speakers[0]?.id ?? null : speakers[0]?.id ?? null;
      return h(`div.tv-vox${on ? ".is-on" : ""}`, h("button.tv-vox__pick", { type: "button", "aria-pressed": String(on), on: { click: () => { if (!on) pick(key, spk); } } },
        h("i.tv-vox__dot", { "aria-hidden": "true" }), h("span.tv-row__main", h("span.tv-row__title", name), sub ? h("span.tv-row__meta", sub) : null)),
      on && speakers.length ? h("select.tv-input.tv-vox__spk", { "aria-label": T("Hablante"), on: { change: (e) => pick(key, Number(e.target.value)) } },
        speakers.map((x) => h("option", { value: x.id, selected: x.id === spk }, /^\D/.test(x.name) && x.name.length > 3 ? x.name : T`Hablante ${x.id + 1}`))) : null,
      this._listenBtn(key, spk, name));
    };
    const match = (...t) => !q || fold(t.join(" ")).includes(q);
    const groups = m.services.map((s) => {
      const vs = s.voices.filter((v) => match(v.name, v.info, s.name)).sort((a, b) => (b.key === cur.key) - (a.key === cur.key));
      return vs.length ? this.section(`${s.name} · ${vs.length}`,
        s.external ? h("p.tv-hint", T`Lo que diga ${display(p)} se manda a ese servicio, fuera de tu red${s.cap ? T`. Tope del mes: ${num(s.used)} de ${num(s.cap)} caracteres` : ""}.`) : null,
        s.problem ? h("p.tv-hint.tv-hint--err", T`Ahora ${s.problem}: mientras tanto habla con Piper.`) : null,
        h("div.tv-list", vs.slice(0, SHOWN).map((v) => row(v.key, v.name, v.info))),
        vs.length > SHOWN ? h("p.tv-hint", T`Hay ${vs.length - SHOWN} más: buscá por nombre.`) : null) : null;
    });
    const piper = m.installed.filter((v) => match(v.name, v.country, v.lang_name));
    const total = m.installed.length + m.services.reduce((n, s) => n + s.voices.length, 0);
    const none = !piper.length && groups.every((g) => !g);
    return { title: T`Voz de ${display(p)}`, sub: cur.label || "", body: [
      total > 8 ? this._voxSearch(T("Buscar una voz")) : null, groups,
      piper.length ? this.section("Piper", h("div.tv-list", piper.map((v) => row(v.key, piperName(v), T`${v.lang_name} · calidad ${v.quality}`, v.speakers)))) : null,
      none ? this.empty(T("Ninguna voz se llama así.")) : null,
      h("p.tv-hint", T("Tocá una voz para elegirla: vale desde la próxima frase. ")
        + (can("voice_download") ? T("Para tener más, descargá otras de Piper o sumá un servicio en Más → Voz.") : T("Las que faltan las suma el Dueño en Más → Voz."))),
    ].flat() };
  };

  // ------------------------------------------------------------ Piper: instaladas y catálogo
  P.vPiper = function () {
    const m = this.vox, q = fold(this.voxQ), all = [...m.available];
    const count = {};
    for (const v of all) count[v.lang] = (count[v.lang] || 0) + 1;
    const mine = m.lang && m.lang !== "auto" ? m.lang : m.default_lang;
    const lang = this.voxLang ??= count[mine] ? mine : "";
    const names = Object.fromEntries(all.map((v) => [v.lang, v.lang_name]));
    const list = all.filter((v) => (q ? true : !lang || v.lang === lang) && (!q || fold(`${v.name} ${v.country} ${v.lang_name}`).includes(q)));
    const licence = (key) => { const [loc, name, q] = key.split("-"); return `https://huggingface.co/rhasspy/piper-voices/blob/main/${loc.split("_")[0]}/${loc}/${name}/${q}/MODEL_CARD`; };
    const row = (v, ...acts) => h("div.tv-vox", { "data-voice": v.key }, h("div.tv-vox__pick", h("span.tv-row__main", h("span.tv-row__title", piperName(v)),
      h("span.tv-row__meta", this.voxPct?.[v.key] != null ? T`Descargando… ${this.voxPct[v.key]} %`
        : T`${v.lang_name} · calidad ${v.quality}${v.size_mb ? ` · ${v.size_mb} MB` : ""}${v.speakers.length ? T` · ${v.speakers.length} hablantes` : ""}`),
      h("a.tv-row__meta", { href: licence(v.key), target: "_blank", rel: "noopener noreferrer" }, T("Licencia de la voz")))),
    this._listenBtn(v.key, v.speakers[0]?.id ?? null, v.name), ...acts);
    const drop = (v) => m.in_use.includes(v.key) ? h("small.tv-vox__use", T("en uso")) : this.btn(this.voxSure === v.key ? T("¿Seguro?") : T("Borrar"), "tv-btn--sm tv-btn--danger", () => {
      if (this.voxSure !== v.key) { this.voxSure = v.key; this.render(); return; }
      this.voxSure = "";
      this.d.send({ type: "voice_delete", key: v.key });
    }, { needs: "voice_delete" });
    return { title: T("Voces de Piper"), body: [
      this.section(T`Instaladas · ${m.installed.length}`, h("div.tv-list", m.installed.map((v) => row(v, drop(v))))),
      can("voice_download") ? this.section(T("Para descargar"),
        h("select.tv-input", { "aria-label": T("Idioma"), on: { change: (e) => { this.voxLang = e.target.value; this.voxQ = ""; this.render(); } } },
          h("option", { value: "", selected: !lang }, T`Todos los idiomas · ${all.length}`),
          Object.keys(count).sort((a, b) => names[a].localeCompare(names[b], LOCALE)).map((c) => h("option", { value: c, selected: c === lang }, `${names[c]} · ${count[c]}`))),
        this._voxSearch(T("Buscar en todos los idiomas")),
        m.error ? h("p.tv-hint.tv-hint--err", m.error) : null,
        list.length ? h("div.tv-list", list.slice(0, SHOWN).map((v) => row(v, this.btn(T("Descargar"), "tv-btn--sm", () => {
          (this.voxPct ??= {})[v.key] = 0;
          this.d.send({ type: "voice_download", key: v.key });
          this.render();
        }, { disabled: this.voxPct?.[v.key] != null })))) : m.error ? null : this.empty(q ? T("Ninguna voz coincide.") : T("Ya tenés todas las de este idioma.")),
        list.length > SHOWN ? h("p.tv-hint", T`Hay ${list.length - SHOWN} más: elegí un idioma o buscá por nombre.`) : null,
        h("p.tv-hint", T("Voces oficiales de Piper. Se bajan de su repositorio y se verifican antes de usarlas. Corren acá: lo que dicen no sale de tu red. Cada una tiene su licencia: algunas no permiten uso comercial."))) : null,
    ] };
  };

  // ------------------------------------------------------------ con qué escucha
  P.vStt = function () {
    const cur = this.vox.stt, st = this.voxStt ??= { mode: cur.mode, url: cur.url, model: cur.model, key: "" };
    const own = st.mode === "server", busy = !!st.busy;
    const inp = (key, attrs) => h("input.tv-input", { value: st[key] || "", autocomplete: "off", autocapitalize: "none", spellcheck: "false", disabled: busy, ...attrs, on: { input: (e) => { st[key] = e.target.value; } } });
    const opt = (id, label, desc) => h("button.tv-option", { type: "button", "aria-pressed": String(st.mode === id), disabled: busy, on: { click: () => { Object.assign(st, { mode: id, error: "", result: null }); this.render(); } } }, h("b", label), h("small", desc));
    const go = (type) => {
      st.result = null;
      st.error = own && !st.url?.trim() ? T("falta la dirección") : "";
      if (!st.error) {
        st.busy = type;
        this.d.send({ type, mode: st.mode, url: st.url || "", key: (st.key || "").trim(), model: st.model || "" });
      }
      this.render();
      this.body.scrollTop = 0;
    };
    return { title: T("Con qué te escucha"), body: [
      st.error ? h("p.tv-result.is-bad", { role: "alert" }, T`No se pudo: ${st.error}.`) : null,
      st.result ? h("div", { role: "status" }, h("p.tv-result.is-ok", T`Entendió «${st.result.heard}» en ${num(st.result.seconds)} s.`), h("p.tv-hint", T`La frase era: «${st.result.said}»`)) : null,
      cur.problem ? h("p.tv-hint.tv-hint--err", T`Ahora ${cur.problem}: mientras tanto escucha el Whisper de la HMI.`) : null,
      h("div.tv-pick.tv-pick--col", opt("local", T("Whisper de la HMI"), T("Viene incluido y corre en la CPU de la HMI. Tu voz no sale de ahí.")),
        opt("server", T("Servidor de transcripción"), T("Uno tuyo que hable el formato de OpenAI (Speaches, whisper.cpp, LocalAI…), o la cuenta de OpenAI."))),
      own ? [
        field(T("Dirección"), inp("url", { type: "url", inputmode: "url", placeholder: "http://192.168.1.30:8001/v1" }), T("La HMI se conecta, no lo instala. Si corre en esta misma máquina: http://host.docker.internal:PUERTO/v1.")),
        cur.from_env ? h("p.tv-hint", T("Esta dirección viene de HMI_STT_URL. Lo que guardes acá la reemplaza.")) : null,
        field(T("Clave (si la pide)"), inp("key", { type: "password", autocomplete: "new-password", placeholder: cur.has_key ? T("la que ya está guardada") : T("opcional") })),
        field(T("Modelo (opcional)"), inp("model", { placeholder: "whisper-1" }), T("Si el servidor tiene varios, el nombre del que querés usar.")),
        this.btn(st.busy === "stt_test" ? T("Probando…") : T("Probar"), "tv-btn--wide", () => go("stt_test"), { disabled: busy }),
        h("p.tv-hint", T("La prueba le manda una frase dicha por Piper y te muestra qué entendió. Si el servidor falla, te sigue escuchando el Whisper de la HMI. Si está en internet, lo que digas por el micrófono sale de tu red.")),
      ] : null,
    ].flat(), bar: this.btn(st.busy === "stt_save" ? (own ? T("Probando…") : T("Guardando…")) : own ? T("Probar y guardar") : T("Guardar"), "tv-btn--primary tv-btn--wide", () => go("stt_save"), { disabled: busy }) };
  };

  // ------------------------------------------------------------ servicios
  P.vServiceAdd = function () {
    const st = this.voxSvc ??= { kind: "openai" };
    const own = st.kind === "openai";
    const inp = (key, attrs) => h("input.tv-input", { value: st[key] || "", autocomplete: "off", autocapitalize: "none", spellcheck: "false", ...attrs, on: { input: (e) => { st[key] = e.target.value; } } });
    const opt = (id, label, desc) => h("button.tv-option", { type: "button", "aria-pressed": String(st.kind === id), disabled: !!st.busy, on: { click: () => { st.kind = id; st.error = ""; this.render(); } } }, h("b", label), h("small", desc));
    return { title: T("Sumar un servicio de voz"), body: [
      st.error ? h("p.tv-result.is-bad", { role: "alert" }, T`No se pudo: ${st.error}.`) : null,
      h("div.tv-pick.tv-pick--col", opt("openai", T("Servidor de voz"), T("Uno tuyo que hable el formato de OpenAI (Kokoro-FastAPI, LocalAI…), o la cuenta de OpenAI.")),
        opt("elevenlabs", "ElevenLabs", T("Con la clave de tu cuenta. Es pago según lo que se habla."))),
      own ? field(T("Dirección"), inp("url", { type: "url", inputmode: "url", placeholder: "http://192.168.1.30:8880/v1" }), T("La HMI se conecta, no lo instala. Si corre en esta misma máquina: http://host.docker.internal:PUERTO/v1.")) : null,
      field(own ? T("Clave (si la pide)") : T("Clave de tu cuenta"), inp("key", { type: "password", autocomplete: "new-password", placeholder: own ? T("opcional") : "sk_…" }),
        own ? "" : T("En ElevenLabs: Developers → API Keys. Alcanza con permiso para Text to Speech y para leer las voces (Voices). Queda en el servidor y no se vuelve a mostrar.")),
      field(T("Nombre (opcional)"), inp("name", { maxLength: 40, autocapitalize: "sentences", placeholder: own ? T("ej. Voz de casa") : "ElevenLabs" })),
      own ? h("details.tv-more", { open: !!(st.voices || st.model) }, h("summary", T("Si el servidor no dice qué voces tiene")),
        field(T("Voces"), inp("voices", { placeholder: "ana, beto" }), T("Separadas por comas, como las llama el servidor.")), field(T("Modelo"), inp("model", { placeholder: T("se detecta solo") }))) : null,
      h("p.tv-hint", own ? T("Se prueba con una palabra antes de guardarlo. Si está en internet, lo que digan los agentes que lo usen sale de tu red.")
        : T("Lo que digan los agentes que la usen sale de tu red. Arranca con un tope de 30.000 caracteres por mes, que podés cambiar; al llegar, siguen con Piper.")),
    ], bar: this.btn(st.busy ? T("Probando…") : T("Probar y guardar"), "tv-btn--primary tv-btn--wide", () => {
      st.error = own && !st.url?.trim() ? T("falta la dirección") : !own && !st.key?.trim() ? T("falta la clave") : "";
      if (st.error) { this.render(); this.body.scrollTop = 0; return; }
      st.busy = st.leave = true;
      this.d.send({ type: "voice_service_add", kind: st.kind, url: st.url || "", key: (st.key || "").trim(), name: st.name || "", model: own ? st.model || "" : "", voices: own ? st.voices || "" : "" });
      this.render();
    }, { disabled: !!st.busy }) };
  };

  P.vService = function (id) {
    const s = this.vox.services.find((x) => x.id === id), st = this.voxSvc ??= {};
    if (!s) return { title: T("Servicio de voz"), body: [this.empty(T("Ese servicio ya no está."))] };
    const send = (type, extra = {}, leave = false) => { Object.assign(st, { busy: true, leave, error: "" }); this.d.send({ type, id, ...extra }); this.render(); };
    const users = this.people.filter((p) => (this.vox.agents[p.id]?.key || "").startsWith(`srv:${id}:`)).map(display);
    const cap = h("input.tv-input", { type: "number", min: 0, step: 1000, inputmode: "numeric", value: st.cap ?? s.cap ?? "", placeholder: T("sin tope"), "aria-label": T("Tope de caracteres por mes"), on: { input: (e) => { st.cap = e.target.value; } } });
    return { title: s.name, sub: s.kind_label, body: [
      st.error ? h("p.tv-result.is-bad", { role: "alert" }, T`No se pudo: ${st.error}.`) : null,
      this.section(T("Estado"), h("p.tv-hint", s.problem ? T`Ahora ${s.problem}. Mientras tanto se habla con Piper.` : `${s.voices.length} ${s.voices.length === 1 ? T("voz") : T("voces")}${users.length ? T`. La usan: ${users.join(", ")}` : T(". Todavía no la usa nadie")}.`),
        s.url ? h("p.tv-mono.tv-imp__path", s.url) : null,
        this.btn(st.busy && !st.leave ? T("Consultando…") : T("Probar y releer las voces"), "tv-btn--wide", () => send("voice_service_refresh"), { disabled: !!st.busy })),
      s.kind === "elevenlabs" ? this.section(T("Modelo"), h("div.tv-pick.tv-pick--col", [["eleven_flash_v2_5", T("Rápido"), T("Contesta enseguida. Para charlar.")], ["eleven_multilingual_v2", T("Mejor calidad"), T("Suena mejor y tarda más en empezar.")]].map(([v, l, d]) =>
        h("button.tv-option", { type: "button", "aria-pressed": String(s.model === v), disabled: !!st.busy, on: { click: () => { if (s.model !== v) send("voice_service_set", { model: v }); } } }, h("b", l), h("small", d))))) : null,
      this.section(T("Tope por mes"), h("p.tv-hint", T`Este mes: ${num(s.used)} caracteres. Al llegar al tope los agentes siguen hablando con Piper. Vacío o 0: sin tope.`),
        h("div.tv-row2", cap, this.btn(T("Guardar"), "tv-btn--sm tv-btn--primary", () => send("voice_service_set", { cap: Number(cap.value) || 0 }), { disabled: !!st.busy }))),
      h("section.tv-sec.tv-danger", h("h3.tv-label", T("Zona peligrosa")), st.sure ? [h("p", T`Se borra su clave${users.length ? T` y ${users.join(", ")} ${users.length === 1 ? T("vuelve") : T("vuelven")} a su voz de Piper` : ""}.`),
        h("div.tv-actions", this.btn(T("Sí, quitar"), "tv-btn--danger", () => send("voice_service_remove", {}, true), { disabled: !!st.busy }), this.btn(T("Cancelar"), "", () => { st.sure = false; this.render(); }))]
        : this.btn(T("Quitar el servicio"), "tv-btn--danger tv-btn--wide", () => { st.sure = true; this.render(); })),
    ] };
  };
}
