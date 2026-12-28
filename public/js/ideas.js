/* ============================================================
   REUNIÓN DE IDEAS — el equipo propone proyectos nuevos (hmi/ideas.py)
   Es una reunión como las demás (meeting.js), con su propia preparación (el lineamiento general) y su propia
   tarjeta: cada idea trae el plan entero. Aprobarla crea el proyecto y lo deja andando solo.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { voiceStatus } from "./voicefx.js";
import { renderMarkdown } from "./markdown.js";
import { roleOf } from "./roles.js";

export const IDEAS = "_ideas";
const SPEAKERS = 5;          // para que sea corta: uno de cada especialidad
const SIZE = { chico: T("chico"), mediano: T("mediano"), grande: T("grande") };
/** Hasta cuándo esperan las ideas de una reunión que no se terminó (LIFE en hmi/ideas.py). */
const until = (started) => new Date((started + 86400) * 1000).toLocaleString(LOCALE, { weekday: "long", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const GUIDE = [
  ["quienes", T("Quiénes son"), T("A qué te dedicás, o quiénes usan esto. Ej.: una familia; un estudio de arquitectura.")],
  ["interesa", T("Qué interesa"), T("Ej.: juegos para el celular, cosas para la casa, automatizar presupuestos.")],
  ["evitar", T("Qué no"), T("Ej.: nada que necesite pagar un servicio.")],
];

export function installIdeas(TeamView, k) {
  const { h, svg, display, mainName, grow } = k;
  const P = TeamView.prototype;

  /** Quiénes van, si no se elige: uno por especialidad. */
  P.ideaCrew = function () {
    const seen = new Set();
    return this.subagents.filter((p) => { const r = roleOf(p); return seen.has(r) ? false : seen.add(r); }).slice(0, SPEAKERS);
  };

  // ------------------------------------------------------------ el lineamiento general
  P.onGuideline = function (m) {
    const g = (this._gl ??= {});
    if (m.heard != null) { g.tell = m.heard; g.heard = m.heard; }
    if (m.error) { g.busy = null; g.heard = ""; this.d.toast(m.error, 5000); }
    if (m.guideline) { g.saved = m.guideline; }
    if (m.draft) { Object.assign(g, { busy: null, telling: false, fields: m.draft, open: true }); this.d.toast(T("Revisalo y guardalo."), 4000); }
    if (m.saved) { Object.assign(g, { fields: null, open: false, tell: "", heard: "" }); this.d.toast(T("Guardado."), 2500); }
    if (this.screen.kind === "meeting") this._soft();
  };

  P._glDictate = async function () {
    const g = this._gl;
    if (g.busy === "listening") {
      const rec = await this.d.dictation?.stop();
      if (!rec || rec.duration < 0.6) { g.busy = null; this.d.toast(T("Muy corto: hablá un poco más.")); return this.render(); }
      Object.assign(g, { busy: "thinking", dictated: true, heard: "" });
      this.d.send({ type: "guideline_draft", data: rec.data, mime: rec.mime });
      return this.render();
    }
    if (g.busy) return;
    try { await this.d.dictation.start(); } catch { return this.d.toast(T("No pude abrir el micrófono.")); }
    Object.assign(g, { busy: "listening", since: Date.now(), heard: "" });
    this.render();
  };

  P.guidelineSection = function () {
    const g = (this._gl ??= {});
    if (!g.saved) {
      if (!g.asked) { g.asked = true; this.d.send({ type: "guideline" }); }
      return null;
    }
    const has = GUIDE.some(([key]) => g.saved[key]), fields = (g.fields ??= { ...g.saved });
    if (!g.open && !g.telling) {
      return this.section(T("Lineamiento general"),
        has ? h("div.id-guide", GUIDE.filter(([key]) => g.saved[key]).map(([key, label]) => h("div", h("b", label), h("div.tv-md", { html: renderMarkdown(g.saved[key]) }))))
          : h("p.tv-hint", T("Contá a qué te dedicás y qué te interesa: es lo que más mejora las ideas. Se guarda para las próximas.")),
        h("div.tv-actions",
          this.btn(h("span", { html: `${svg("mic")} ${has ? T("Contar algo más") : T("Contarlo")}` }), has ? "tv-btn--sm" : "tv-btn--add", () => { g.telling = true; this.render(); }),
          this.btn(has ? T("Cambiar") : T("Escribirlo"), "tv-btn--sm", () => { g.open = true; g.fields = { ...g.saved }; this.render(); })));
    }
    if (g.telling) {
      return this.section(T("Lineamiento general"),
        h("p.tv-hint", T`Contalo con tus palabras. ${mainName()} lo ordena y vos lo revisás antes de guardar.`),
        h("textarea.tv-input", { rows: 3, value: g.tell || "", placeholder: T("Somos… Nos gustaría… No queremos…"), on: { input: (e) => { g.tell = e.target.value; grow(e.target); } } }),
        voiceStatus(g.busy, { level: this.d.dictation?.level, since: g.since, heard: g.heard, thinking: g.dictated ? T("Procesando lo que dijiste…") : T`${mainName()} lo está ordenando…` }),
        h("div.tv-actions",
          this.btn(h("span", { html: `${svg("mic")} ${g.busy === "listening" ? T("Terminar de hablar") : T("Dictar")}` }), g.busy === "listening" ? "tv-btn--danger" : "", () => this._glDictate(), { disabled: g.busy === "thinking" }),
          this.btn(g.busy === "thinking" ? T("Ordenando…") : T("Ordenarlo"), "tv-btn--primary", () => {
            if (!(g.tell || "").trim()) return this.d.toast(T("Escribí o dictá algo primero."));
            Object.assign(g, { busy: "thinking", dictated: false, heard: "" });
            this.d.send({ type: "guideline_draft", text: g.tell });
            this.render();
          }, { disabled: !!g.busy }),
          this.btn(T("Cancelar"), "", () => { if (g.busy === "listening") this.d.dictation?.stop(); Object.assign(g, { telling: false, busy: null }); this.render(); })));
    }
    return this.section(T("Lineamiento general"),
      GUIDE.map(([key, label, hint]) => h("label.tv-field", h("span.tv-field__label", label),
        h("textarea.tv-input", { rows: 2, value: fields[key] || "", placeholder: hint, on: { input: (e) => { fields[key] = e.target.value; grow(e.target); } } }))),
      h("div.tv-actions",
        this.btn(T("Guardar"), "tv-btn--primary", () => this.d.send({ type: "guideline_set", guideline: fields })),
        this.btn(T("Cancelar"), "", () => { Object.assign(g, { open: false, fields: null }); this.render(); })));
  };

  /** Lo que cambia en la pantalla de antes de empezar. */
  P.ideasSetup = function (st) {
    return [
      h("p.tv-lead", T("El equipo propone proyectos nuevos: una idea cada uno, cortita, y votan. Quedan hasta tres y decidís vos.")),
      this.guidelineSection(),
      h("label.id-me", h("input", { type: "checkbox", checked: st.aboutMe !== false, on: { change: (e) => { st.aboutMe = e.target.checked; } } }),
        h("span", T`Tener en cuenta lo que ${mainName()} sabe de mí`, h("small", T("Son tus notas de Cuentas y permisos. Se les pide que no las nombren, porque la reunión la pueden ver todos.")))),
    ];
  };

  // ------------------------------------------------------------ cada idea
  /** `decide(action, reason)`: aprobarla o descartarla; sin eso, solo se muestra. */
  P.ideaCard = function (p, { num = 0, decide = null, live = false } = {}) {
    const by = this.person(p.by) || { id: p.by || "?" }, votes = p.votes || [], plan = p.plan, ui = (this._idUi ??= new Map());
    const key = `${p.title}:${p.n}`, say = ui.get(key);
    const row = (label, text) => (text ? h("p.id-row", h("b", label), " ", text) : null);
    const block = (label, text) => (text ? h("div.id-block", h("b", label), h("div.tv-md", { html: renderMarkdown(text) })) : null);
    const names = (plan?.team || []).map((id) => display(this.person(id) || { id }));
    const plans = plan ? h("details.tv-more", h("summary", T("Ver el plan completo")),
      block(T("Objetivo"), plan.objetivo), block(T("Primero"), plan.prioridades), block(T("Queda afuera"), plan.fuera), block(T("Está terminado cuando"), plan.terminado),
      names.length ? row(T("Lo hacen:"), names.join(", ")) : null,
      plan.tasks?.length ? h("div.id-block", h("b", T("Primeras tareas")), h("ol.id-tasks", plan.tasks.map((t) => h("li", t.title, h("small", ` · ${display(this.person(t.agent) || { id: t.agent })}`))))) : null) : null;
    let foot;
    if (p.status === "approved") {
      foot = h("div.mn-fate.is-ok.is-row", h("p", p.made ? T("✓ Es un proyecto y el equipo ya está con él") : T("✓ Aprobada · creando el proyecto…")),
        p.made ? this.btn(T("Ver proyecto"), "tv-btn--sm", () => this.push({ kind: "project", id: p.made })) : null);
    } else if (p.status === "discarded") foot = h("div.mn-fate", h("p", p.reason ? T`Descartada: ${p.reason}` : T("Descartada")));
    else if (p.planning) foot = h("div.mn-fate", h("p", T("Escribiendo el plan…")));
    else if (live) foot = null;
    else if (!decide) foot = h("div.mn-fate.is-wait", h("p", T("Sin decidir")));
    else if (say != null) {
      foot = h("div.mn-fate", h("label.tv-field", h("span.tv-field__label", T("¿Por qué no? (opcional: así aprenden)")),
        h("input.tv-input", { type: "text", maxLength: 200, value: say, placeholder: T("Ej.: no me interesan las redes sociales"), on: { input: (e) => ui.set(key, e.target.value) } })),
      h("div.tv-actions", this.btn(T("Descartar"), "tv-btn--sm tv-btn--danger", () => { const why = ui.get(key); ui.delete(key); decide("discard", why); }),
        this.btn(T("Cancelar"), "tv-btn--sm", () => { ui.delete(key); this.render(); })));
    } else {
      foot = h("div.mn-fate", h("div.tv-actions.id-acts", this.btn(T("Crear el proyecto"), "tv-btn--add", () => decide("approve", "")),
        this.btn(T("Descartar"), "", () => { ui.set(key, ""); this.render(); })),
      h("p.tv-hint", T("Al crearlo, el equipo arranca con las primeras tareas y después se reúne y sigue solo hasta terminarlo. Lo podés frenar desde Automáticas, en el proyecto.")));
    }
    return h(`article.mt-prop.mn-prop.is-${p.status}`,
      h("div.mn-prop__head", num ? h("span.mt-num", String(num)) : this.avatar(by, "sm"),
        h("div.mt-prop__main", p.carried ? h("span.mt-prop__from", T("De una reunión anterior")) : null,
          p.different || p.similar ? h("span.mt-prop__tags", p.different ? h("span.mt-kind.mt-kind--quality", T("algo distinto")) : null,
            p.similar ? h("span.mt-kind.mt-kind--dup", T`parecida a «${p.similar.title}»`) : null) : null,
          h("h4.mt-prop__title", p.title), h("span.mt-prop__meta", T`La propuso ${p.by_name} · ${SIZE[p.size] || p.size || ""}`)),
        votes.length ? h("span.mt-score", { title: T("Promedio de los votos") }, h("b", (p.score || 0).toLocaleString(LOCALE)), h("span.mt-stars", { "aria-hidden": "true" }, h("i", { style: `width:${((p.score || 0) / 5) * 100}%` }))) : null),
      h("div.mn-prop__body", h("p", p.body), row(T("Para:"), p.for), row(T("Por qué ahora:"), p.why), row(T("Se apoya en:"), p.based),
        p.objections?.length ? h("ul.mt-objs", p.objections.map((o) => h("li", h("b", T`Reparo de ${o.name}`), ` — ${o.why}`))) : null,
        plans,
        votes.length ? h("details.tv-more", h("summary", T`Qué votó cada uno · ${votes.length}`),
          h("ul.mt-votes", votes.map((v) => h("li", h("b", `${v.name} · ${v.score}`), v.why ? ` — ${v.why}` : "")))) : null),
      foot);
  };

  /** Las ideas de la reunión que está abierta. */
  P.ideasRoom = function (d, props, live) {
    const thinking = live && this._mt.quiet === d.id ? h("p.tv-hint", T("Están terminando de pensar, en silencio. Las ideas completas aparecen acá en un rato.")) : null;
    if (!props.length) return [thinking, this.empty(live ? T("Las ideas aparecen a medida que las cuentan.") : T("Esta vez nadie propuso nada que valga la pena."))];
    const open = props.filter((p) => p.status === "pending"), rest = props.filter((p) => p.status !== "pending");
    const decide = (p) => (action, reason) => {
      this.d.send({ type: "meeting_proposal", n: p.n, action, edit: { reason } });
      Object.assign(p, action === "approve" ? { status: "approved", made: null } : { status: "discarded", reason });
      this.render();
    };
    return [thinking, open.length && !live && can("meeting_voice") ? this._mtVoice() : null,
      h("div.tv-list.mn-props", open.map((p, i) => this.ideaCard(p, { num: i + 1, live, decide: can("meeting_proposal") ? decide(p) : null })), rest.map((p) => this.ideaCard(p))),
      open.length && !live ? h("p.tv-hint", T`Al terminar, las que no apruebes se borran. Si te vas sin terminar, te esperan hasta el ${until(d.started)}.`) : null];
  };

  /** En Proyectos: pedirle ideas al equipo. */
  P.ideasLink = function () {
    if (!this.subagents.length || !can("meeting_start")) return null;
    const m = this._mt?.data?.kind === "ideas" ? this._mt.data : null, live = !!m && this.meetingActive();
    const wait = !m || live ? 0 : m.proposals.filter((p) => p.status === "pending").length, going = live || wait > 0;
    return h(`button.tv-card.mt-card${going ? ".is-live" : ""}`, { type: "button", on: { click: () => { if (!going) this._mtForm = null; this.push({ kind: "meeting", project: IDEAS, fresh: !going }); } } },
      h("span.mt-card__ic", { html: svg("people") }),
      h("span.mt-card__main", h("span.mt-card__title", T("¿Qué hacemos ahora?")), h("span.mt-card__sub", live ? T("El equipo está pensando ideas") : wait ? wait === 1 ? T`1 idea espera tu decisión, hasta el ${until(m.started)}` : T`${wait} ideas esperan tu decisión, hasta el ${until(m.started)}` : T("El equipo te propone proyectos nuevos y vos decidís"))),
      h("span.tv-chev", { html: svg("chev") }));
  };
}
