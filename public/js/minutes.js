/* ============================================================
   REUNIONES ANTERIORES — la línea de tiempo (kind "minutes") y cada reunión (kind "minute")
   Mirar una reunión no abre la sala ni cambia nada: se lee el resumen, qué se propuso y qué se dijo, y se puede
   escuchar con la voz de cada uno. Lo que quedó sin decidir se decide aparte, si uno quiere.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { VoicePlayer } from "./audio.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";
import { renderMarkdown } from "./markdown.js";
import { KIND_LABEL, PHASES } from "./meeting.js";

const at = (ts, opts) => (ts ? new Date(ts * 1000).toLocaleString(LOCALE, opts) : "?");
const LONG = { weekday: "long", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" };
const SHORT = { weekday: "short", day: "numeric", hour: "2-digit", minute: "2-digit" };
const near = (ts) => at(ts, { day: "numeric", month: "short" });
const WAIT = 90000;          // sin noticias de la voz en este tiempo, se avisa en vez de esperar para siempre
const EXTRA = {
  pause: '<path d="M8 5v14M16 5v14"/>', prev: '<path d="M18 5l-10 7 10 7zM6 5v14"/>', next: '<path d="M6 5l10 7-10 7zM18 5v14"/>',
};
const ico = (n) => `<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true">${EXTRA[n]}</svg>`;

/** Agrega las reuniones anteriores a TeamView. `k` trae las piezas de team.js: h, svg, display. */
export function installMinutes(TeamView, k) {
  const { h, svg } = k;
  const P = TeamView.prototype;

  P._mnInit = function () {
    if (this._mn) return;
    this._mn = { full: new Map(), filter: "all", play: null };
    const player = this._mnPlayer = new VoicePlayer();
    player.oncues = (cues) => cues.forEach((c) => this._mnAt(c.n, c.i));
    player.onend = () => this._mnNext();
  };

  // ------------------------------------------------------------ datos
  P.openMinute = function (project, id, { play = false, tab = "sum" } = {}) {
    this._mnInit();
    this.push({ kind: "minute", id, project: project || "", tab: play ? "talk" : tab, play });
    this._mnAsk(project, id);
  };
  P._mnAsk = function (project, id) { this.d.send({ type: "meeting_view", project: project || "", id }); };
  P._mnAskList = function (project) { this._mtAsked = project; this.d.send({ type: "meeting_minutes", project }); };

  /** meeting_view (una reunión), meeting_clip (la voz de una intervención), meeting_changed (alguien decidió algo). */
  P.onMinutes = function (m) {
    this._mnInit();
    const mn = this._mn, s = this.screen;
    if (m.type === "meeting_clip") return this._mnClip(m);
    if (m.type === "meeting_changed") {
      this._mt?.minutes.delete(m.project);
      this._mtAsked = null;
      if (mn.full.has(m.id)) this._mnAsk(m.project, m.id);
      if (s.kind === "minutes" || s.kind === "meeting") this._soft();
      return;
    }
    mn.full.set(m.id, m);
    if (s.kind !== "minute" || s.id !== m.id) return;
    if (s.play && m.minute?.lines?.length) { s.play = false; this._mnPlay(0); }
    this._soft();
  };

  // ------------------------------------------------------------ escuchar
  /** Suena desde esa intervención (y esa frase). La voz de cada una se pide de a una, con la siguiente ya encargada. */
  P._mnPlay = function (n, i = 0) {
    const s = this.screen, lines = this._mn.full.get(s.id)?.minute?.lines || [];
    if (!lines[n]) return;
    if (this.meetingActive()) return this.d.toast(T("Hay una reunión en curso: esperá a que termine."));
    this._mtPlayer?.stop();
    const old = this._mn.play;
    this._mnPlayer.stop();
    clearTimeout(old?.timer);
    this._mn.play = { id: s.id, project: s.project, lines, n, i, feed: n, on: true, wait: true,
      clips: old?.id === s.id ? old.clips : new Map(), asked: old?.id === s.id ? old.asked : new Set() };
    this._mnFeed();
    this._soft();
  };

  P._mnFeed = function () {
    const p = this._mn.play;
    if (!p?.on || p.feed > p.n + 1) return;          // una adelante alcanza: si la cortan, no se generó de más
    if (p.lines[p.feed] && !p.asked.has(p.feed)) { p.asked.add(p.feed); this.d.send({ type: "meeting_say", project: p.project, id: p.id, n: p.feed }); }
    const clip = p.clips.get(p.feed);
    if (!clip) {
      clearTimeout(p.timer);
      if (p.lines[p.feed]) p.timer = setTimeout(() => { if (this._mn.play === p && p.on && p.wait) this._mnFail(); }, WAIT);
      return;
    }
    clearTimeout(p.timer);
    const n = p.feed++, from = n === p.n && p.i < clip.length ? p.i : 0;
    clip.slice(from).forEach((b64, j) => this._mnPlayer.enqueue(b64, "", [{ n, i: from + j }]));
    if (p.lines[p.feed]) this._mnFeed();
  };

  P._mnFail = function () {
    const p = this._mn.play;
    p.asked = new Set(p.clips.keys());            // lo que no llegó se vuelve a pedir al tocar de nuevo
    this._mnPause();
    this.d.toast(T("La HMI no pudo generar las voces: revisá que haya una instalada en Más → Voz."), 6000);
  };

  P._mnClip = function (m) {
    const p = this._mn.play;
    if (!p || p.id !== m.id) return;
    if (!m.audio?.length) { if (p.on) this._mnFail(); return; }
    p.clips.set(m.n, m.audio);
    if (p.on && m.n === p.feed) this._mnFeed();
  };

  /** Empezó a sonar una frase: se marca en el texto sin redibujar la pantalla. */
  P._mnAt = function (n, i) {
    const p = this._mn.play;
    if (!p) return;
    const moved = p.n !== n || p.wait;
    Object.assign(p, { n, i, wait: false });
    if (moved) { this._mnFeed(); this._soft(); }
    this._mnMark(moved);
  };

  P._mnMark = function (follow) {
    const p = this._mn.play;
    this.body.querySelectorAll(".mn-line").forEach((el) => {
      const on = !!p && p.id === this.screen.id && Number(el.dataset.n) === p.n && (p.on || p.held);
      el.classList.toggle("is-speaking", on);
      const spans = el.querySelectorAll(".mn-say");
      spans.forEach((x, j) => x.classList.toggle("is-now", on && j === Math.min(p.i, spans.length - 1)));
      if (on && follow) {
        const a = el.getBoundingClientRect(), b = this.body.getBoundingClientRect();
        if (a.top < b.top + 60 || a.bottom > b.bottom - 20) this.body.scrollTo({ top: this.body.scrollTop + a.top - b.top - 90, behavior: "smooth" });
      }
    });
  };

  P._mnNext = function () {                        // se quedó sin audio: falta la siguiente, o terminó
    const p = this._mn.play;
    if (!p?.on) return;
    if (p.lines[p.feed]) p.wait = true;
    else { p.on = false; p.held = false; p.n = 0; p.i = 0; }
    this._soft();
    this._mnMark(false);
  };

  P._mnPause = function () {
    const p = this._mn?.play;
    if (!p?.on) return;
    clearTimeout(p.timer);
    p.on = false; p.held = true; p.wait = false;
    this._mnPlayer.stop();
    this._soft();
  };

  /** Al salir de la reunión, se calla (al volver, sigue desde donde quedó). */
  P._mnLeave = function (open) {
    const p = this._mn?.play;
    if (!p?.on || (open && this.screen.kind === "minute" && this.screen.id === p.id)) return;
    clearTimeout(p.timer);
    p.on = false; p.held = true; p.wait = false;
    this._mnPlayer.stop();
  };

  P._mnBar = function (m) {
    const lines = m.lines || [];
    if (!lines.length) return null;
    const mine = this._mn.play?.id === m.id ? this._mn.play : null, n = mine?.n || 0, on = !!mine?.on;
    const go = (to) => () => this._mnPlay(Math.max(0, Math.min(lines.length - 1, to)));
    const icon = (name, label, fn, off) => h("button.mn-ctl", { type: "button", "aria-label": label, title: label, disabled: off, html: ico(name), on: { click: fn } });
    const what = !mine || (!on && !mine.held) ? T("Escuchar la reunión") : mine.wait ? T("Preparando la voz…") : lines[n].name;
    return h("div.mn-play",
      icon("prev", T("La anterior"), go(n - 1), !mine || !n),
      h("button.mn-ctl.is-main", { type: "button", "aria-label": on ? T("Pausar") : T("Escuchar"), html: on ? ico("pause") : svg("play"),
        on: { click: () => { if (on) return this._mnPause(); if (this.screen.tab !== "talk") { this.screen.tab = "talk"; } this._mnPlay(n, mine?.i || 0); } } }),
      icon("next", T("La siguiente"), go(n + 1), !mine || n >= lines.length - 1),
      h("div.mn-play__txt", { "aria-live": "polite" }, h("b", what),
        h("span.mn-play__bar", { "aria-hidden": "true" }, h("i", { style: `width:${mine ? ((n + (on || mine.held ? 1 : 0)) / lines.length) * 100 : 0}%` }))),
      mine && (on || mine.held) ? h("small.mn-play__n", `${n + 1}/${lines.length}`) : null);
  };

  // ------------------------------------------------------------ la línea de tiempo
  P._mnOutcome = function (t) {
    if (!t.total) return [h("span", T("Sin propuestas nuevas"))];
    return [
      h("span", t.total === 1 ? T("1 propuesta") : T`${t.total} propuestas`),
      t.approved ? h("span.is-ok", t.approved === 1 ? T("1 aprobada") : T`${t.approved} aprobadas`) : null,
      t.done ? h("span.is-ok", t.done === 1 ? T("1 ya hecha") : T`${t.done} ya hechas`) : null,
      t.discarded ? h("span", t.discarded === 1 ? T("1 descartada") : T`${t.discarded} descartadas`) : null,
      t.pending ? h("span.is-wait", T`${t.pending} sin decidir`) : null,
    ];
  };

  /** En la pantalla de la reunión nueva: el camino a las anteriores. */
  P.minutesLink = function (project, list) {
    if (!list?.length) return null;
    return h("button.tv-card.mt-card", { type: "button", on: { click: () => this.push({ kind: "minutes", id: project || "" }) } },
      h("span.mt-card__ic", { html: svg("clock") }),
      h("span.mt-card__main", h("span.mt-card__title", T`Reuniones anteriores · ${list.length}`), h("span.mt-card__sub", T`La última: ${at(list[0].date, SHORT)}`)),
      h("span.tv-chev", { html: svg("chev") }));
  };

  /** Al final de Proyectos: las reuniones viejas que se hicieron sin elegir uno. Ya no se hacen, pero se pueden leer y decidir lo que quedó. */
  P.looseMinutes = function () {
    this._mtInit();
    const list = this._mt.minutes.get("");
    if (!list && this._mtAsked !== "") this._mnAskList("");
    if (!list?.length) return null;
    return h("button.tv-link.mn-loose", { type: "button", on: { click: () => this.push({ kind: "minutes", id: "" }) } }, T`Reuniones viejas sin proyecto · ${list.length}`);
  };

  P.vMinutes = function (s) {
    this._mtInit(); this._mnInit();
    const project = s.id || "", list = this._mt.minutes.get(project), mn = this._mn;
    if (!list && this._mtAsked !== project) this._mnAskList(project);
    const head = { title: T("Reuniones anteriores"), sub: project ? this.projectName(project) : T("Sin proyecto") };
    if (!list) return { ...head, body: [skeleton("items", 5)] };
    if (!list.length) return { ...head, body: [this.empty(T("Todavía no hubo reuniones sobre esto."))] };
    const kinds = [["all", T("Todas"), () => true], ["auto", T("Automáticas"), (m) => m.auto], ["pending", T("Con algo sin decidir"), (m) => m.tally.pending]];
    const chips = kinds.map(([id, label, fn]) => [id, label, list.filter(fn)]).filter(([id, , l]) => id === "all" || l.length);
    const [now, , shown] = chips.find(([id]) => id === mn.filter) || chips[0];
    const out = [];
    let month = "";
    for (const m of shown) {
      const mo = at(m.date, { month: "long", year: "numeric" });
      if (mo !== month) { out.push(h("h3.tv-label.mn-month", mo)); month = mo; }
      out.push(h(`button.mn-item${m.tally.pending ? ".is-wait" : m.tally.approved ? ".is-ok" : ""}`, { type: "button", on: { click: () => this.openMinute(project, m.id) } },
        h("span.mn-item__top", h("b", at(m.date, SHORT)), m.auto ? h("small.mt-min__auto", T("automática")) : null, h("span.tv-chev", { html: svg("chev") })),
        m.lead ? h("span.mn-item__lead", m.lead) : null,
        h("span.mn-out", this._mnOutcome(m.tally))));
    }
    const forget = !can("meeting_forget") ? null : this.btn(this._mtForgetting ? T("Olvidando…") : T("Olvidar las reuniones anteriores"), "tv-btn--sm tv-btn--danger", (e) => {
      const b = e.currentTarget;
      if (!b.classList.contains("is-confirm")) { b.classList.add("is-confirm"); b.textContent = T("¿Seguro? La próxima arranca de cero"); return; }
      this._mtForgetting = true;
      this.d.send({ type: "meeting_forget", project });
      this.render();
    }, { disabled: this._mtForgetting });
    return { ...head, body: [
      chips.length > 1 ? h("div.tv-filter", chips.map(([id, label, l]) => h("button.tv-fchip", { type: "button", "aria-pressed": String(id === now),
        on: { click: () => { mn.filter = id; this.render(); } } }, label, " ", h("b", String(l.length))))) : null,
      h("div.mn-list", out), forget ? h("div.mn-forget", forget) : null] };
  };

  // ------------------------------------------------------------ una reunión
  P.vMinute = function (s) {
    this._mtInit(); this._mnInit();
    const got = this._mn.full.get(s.id), m = got?.minute;
    const name = s.project ? this.projectName(s.project) : T("Todo el equipo");
    if (!got) return { title: T("Reunión"), sub: name, body: [skeleton("text", 3, "items", 3)] };
    if (!m) return { title: T("Reunión"), sub: name, body: [this.empty(T("Esa reunión ya no está guardada."))] };
    const props = m.proposals || [], tab = s.tab || "sum";
    const move = (to, label, cls) => h(`button.mn-move${cls}`, { type: "button", disabled: !to, on: { click: () => {
      this._saveScroll(); Object.assign(s, { id: to.id, play: false, deciding: false }); this._mnAsk(s.project, to.id); this.render(true);
    } } }, cls ? [h("span", label), h("span.tv-chev", { html: svg("chev") })] : [h("span.tv-chev", { html: svg("chev") }), h("span", label)]);
    const top = h("section.tv-card.mn-top",
      h("div.mn-top__when", h("b", at(m.date, LONG)), m.auto ? h("small.mt-min__auto", T("automática")) : null),
      h("div.mn-who", (m.people || []).length ? m.people.map((p) => h("span.mn-who__p", this.avatar(this.person(p.id) || p, "sm"), p.name))
        : h("span.mn-who__p", (m.participants || []).join(", "))),
      h("div.mn-out", this._mnOutcome(m.tally)),
      h("div.mn-moves", move(got.prev, got.prev ? T`Anterior · ${near(got.prev.date)}` : T("Es la primera"), ""),
        move(got.next, got.next ? T`Siguiente · ${near(got.next.date)}` : T("Es la última"), ".is-next")));
    const seg = h("div.tv-seg", { role: "tablist" }, [["sum", T("Resumen")], ["props", props.length ? T`Propuestas · ${props.length}` : T("Propuestas")], ["talk", T("Charla")]]
      .map(([id, label]) => h("button", { type: "button", role: "tab", "aria-selected": String(tab === id), on: { click: () => { s.tab = id; this.renderTab(); } } }, label)));
    const body = tab === "props" ? this._mnProps(s, m, got.tasks || {}) : tab === "talk" ? this._mnTalk(m) : this._mnSum(s, m, got.tasks || {});
    return { title: T`Reunión · ${name}`, sub: near(m.date), body: [top, seg, ...body], bar: this._mnBar(m) };
  };

  P._mnSum = function (s, m, tasks) {
    const byName = new Map((m.people || []).map((p) => [p.name.toLowerCase(), p]));
    // la minuta trae un renglón por participante («Nova: …»): se muestra con su cara
    const lines = (m.summary || "").split("\n").map((x) => x.replace(/^\s*[-*•]\s+/, "").trim()).filter(Boolean).map((x) => {
      const cut = x.match(/^([^:]{2,40}):\s+(.+)$/), p = cut && byName.get(cut[1].trim().toLowerCase());
      return p ? h("div.mn-sum__row", this.avatar(this.person(p.id) || p, "sm"), h("div", h("b", p.name), h("div.tv-md", { html: renderMarkdown(cut[2]) })))
        : h("div.mn-sum__row.is-loose", h("div.tv-md", { html: renderMarkdown(x) }));
    });
    const seen = Object.keys(m.covered || {}).filter((id) => tasks[id]);
    const n = m.tally.pending;
    return [
      n ? h("div.mn-pend", h("span", n === 1 ? T("Quedó 1 propuesta sin decidir.") : T`Quedaron ${n} propuestas sin decidir.`),
        can("meeting_decide") ? this.btn(T("Decidir"), "tv-btn--sm tv-btn--add", () => { s.tab = "props"; s.deciding = true; this.renderTab(".tv-seg", true); }) : null) : null,
      this.section(T("Minuta"), lines.length ? h("div.mn-sum", lines) : h("p.tv-hint", T("(sin minuta)"))),
      seen.length ? h("details.tv-more", h("summary", T`Tareas que se repasaron · ${seen.length}`), h("div.tv-list", seen.map((id) => this._mnTask(id, tasks)))) : null,
    ];
  };

  /** Una tarea nombrada en la reunión, como está hoy. */
  P._mnTask = function (id, tasks) {
    const now = this.allTasks.find((t) => t.id === id) || tasks[id];
    return h("button.tv-row", { type: "button", on: { click: () => this.push({ kind: "task", id }) } },
      h("span.tv-row__main", h("span.tv-row__title", now.title)), this.pill(now.paused ? "paused" : now.status), h("span.tv-chev", { html: svg("chev") }));
  };

  P._mnProps = function (s, m, tasks) {
    const props = [...(m.proposals || [])].sort((a, b) => (b.status === "pending") - (a.status === "pending") || (b.score || 0) - (a.score || 0));
    if (!props.length) return [this.empty(T("No hubo propuestas nuevas en esta reunión."))];
    if (m.kind === "ideas") {
      const decide = (p) => (action, reason) => {
        this.d.send({ type: "meeting_decide", project: s.project, id: s.id, n: p.n, action, reason });
        Object.assign(p, action === "approve" ? { status: "approved", made: null } : { status: "discarded", reason });
        this.render();
      };
      return [h("div.tv-list.mn-props", props.map((p) => this.ideaCard(p, { decide: can("meeting_decide") ? decide(p) : null })))];
    }
    return [h("div.tv-list.mn-props", props.map((p) => {
      const by = this.person(p.by) || { id: p.by || "?" }, who = this.person(p.agent);
      const votes = p.votes || [];
      return h(`article.mt-prop.mn-prop.is-${p.status}`,
        h("div.mn-prop__head", this.avatar(by, "sm"),
          h("div.mt-prop__main", h("span.mt-prop__tags", p.kind ? h(`span.mt-kind.mt-kind--${p.kind}`, KIND_LABEL[p.kind] || p.kind) : null),
            h("h4.mt-prop__title", p.title), h("span.mt-prop__meta", T`La propuso ${p.by_name || k.display(by)}`)),
          votes.length ? h("span.mt-score", { title: T("Promedio de los votos") }, h("b", (p.score || 0).toLocaleString(LOCALE)), h("span.mt-stars", { "aria-hidden": "true" }, h("i", { style: `width:${((p.score || 0) / 5) * 100}%` }))) : null),
        h("div.mn-prop__body",
          p.body ? h("div.tv-md", { html: renderMarkdown(p.body) }) : null,
          p.serves ? h("p.mt-prop__serves", h("b", T("Sirve a: ")), p.serves) : null,
          p.objections?.length ? h("ul.mt-objs", p.objections.map((o) => h("li", h("b", T`Reparo de ${o.name}`), ` — ${o.why}`))) : null,
          votes.length ? h("details.tv-more", h("summary", T`Qué votó cada uno · ${votes.length}`),
            h("ul.mt-votes", votes.map((v) => h("li", h("b", `${v.name} · ${v.score}`), v.why ? ` — ${v.why}` : "")))) : null),
        this._mnFate(s, p, who, tasks));
    }))];
  };

  /** Qué pasó después con la propuesta. */
  P._mnFate = function (s, p, who, tasks) {
    if (p.status === "approved") {
      const label = p.auto ? T("Se aprobó sola") : T("Aprobada");
      return h("div.mn-fate.is-ok", h("p", `✓ ${label}${p.agent ? ` · ${T`para ${who ? k.display(who) : p.agent}`}` : ""}`),
        p.task && tasks[p.task] ? this._mnTask(p.task, tasks) : h("p.tv-hint", p.task ? T("Su tarea ya no está en el tablero.") : T("Creando la tarea…")));
    }
    if (p.status === "discarded") return h("div.mn-fate", h("p", T("Descartada")));
    if (!can("meeting_decide")) return h("div.mn-fate.is-wait", h("p", T("Sin decidir (lo decide un Líder)")));
    if (!s.deciding) return h("div.mn-fate.is-wait.is-row", h("p", T("Sin decidir")), this.btn(T("Decidir"), "tv-btn--sm", () => { s.deciding = true; this.render(); }));
    const crew = this.subagents.filter((a) => !s.project || this.crew(s.project).includes(a.id));
    const sel = h("select.tv-input.mt-prop__who", { "aria-label": T("Quién la hace"), "data-keep": `mn:${s.id}:${p.n}` },
      crew.map((a) => h("option", { value: a.id, selected: a.id === p.agent }, k.display(a))));
    const decide = (action) => {
      // se marca al tocar; el servidor confirma con la reunión actualizada (o la devuelve a «sin decidir»)
      this.d.send({ type: "meeting_decide", project: s.project, id: s.id, n: p.n, action, agent: action === "approve" ? sel.value : "" });
      Object.assign(p, action === "approve" ? { status: "approved", agent: sel.value } : { status: "discarded" });
      this.render();
    };
    return h("div.mn-fate.is-wait.is-row", sel, this.btn(T("Aprobar"), "tv-btn--sm tv-btn--add", () => decide("approve")), this.btn(T("Descartar"), "tv-btn--sm", () => decide("discard")));
  };

  P._mnTalk = function (m) {
    const lines = m.lines || [], p = this._mn.play?.id === m.id ? this._mn.play : null;
    if (!lines.length) return [this.empty(T("De esta reunión quedó solo la minuta: es de antes de que se guardara la charla."))];
    const out = [];
    let phase = "";
    lines.forEach((l, n) => {
      if (l.phase && l.phase !== phase) out.push(h("p.mt-phase", PHASES[phase = l.phase] || l.phase));
      const on = !!p && p.n === n && (p.on || p.held), spans = l.spans || [l.text];
      out.push(h(`div.mt-line.mn-line${l.main ? ".is-main" : ""}${on ? ".is-speaking" : ""}`, { "data-n": String(n) },
        this.avatar(this.person(l.agent) || { id: l.agent, main: l.main }, "sm"),
        h("div.mt-line__txt", h("button.mn-line__who", { type: "button", "aria-label": T`Escuchar desde ${l.name}`, on: { click: () => this._mnPlay(n) } }, h("b", l.name), h("span", { html: svg("play") })),
          h("p", spans.map((t, i) => [h(`span.mn-say${on && i === Math.min(p.i, spans.length - 1) ? ".is-now" : ""}`, { on: { click: () => this._mnPlay(n, i) } }, t), " "])))));
    });
    return [h("p.tv-hint", T("Tocá una frase para escuchar desde ahí.")), h("div.mt-log", out)];
  };
}
