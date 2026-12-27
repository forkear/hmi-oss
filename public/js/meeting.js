/* ============================================================
   REUNIÓN DEL EQUIPO — pantalla del Equipo (kind "meeting")
   El agente principal modera; cada subagente cuenta, propone ideas y vota las de los demás.
   Se escucha: cada uno habla con su voz. Las frases aparecen cuando empiezan a sonar.
   Al final, las propuestas ordenadas por puntaje: Aprobar crea la tarea, Descartar la saca.
   Nada se guarda: al terminar la reunión, se olvida.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { VoicePlayer, testSound } from "./audio.js";
import { can } from "./perms.js";
import { voiceStatus } from "./voicefx.js";
import { skeleton } from "./skeleton.js";
// (la respuesta de «decidir con la voz» la muestra main.js; acá se libera el botón)

const KIND_LABEL = { feature: T("Funcionalidad"), quality: T("Calidad"), security: T("Seguridad") };
const PHASES = {
  opening: T("Apertura"), reports: T("Qué hizo cada uno"), ideas: T("Ideas"), votes: T("Votación"), closing: T("Cierre"),
  done: T("Terminó"), stopped: T("Detenida"), error: T("Se cortó"),
};
const day = (ts, long = false) => !ts ? "?" : new Date(ts * 1000).toLocaleDateString(LOCALE,
  long ? { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "numeric" });
const RUNNING = new Set(["opening", "reports", "ideas", "votes", "closing"]);

/** Agrega la reunión a TeamView. `k` trae las piezas de team.js: h, svg, hue. */
export function installMeeting(TeamView, k) {
  const { h, svg } = k;   // k.display, k.hue: nombre y color de cada agente
  const P = TeamView.prototype;

  P._mtInit = function () {
    if (this._mt) return;
    this._mt = { data: null, shown: new Set(), speaking: "", caption: "", muted: false, listening: false, open: new Set(),
      tab: "room", autoTab: false, minutes: new Map(), openMin: new Set() };
    const player = this._mtPlayer = new VoicePlayer();
    player.oncues = (cues) => cues.forEach((c) => c.say != null && this._mtReveal(c.say, c.agent));
    // subtítulo: la frase que está sonando (se cambia sin redibujar toda la pantalla)
    player.onsentence = (text) => {
      if (!text) return;
      this._mt.caption = text;
      const cap = this.body.querySelector(".mt-caption__txt");
      if (cap) cap.textContent = text;
      else this._mtSoft();
    };
    player.onstart = () => this._mtLevel();
    player.onend = () => { this._mt.speaking = ""; this._mt.caption = ""; this._mtSoft(); };
  };

  /** El que habla "titila" con el volumen de su voz (como el borde de Zoom). */
  P._mtLevel = function () {
    if (this._mtRaf) return;
    const tick = () => {
      const p = this._mtPlayer;
      const tile = this.isOpen && this.screen.kind === "meeting" ? this.body.querySelector(".mt-tile.is-speaking") : null;
      if (tile) tile.style.setProperty("--lvl", p.level().toFixed(3));
      this._mtRaf = p.playing ? requestAnimationFrame(tick) : 0;
    };
    this._mtRaf = requestAnimationFrame(tick);
  };

  P._mtSoft = function () { if (this.screen.kind === "meeting") this._soft(); };

  P._mtReveal = function (n, agent) {
    const mt = this._mt;
    mt.shown.add(n);
    mt.speaking = agent || "";
    mt.caption = "";            // la primera frase de este llega enseguida por onsentence
    this._mtStick = true;
    this._mtSoft();
  };

  /** Mensajes del servidor (meeting, meeting_line, meeting_phase, meeting_proposals, meeting_listen, meeting_error). */
  P.onMeeting = function (m) {
    this._mtInit();
    const mt = this._mt;
    if (m.type === "meeting_minutes") {
      mt.minutes.set(m.project || "", m.minutes || []);
      this._mtForgetting = false;
      if (this.screen.kind === "meeting" && !mt.data) this._soft();
      return;
    }
    if (m.type === "meeting_saved") {
      if (mt.data?.id === m.id) { mt.data.summary = m.summary; mt.data.saved = true; mt.data.finished = !!m.finished; }
      if (mt.data) mt.minutes.delete(mt.data.project || "");     // la lista de minutas cambió
      this._mtAsked = null;
      this._mtSoft();
      return;
    }
    if (m.type === "meeting_error") { this.d.toast(m.message, 5000); this._mtBusy = false; mt.voice = null; this._mtSoft(); return; }
    if (m.type === "meeting_voice") { mt.voice = null; this._mtSoft(); return; }
    if (m.type === "meeting") {
      if (!m.id) { mt.data = null; mt.shown.clear(); mt.minutes.clear(); this._mtAsked = null; this._mtPlayer.stop(); this._mtBusy = false; this._mtSoft(); this._badgeMeeting(); return; }
      const fresh = mt.data?.id !== m.id;
      mt.data = m;
      if (fresh || m.replay) { mt.shown.clear(); this._mtPlayer.stop(); }
      if (m.replay) { mt.autoTab = false; mt.tab = "room"; }
      if ("listening" in m) mt.listening = m.listening;
      // lo que ya se dijo (al abrir la pantalla o al reconectar) se muestra entero
      if (!fresh || m.lines.length) m.lines.forEach((l) => mt.shown.add(l.n));
      this._mtBusy = false;
      if (fresh && this.screen.kind !== "meeting" && this.isOpen && this._mtStarting) this.push({ kind: "meeting" });
      this._mtStarting = false;
    } else if (!mt.data || m.id !== mt.data.id) {
      return;
    } else if (m.type === "meeting_line") {
      mt.data.lines.push(m);
      if (m.no_voice && mt.noVoice !== m.id) {
        mt.noVoice = m.id;
        this.d.toast(T("No se pudo generar la voz: revisá que haya una instalada en Más → Voz."), 6000);
      }
      if (m.audio?.length) mt.heard = m.id;
      const cue = [{ say: m.n, agent: m.agent }];
      if (m.audio?.length) m.audio.forEach((b64, i) => this._mtPlayer.enqueue(b64, (m.parts || [])[i] || "", i ? [] : cue));
      else this._mtPlayer.enqueue(null, "", cue);        // en orden: espera a que termine de sonar lo anterior
      return;
    } else if (m.type === "meeting_phase") {
      mt.data.phase = m.phase;
      if (m.error) { mt.data.error = m.error; this.d.toast(T`La reunión se cortó: ${m.error}`, 6000); }
    } else if (m.type === "meeting_proposals") {
      mt.data.proposals = m.proposals;
      if (m.dropped) mt.data.dropped = m.dropped;
    } else if (m.type === "meeting_listen") {
      mt.listening = !!m.on;
    }
    this._badgeMeeting();
    this._mtSoft();
  };

  P._badgeMeeting = function () { this.d.onMeeting?.(this._mt?.data && RUNNING.has(this._mt.data.phase)); };

  P.meetingActive = function () { return !!(this._mt?.data && RUNNING.has(this._mt.data.phase)); };

  /** Tarjeta de la portada del Equipo. */
  P.meetingCard = function () {
    this._mtInit();
    const d = this._mt.data;
    const live = d && RUNNING.has(d.phase);
    const pending = d ? (d.proposals || []).filter((p) => p.status === "pending").length : 0;
    const sub = live ? T`En curso · ${PHASES[d.phase]}${d.project ? ` · ${d.project_name}` : ""}`
      : d && pending ? T`${PHASES[d.phase]} · ${pending} ${pending === 1 ? T("propuesta") : T("propuestas")} para revisar`
        : T("Cada agente cuenta qué hizo y propone mejoras. Vos aprobás o descartás.");
    // terminada y sin nada por decidir: tocarla arranca una nueva (no reabre la anterior)
    return h(`button.tv-card.mt-card${live ? ".is-live" : ""}`, { type: "button", on: { click: () => this.push({ kind: "meeting", fresh: !live && !pending }) } },
      h("span.mt-card__ic", { html: svg("people") }),
      h("span.mt-card__main", h("span.mt-card__title", live || pending ? T("Reunión del equipo") : T("Hacer una reunión")), h("span.mt-card__sub", sub)),
      live ? h("span.mt-card__dot") : h("span.tv-chev", { html: svg("chev") }));
  };

  P.vMeeting = function (s) {
    this._mtInit();
    // Entrar para hacer una reunión nueva: si la anterior ya terminó, se cierra (lo que quedó sin decidir
    // pasa a la próxima, desde su minuta) en vez de volver a mostrarla.
    if (s.fresh) {
      s.fresh = false;
      const old = this._mt.data;
      if (old && !RUNNING.has(old.phase) && can("meeting_close")) this._mtClose(false);
    }
    const d = this._mt.data;
    if (!d) return this._mtSetup(s);
    return this._mtRoom(d);
  };

  // ------------------------------------------------------------ antes de empezar
  P._mtSetup = function (s) {
    const st = this._mtForm ??= { project: s.project || "", agents: null };
    if (s.project && !st.touched) st.project = s.project;
    // la reunión de un proyecto es con su equipo; la de todo el trabajo, con todos
    const crew = st.project ? new Set(this.crew(st.project)) : null;
    const subs = crew ? this.subagents.filter((p) => crew.has(p.id)) : this.subagents;
    if (!st.agents || st.agentsFor !== st.project) { st.agents = new Set(subs.map((p) => p.id)); st.agentsFor = st.project; }
    const projects = (this.data?.projects || []).filter((p) => !p.archived);
    const mins = this._mt.minutes.get(st.project);
    if (!mins && this._mtAsked !== st.project) { this._mtAsked = st.project; this.d.send({ type: "meeting_minutes", project: st.project }); }
    const sel = h("select.tv-input", { "aria-label": T("Tema de la reunión"), on: { change: (e) => { st.project = e.target.value; st.touched = true; this.render(); } } },
      h("option", { value: "", selected: !st.project }, T("Todo el trabajo del equipo")),
      projects.map((p) => h("option", { value: p.slug, selected: st.project === p.slug }, p.name)));
    const chips = h("div.tv-filter.mt-who", subs.map((p) => h("button.tv-fchip", {
      type: "button", "aria-pressed": String(st.agents.has(p.id)),
      on: { click: () => { st.agents.has(p.id) ? st.agents.delete(p.id) : st.agents.add(p.id); this.render(); } },
    }, this.avatar(p, "sm"), k.display(p))));
    const n = st.agents.size;
    return {
      title: T("Reunión del equipo"), sub: T("Queda una minuta, no la charla"),
      body: [
        h("p.tv-lead", T`${this.person("default") ? k.display(this.person("default")) : T("El agente principal")} abre la reunión, cada uno cuenta qué hizo, `
          + T("propone ideas y vota las de los demás. Al final ves las propuestas ordenadas por puntaje y decidís cuáles se hacen.")),
        this.section(T("Tema"), sel),
        this.section(T`Quiénes participan · ${n}`, subs.length ? chips
          : this.empty(st.project ? T("Este proyecto no tiene a nadie en su equipo: sumalos desde su ficha.") : T("Todavía no hay subagentes."))),
        mins?.length ? h("p.tv-hint.mt-follow", T`Sigue desde la reunión del ${day(mins[0].date)}: cada uno cuenta solo lo nuevo, `
          + T("no se vuelve a proponer lo que descartaste y lo que quedó sin decidir aparece en Propuestas.")) : null,
        h("p.tv-hint", T("En la reunión solo hablan: no usan herramientas, no tocan archivos y no crean tareas. ")
          + T("Las voces suenan en este dispositivo; si tenés la voz apagada, la leés. Al terminar queda una minuta.")),
        this._mtMinutes(st.project, mins),
      ],
      bar: this.btn(this._mtBusy ? T("Juntando al equipo…") : T("Empezar la reunión"), "tv-btn--primary", () => {
        if (this._mtBusy || !n) return;
        this._mtBusy = true;
        this._mtStarting = true;
        this._mtPlayer.stop();
        this._mt.muted = false;                  // lo silenciado era la reunión anterior
        this._mtPlayer.setMuted(false);
        this.d.send({ type: "meeting_start", project: st.project, agents: [...st.agents] });
        this.render();
      }, { disabled: this._mtBusy || !n }),
    };
  };

  /** Reuniones anteriores del tema elegido: fecha, cómo quedaron las propuestas y la minuta. */
  P._mtMinutes = function (project, mins) {
    const mt = this._mt;
    if (!mins) return this.section(T("Reuniones anteriores"), skeleton("items", 2));
    if (!mins.length) return this.section(T("Reuniones anteriores"), h("p.tv-hint", T("Es la primera reunión sobre este tema.")));
    const count = (m, st) => (m.proposals || []).filter((p) => p.status === st).length;
    const LABEL = { approved: "✓ aprobada", discarded: T("descartada"), pending: T("sin decidir") };
    const forget = this.btn(this._mtForgetting ? T("Olvidando…") : T("Olvidar las reuniones anteriores"), "tv-btn--sm tv-btn--danger", (e) => {
      const b = e.currentTarget;
      if (!b.classList.contains("is-confirm")) { b.classList.add("is-confirm"); b.textContent = T("¿Seguro? La próxima arranca de cero"); return; }
      this._mtForgetting = true;
      this.d.send({ type: "meeting_forget", project });
      this.render();
    }, { disabled: this._mtForgetting });
    return this.section(T`Reuniones anteriores · ${mins.length}`, h("div.tv-list", mins.map((m) => {
      const open = mt.openMin.has(m.id);
      const sum = [T`${(m.proposals || []).length} propuestas`, count(m, "approved") ? T`${count(m, "approved")} aprobadas` : null,
        count(m, "pending") ? T`${count(m, "pending")} sin decidir` : null].filter(Boolean).join(" · ");
      return h("div.mt-min",
        h("button.mt-min__head", { type: "button", "aria-expanded": String(open), on: { click: () => { open ? mt.openMin.delete(m.id) : mt.openMin.add(m.id); this.render(); } } },
          h("span.mt-min__date", day(m.date, true), m.auto ? h("small.mt-min__auto", T("automática")) : null), h("span.mt-min__sum", sum), h("span.tv-chev", { html: svg("chev") })),
        open ? h("div.mt-min__body",
          (m.lines || []).length ? this.btn(h("span", { html: T`${svg("play")} Escuchar esta reunión` }), "tv-btn--sm tv-btn--primary",
            () => { this._mtPlayer.stop(); this.d.send({ type: "meeting_replay", project: project || "", id: m.id }); }) : null,
          h("p.mt-min__who", (m.participants || []).join(", ")),
          h("div.mt-min__txt", m.summary || T("(sin minuta)")),
          (m.proposals || []).length ? h("ul.mt-min__props", m.proposals.map((p) => h(`li.is-${p.status}`,
            h("b", p.title), ` — ${p.auto ? "✓ aprobada sola" : LABEL[p.status] || p.status}${p.score ? ` · ${String(p.score).replace(".", ",")}` : ""}${p.agent && p.status === "approved" ? ` (${p.agent})` : ""}`))) : null) : null);
    })), forget);
  };

  // ------------------------------------------------------------ en la reunión
  /** La fase que se ve sigue a lo que está sonando (el texto llega antes que la voz). */
  P._mtShownPhase = function (d) {
    const mt = this._mt;
    if (!d.lines.some((l) => !mt.shown.has(l.n))) return d.phase;
    const last = [...d.lines].reverse().find((l) => mt.shown.has(l.n));
    return last ? last.phase : "opening";
  };

  /** Propuestas que ya se escucharon (las de cada uno aparecen cuando las dice en la ronda de ideas). */
  P._mtProps = function (d) {
    const mt = this._mt;
    const said = new Set(d.lines.filter((l) => l.phase === "ideas" && mt.shown.has(l.n)).map((l) => l.agent));
    const all = !d.lines.some((l) => !mt.shown.has(l.n));
    return (d.proposals || []).filter((p) => all || p.carried || said.has(p.by));
  };

  P._mtRoom = function (d) {
    const mt = this._mt;
    const live = RUNNING.has(d.phase);
    const pending = d.lines.some((l) => !mt.shown.has(l.n));
    const phase = this._mtShownPhase(d);
    const props = this._mtProps(d);
    const pend = props.filter((p) => p.status === "pending").length;
    this._mtAutoClose(d, live || pending, props);
    // al terminar (y ya escuchado todo), una sola vez: a las propuestas
    if (!live && !pending && props.length && !mt.autoTab) { mt.autoTab = true; mt.tab = "props"; }
    const tab = mt.tab;
    const seg = h("div.tv-seg.mt-tabs", { role: "tablist" }, [["room", T("Sala")], ["log", T("Transcripción")], ["props", T`Propuestas${props.length ? ` · ${props.length}` : ""}`]]
      .map(([id, label]) => h("button", { type: "button", role: "tab", "aria-selected": String(tab === id), on: { click: () => { mt.tab = id; this.renderTab(); } } }, label)));

    let content;
    // arrancó sola (o en un dispositivo que ya no está) y nadie la escucha: con la voz prendida, suena acá
    if (live && !mt.listening && !mt.muted && this.d.voiceOn() && mt.freeAsked !== d.id) {
      mt.freeAsked = d.id;
      this.d.send({ type: "meeting_listen", if_free: true });
    }
    if (tab === "room") content = [...this._mtGrid(d, phase, live || pending), this._mtSound(d, live, pending)];
    else if (tab === "log") content = this._mtLog(d, live);
    else {
      // las decididas se van de la lista (quedan resumidas abajo); cuando no queda ninguna, la reunión se cierra sola
      const open = props.filter((p) => p.status === "pending");
      const decided = props.filter((p) => p.status !== "pending");
      const ok = decided.filter((p) => p.status === "approved").length;
      content = props.length || (d.dropped || []).length ? [this._mtBalance(d, props),
        open.length && !live && !pending && can("meeting_voice") ? this._mtVoice() : null,
        open.length ? h("div.tv-list", open.map((p, i) => this._mtProposal(p, i + 1)))
          : props.length ? h("p.tv-hint.mt-alldone", T("Decidiste todas las propuestas. Cerrando la reunión…")) : null,
        decided.length ? h("details.tv-more.mt-decided", h("summary", T`Decididas · ${ok} ${ok === 1 ? T("aprobada") : T("aprobadas")}, ${decided.length - ok} ${decided.length - ok === 1 ? T("descartada") : T("descartadas")}`),
          h("div.tv-list", decided.map((p) => this._mtProposal(p)))) : null,
        this._mtDropped(d)]
        : this.empty(live ? T("Todavía no hay propuestas: llegan en la ronda de ideas.") : T("No hubo propuestas en esta reunión."));
    }

    // silenciar no corta: siguen hablando (se ve quién habla y el subtítulo) y se puede volver a activar
    // con la voz de la app apagada, el servidor no manda audio: el botón la prende
    const quiet = mt.muted || !this.d.voiceOn();
    const voiceBtn = !mt.listening && live ? null : this.btn(h("span", { html: quiet ? T`${svg("mute")} Activar voz` : T`${svg("sound")} Silenciar` }), `tv-btn--sm${quiet ? "" : " is-on"}`, () => {
      mt.muted = !quiet;
      if (!mt.muted && !this.d.voiceOn()) this.d.enableVoice();
      this._mtPlayer.setMuted(mt.muted);
      this.d.toast(mt.muted ? T("Silenciados: la reunión sigue, con subtítulos.") : T("Voz activada."), 2000);
      this.render();
    }, { "aria-pressed": String(quiet) });
    const listenBtn = !mt.listening && live ? this.btn(T("Escuchar acá"), "tv-btn--sm tv-btn--primary", () => {
      mt.muted = false;
      this._mtPlayer.setMuted(false);
      this.d.enableVoice();
      this.d.send({ type: "meeting_listen" });
    }) : null;
    // "en curso" = el servidor sigue generando o todavía hay frases por sonar
    const endBtn = !can("meeting_stop") ? null : live || pending
      ? this.btn(h("span", { html: T`${svg("stop")} Cortar` }), "tv-btn--sm tv-btn--danger", () => {
        if (live) this.d.send({ type: "meeting_stop" });
        this._mtPlayer.stop();
        d.lines.forEach((l) => mt.shown.add(l.n));
        mt.speaking = ""; mt.caption = "";
        this.render();
      })
      : this.btn(T("Terminar la reunión"), "tv-btn--sm", () => {
        if (pend && d.phase === "done") this.d.toast(T`${pend} ${pend === 1 ? T("propuesta queda") : T("propuestas quedan")} para la próxima reunión.`, 4000);
        this._mtClose(true);
      });
    return {
      title: d.project ? T`Reunión · ${d.project_name}` : T("Reunión del equipo"),
      sub: `${PHASES[phase] || phase}${live || pending ? T(" · en vivo") : ""}`,
      body: [seg, d.error ? h("p.tv-hint.mt-err", T`Se cortó: ${d.error}`) : null,
        d.finished ? h("p.tv-hint.mt-finished", T("Nadie propuso nada nuevo y no quedan tareas abiertas: el proyecto quedó como terminado. ")
          + T("Si querés seguir, pedile algo nuevo (una tarea o un cambio de rumbo) y se reabre solo.")) : null,
        ...[content].flat()],
      bar: h("div.mt-controls", voiceBtn, listenBtn, endBtn),
    };
  };

  /** Cerrar la reunión (en el servidor y acá). `leave`: volver a la pantalla anterior. */
  P._mtClose = function (leave) {
    const mt = this._mt;
    clearTimeout(this._mtCloseTimer);
    this._mtCloseTimer = 0;
    this._mtPlayer.stop();
    this._mtForm = null;
    mt.tab = "room"; mt.autoTab = false;
    mt.data = null; mt.shown.clear(); mt.speaking = ""; mt.caption = "";
    this._badgeMeeting();
    this.d.send({ type: "meeting_close" });
    if (leave && this.screen.kind === "meeting") this.back();
  };

  /** Reunión terminada (y ya escuchada) en la que se decidieron todas las propuestas: se cierra sola. Espera a
   *  que las aprobadas tengan su tarea creada, para no cortar a mitad de camino. */
  P._mtAutoClose = function (d, going, props) {
    const ready = !going && d.phase === "done" && props.length && can("meeting_close")
      && props.every((p) => p.status === "discarded" || (p.status === "approved" && p.task));
    if (!ready) { if (this._mtCloseTimer) { clearTimeout(this._mtCloseTimer); this._mtCloseTimer = 0; } return; }
    if (this._mtCloseTimer) return;
    this._mtCloseTimer = setTimeout(() => {
      this._mtCloseTimer = 0;
      if (this._mt.data?.id !== d.id) return;
      const ok = props.filter((p) => p.status === "approved").length;
      this.d.toast(ok ? T`Listo: ${ok} ${ok === 1 ? T("tarea creada") : T("tareas creadas")}. Reunión cerrada.` : T("Listo: reunión cerrada."), 3500);
      this._mtClose(true);
    }, 1800);
  };

  /** Sala tipo videollamada: un cuadro por agente; el que habla se ilumina con su voz. */
  P._mtGrid = function (d, phase, live) {
    const mt = this._mt;
    const n = d.people.length;
    const tiles = d.people.map((p) => {
      const prof = this.person(p.id) || { id: p.id, main: p.main };
      const speaking = mt.speaking === p.id;
      const ideas = this._mtProps(d).filter((x) => x.by === p.id).length;
      const tile = h(`div.mt-tile${speaking ? ".is-speaking" : ""}${p.main ? ".is-main" : ""}`, { "data-agent": p.id },
        h("div.mt-tile__av", p.main ? "★" : (p.name[0] || "?").toUpperCase()),
        h("div.mt-tile__name", speaking ? h("span.mt-bars", { "aria-hidden": "true" }, h("i"), h("i"), h("i")) : h("span.mt-tile__mic", { html: svg("mic") }),
          h("span", p.name)),
        ideas ? h("span.mt-tile__tag", `${ideas} ${ideas === 1 ? "idea" : "ideas"}`) : null,
        live && phase === "votes" && !p.main ? h("span.mt-tile__tag.is-vote", "votando") : null);
      if (!p.main) tile.style.setProperty("--h", k.hue(p.id));
      return tile;
    });
    const speaker = d.people.find((p) => p.id === mt.speaking);
    const cap = mt.caption && speaker ? mt.caption : "";
    const status = !live ? (d.phase === "done" ? T("La reunión terminó.") : PHASES[d.phase])
      : phase === "votes" ? T("Están votando las propuestas…") : speaker ? "" : T("Pensando…");
    return [
      h(`div.mt-grid.mt-grid--${Math.min(n, 6)}`, tiles),
      h("div.mt-caption", { "aria-live": "polite" },
        cap ? [h("b", speaker.name), h("span.mt-caption__txt", cap)] : h("span.mt-caption__status", status || " ")),
    ];
  };

  /** Por qué se escucha o no, y cómo arreglarlo: sin esto no se sabe si falló la voz, el navegador o el volumen. */
  P._mtSound = function (d, live, pending) {
    const mt = this._mt, over = !live && !pending;
    const canReplay = over && d.lines.length && (d.summary || d.saved) && mt.heard !== d.id;
    const text = mt.noVoice === d.id ? T("La HMI no pudo generar las voces: revisá que haya una instalada en Más → Voz.")
      : canReplay ? T("Esta reunión se hizo sin voz en este dispositivo.")
        : mt.muted || !this.d.voiceOn() ? T("La voz está apagada: tocá «Activar voz».")
          : live && !mt.listening ? T("Las voces están sonando en otro dispositivo.")
            : live || pending ? T("Las voces suenan en este dispositivo.") : "";
    return h("div.mt-sound", text ? h("p.tv-hint", text) : null, h("div.tv-actions",
      canReplay ? this.btn(h("span", { html: T`${svg("sound")} Escuchar la reunión` }), "tv-btn--sm tv-btn--primary", () => {
        mt.muted = false;
        this._mtPlayer.setMuted(false);
        this.d.enableVoice();
        this.d.send({ type: "meeting_replay", project: d.project || "", id: d.id });
      }) : null,
      this.btn(T("Probar el sonido"), "tv-btn--sm", async () => {
        const r = await testSound();
        this.d.toast(r === "ok" ? T("Sonaron dos tonos. Si no los escuchaste, subí el volumen o fijate si el sonido va a unos auriculares.")
          : r === "blocked" ? T("El navegador tiene frenado el sonido. Tocá de nuevo; si sigue igual, cerrá la app y volvé a abrirla.") : T("Este navegador no puede reproducir sonido."), 6000);
      })));
  };

  P._mtLog = function (d, live) {
    const mt = this._mt;
    const lines = [];
    let lastPhase = "";
    for (const l of d.lines) {
      if (!mt.shown.has(l.n)) continue;
      if (l.phase !== lastPhase) lines.push(h("p.mt-phase", PHASES[l.phase] || l.phase));
      lastPhase = l.phase;
      const prof = this.person(l.agent) || { id: l.agent, main: l.main };
      lines.push(h(`div.mt-line${mt.speaking === l.agent && l.n === Math.max(...mt.shown) ? ".is-speaking" : ""}${l.main ? ".is-main" : ""}`,
        this.avatar(prof, "sm"), h("div.mt-line__txt", h("b", l.name), h("p", l.text))));
    }
    if (live && !d.lines.some((l) => !mt.shown.has(l.n))) lines.push(h("p.mt-wait", d.phase === "votes" ? T("Están votando las propuestas…") : T("Pensando…")));
    const minute = d.summary ? h("details.mt-minute", { open: true }, h("summary", T("Minuta")), h("div", d.summary)) : null;
    return h("div.mt-log", minute, lines.length ? lines : h("p.mt-wait", T("Arrancando…")));
  };

  /** Equilibrio de la reunión: cuántas propuestas de cada tipo (funcionalidad, calidad, seguridad). */
  P._mtBalance = function (d, props) {
    const own = props.filter((p) => !p.carried);
    const n = (kind) => own.filter((p) => (p.kind || "feature") === kind).length;
    const chip = (kind, label) => h(`span.mt-kind.mt-kind--${kind}`, `${n(kind)} ${label}`);
    return h("div.mt-balance",
      h("div.mt-balance__row", chip("feature", n("feature") === 1 ? T("funcionalidad") : T("funcionalidades")),
        chip("quality", T("de calidad")), chip("security", T("de seguridad"))),
      d.project && d.priorities === false ? h("p.tv-hint.mt-balance__warn",
        T`Este proyecto no tiene prioridades en su rumbo: contáselas a ${k.mainName()} y las ideas van a apuntar mejor.`) : null);
  };

  /** Propuestas que quedaron fuera por el equilibrio (una revisión de más, o sin código nuevo que revisar). */
  P._mtDropped = function (d) {
    const list = d.dropped || [];
    if (!list.length) return null;
    return h("details.tv-more.mt-dropped", h("summary", T`Quedaron fuera por el equilibrio · ${list.length}`),
      h("ul.mt-objs", list.map((x) => h("li", h("b", x.title), T` — de ${x.by_name}: ${x.why}.`))));
  };

  /** Decidir con la voz: «aprobá la uno y la tres, descartá la dos». */
  P._mtVoice = function () {
    const mt = this._mt;
    const busy = mt.voice;
    return h("div.mt-voice",
      this.btn(h("span", { html: `${svg("mic")} ${busy === "listening" ? T("Listo, decidí") : busy === "thinking" ? T("Entendiendo…") : T("Decidir con la voz")}` }),
        busy === "listening" ? "tv-btn--danger" : "tv-btn--add", async () => {
          if (busy === "thinking") return;
          if (busy === "listening") {
            const rec = await this.d.dictation?.stop();
            mt.voice = rec && rec.duration >= 0.6 ? "thinking" : null;
            if (rec && rec.duration >= 0.6) this.d.send({ type: "meeting_voice", data: rec.data, mime: rec.mime });
            this.render();
            return;
          }
          try { await this.d.dictation.start(); } catch { return this.d.toast(T("No pude abrir el micrófono.")); }
          mt.voice = "listening"; mt.voiceSince = Date.now();
          this.render();
        }),
      voiceStatus(busy, { level: this.d.dictation?.level, since: mt.voiceSince, thinking: T("Entendiendo qué decidiste…") }),
      h("p.tv-hint", T("Por ejemplo: «aprobá la uno y la tres, descartá la dos».")));
  };

  P._mtProposal = function (p, num = 0) {
    const mt = this._mt;
    const open = mt.open.has(p.n);
    const to = this.person(p.agent);
    const score = p.votes?.length ? p.score.toFixed(1) : "–";
    const stars = h("span.mt-stars", { "aria-hidden": "true" }, h("i", { style: `width:${(p.score / 5) * 100}%` }));
    const head = h("button.mt-prop__head", { type: "button", "aria-expanded": String(open), on: { click: () => { open ? mt.open.delete(p.n) : mt.open.add(p.n); this.render(); } } },
      num ? h("span.mt-num", String(num)) : null,
      h("span.mt-score", h("b", score), stars),
      h("span.mt-prop__main", p.carried ? h("span.mt-prop__from", T`De la reunión del ${day(p.from_date)}`) : null,
        h("span.mt-prop__tags", p.kind ? h(`span.mt-kind.mt-kind--${p.kind}`, KIND_LABEL[p.kind] || p.kind) : null,
          p.similar ? h("span.mt-kind.mt-kind--dup", { title: T`Parecida a «${p.similar.title}» (${p.similar.where})` }, T("parecida")) : null),
        h("span.mt-prop__title", p.title),
        h("span.mt-prop__meta", T`Propone ${p.by_name} · la haría ${to ? k.display(to) : p.agent}${p.votes?.length ? T` · ${p.votes.length} votos` : ""}`
          + `${p.objections?.length ? ` · ${p.objections.length} ${p.objections.length === 1 ? T("reparo") : T("reparos")}` : ""}`)),
      h("span.tv-chev", { html: svg("chev") }));
    const detail = open ? h("div.mt-prop__body",
      p.serves ? h("p.mt-prop__serves", h("b", T("Sirve a: ")), p.serves) : null,
      p.similar ? h("p.mt-prop__dup", h("b", T("Parecida a: ")), `«${p.similar.title}» (${p.similar.where})`) : null,
      h("p", p.body),
      p.objections?.length ? h("ul.mt-objs", p.objections.map((o) => h("li", h("b", T`Reparo de ${o.name}`), ` — ${o.why}`))) : null,
      p.votes?.length ? h("ul.mt-votes", p.votes.map((v) => h("li", h("b", `${v.name} · ${v.score}`), v.why ? ` — ${v.why}` : ""))) : null) : null;
    let foot;
    if (p.status === "approved") {
      foot = h("div.mt-prop__done", p.task ? T("✓ Tarea creada") : T("✓ Aprobada · creando la tarea…"),
        p.task ? this.btn(T("Ver tarea"), "tv-btn--sm", () => this.push({ kind: "task", id: p.task })) : null);
    } else if (p.status === "discarded") {
      foot = h("div.mt-prop__done.is-off", T("Descartada"));
    } else {
      const who = h("select.tv-input.mt-prop__who", { "aria-label": T("Quién la hace") },
        this.subagents.filter((s) => !mt.data?.project || this.crew(mt.data.project).includes(s.id))
          .map((s) => h("option", { value: s.id, selected: s.id === p.agent }, k.display(s))));
      // se marca al tocar; el servidor confirma (o la devuelve a «sin decidir» si no pudo crear la tarea)
      const decide = (action) => {
        Object.assign(p, action === "approve" ? { status: "approved", task: null, agent: who.value } : { status: "discarded" });
        this.d.send({ type: "meeting_proposal", n: p.n, action, ...(action === "approve" ? { edit: { agent: who.value } } : {}) });
        this.render();
      };
      foot = !can("meeting_proposal") ? h("div.mt-prop__done.is-off", T("Sin decidir (lo decide un Líder)")) : h("div.mt-prop__acts", who,
        this.btn(T("Aprobar"), "tv-btn--sm tv-btn--add", () => decide("approve")),
        this.btn(T("Descartar"), "tv-btn--sm", () => decide("discard")));
    }
    return h(`div.mt-prop.is-${p.status}`, head, detail, foot);
  };
}

/* ============================================================
   AJUSTES DEL PROYECTO: rumbo y reuniones automáticas
   ============================================================ */
const RUMBO = [
  ["objetivo", T("Objetivo"), T("Qué es y para quién. Es lo que escribiste al crear el proyecto.")],
  ["prioridades", T("Prioridades ahora"), T("En qué conviene avanzar. Ej.: que cargue rápido en el celular; agregar ciudades.")],
  ["fuera", T("Fuera de alcance"), T("Qué NO hacer. Ej.: nada de funciones nuevas sin pedirlas; sin dependencias pesadas.")],
  ["terminado", T("Terminado cuando"), T("Cómo sería «listo». Ej.: 5 ciudades y funciona sin internet.")],
];
const DAYS = ["L", "M", "X", "J", "V", "S", "D"];

export function installProjectAuto(TeamView, k) {
  const { h, svg } = k;
  const P = TeamView.prototype;

  /** Respuestas: project_rumbo (borrador / guardado / error) y meeting_schedule. */
  P.onProjectAuto = function (m) {
    if (m.type === "meeting_schedule_draft") {
      const tl = (this._amTell ??= new Map()).get(m.slug) || {};
      if (m.heard != null) { tl.text = m.heard; tl.heard = m.heard; }
      if (m.error) { tl.busy = null; this.d.toast(m.error, 5000); }
      if (m.draft) {
        tl.busy = null; tl.open = false;
        (this._schedDraft ??= new Map()).set(m.slug, { ...m.draft });
        this.d.toast(T("Revisá los días y horarios y guardá."), 4000);
      }
      this._amTell.set(m.slug, tl);
      if (this.screen.kind === "project") this._soft();
      return;
    }
    if (m.type === "meeting_schedule") {
      (this._sched ??= new Map()).set(m.slug, { ...m.schedule, busy: m.busy, scores: m.scores, at: Date.now() });
      const d = this._schedDraft?.get(m.slug);
      if (d?.saving) this._schedDraft.delete(m.slug);
    } else if (m.type === "project_rumbo") {
      const st = (this._rb ??= new Map()).get(m.slug) || {};
      if (m.heard != null) { st.tell = m.heard; st.heard = m.heard; }
      if (m.error) { st.busy = null; st.heard = ""; this.d.toast(m.error, 5000); }
      if (m.draft) { st.busy = null; st.fields = { ...m.draft }; st.telling = false; this.d.toast(T("Revisá el rumbo y guardalo."), 4000); }
      if (m.saved) { this._rb.delete(m.slug); this.d.toast(T("Rumbo guardado."), 2500); this._soft(); return; }
      this._rb.set(m.slug, st);
    }
    if (this.screen.kind === "project") this._soft();
  };

  // ------------------------------------------------------------ rumbo
  P.rumboSection = function (slug, p) {
    const saved = p.rumbo || {};
    const st = (this._rb ??= new Map()).get(slug) || {};
    const fields = st.fields || saved;
    const set = (patch) => { this._rb.set(slug, { ...st, ...patch }); };
    const changed = RUMBO.some(([key]) => (fields[key] || "") !== (saved[key] || ""));
    const inputs = RUMBO.map(([key, label, hint]) => h("label.tv-field",
      h("span.tv-field__label", label),
      h("textarea.tv-input.rb-input", { rows: key === "objetivo" ? 3 : 2, value: fields[key] || "", placeholder: hint,
        on: { input: (e) => { set({ fields: { ...fields, [key]: e.target.value } }); fields[key] = e.target.value; k.grow(e.target); this._rbDirty(slug); } } })));
    const tell = st.telling ? h("div.rb-tell",
      h("p.tv-hint", T("Contale con tus palabras hacia dónde querés llevar el proyecto, qué no querés y cuándo estaría listo. Lo ordena en las cuatro partes y vos lo revisás antes de guardar.")),
      h("textarea.tv-input", { rows: 3, value: st.tell || "", placeholder: T("Quiero que…"), on: { input: (e) => { st.tell = e.target.value; set({ tell: e.target.value }); k.grow(e.target); } } }),
      voiceStatus(st.busy, { level: this.d.dictation?.level, since: st.since, heard: st.heard,
        thinking: st.dictated ? T("Procesando lo que dijiste…") : T`${k.mainName()} lo está ordenando…` }),
      h("div.tv-actions",
        this.btn(h("span", { html: `${svg("mic")} ${st.busy === "listening" ? T("Terminar de hablar") : T("Dictar")}` }), st.busy === "listening" ? "tv-btn--danger" : "", () => this._rbDictate(slug), { disabled: st.busy === "thinking" }),
        this.btn(st.busy === "thinking" ? T("Ordenando…") : T("Ordenarlo"), "tv-btn--primary", () => {
          if (!(st.tell || "").trim()) return this.d.toast(T("Escribí o dictá hacia dónde querés llevarlo."));
          set({ busy: "thinking", dictated: false, heard: "" });
          this.d.send({ type: "rumbo_draft", slug, text: st.tell });
          this.render();
        }, { disabled: !!st.busy }),
        this.btn(T("Cancelar"), "", () => {
          if (st.busy === "listening") this.d.dictation?.stop();          // que no quede el micrófono abierto
          set({ telling: false, busy: null }); this.render();
        }))) : null;
    const hist = (p.rumbo_history || []);
    const histBox = hist.length ? h("details.am-log.rb-hist", h("summary", T`Cómo fue cambiando · ${hist.length}`),
      h("ul.am-hist", hist.map((x) => h("li",
        h("button.rb-hist__row", { type: "button", on: { click: () => this.push({ kind: "diff", id: slug, hash: x.hash }) } },
          h("time", shortDay(x.ts)), " ", x.motivo || (x.subject === "Rumbo del proyecto" ? T("Cambio de rumbo") : x.subject === "Proyecto creado" ? T("Se creó el proyecto") : x.subject)))))) : null;
    return this.section(T("Rumbo"),
      h("p.tv-hint", T("Hacia dónde va el proyecto. Lo leen los agentes en cada tarea y en cada reunión: proponen en esa dirección y nunca algo de «Fuera de alcance». Se guarda en el AGENTS.md del proyecto, que ellos no pueden tocar.")),
      ...inputs,
      changed && saved.objetivo ? h("label.tv-field", h("span.tv-field__label", T("¿Por qué cambia? (opcional, queda en la historia)")),
        h("input.tv-input", { type: "text", value: st.motivo || "", maxLength: 400, placeholder: T("Ej.: ahora también es para pescadores"),
          on: { input: (e) => { st.motivo = e.target.value; this._rb.set(slug, { ...st, fields }); } } })) : null,
      h("div.tv-actions.rb-actions",
        !st.telling ? this.btn(h("span", { html: T`${svg("chat")} Contáselo a ${k.mainName()}` }), "", () => { set({ telling: true }); this.render(); }) : null,
        changed ? this.btn(T("Guardar rumbo"), "tv-btn--primary", () => this.d.send({ type: "project_rumbo_set", slug, rumbo: fields, motivo: st.motivo || "" })) : null,
        changed ? this.btn(T("Descartar"), "", () => { this._rb.delete(slug); this.render(); }) : null),
      tell, histBox);
  };

  /** Escribir en el rumbo no redibuja (perdería el foco): solo muestra los botones de guardar la primera vez. */
  P._rbDirty = function (slug) {
    if (this.body.querySelector(".rb-actions .tv-btn--primary")) return;
    const st = this._rb.get(slug) || {};
    this._rb.set(slug, st);
    clearTimeout(this._rbT);
    this._rbT = setTimeout(() => {
      const a = document.activeElement;
      const idx = [...this.body.querySelectorAll(".rb-input")].indexOf(a);
      const pos = a?.selectionStart;
      this.render();
      const n = this.body.querySelectorAll(".rb-input")[idx];
      if (n) { n.focus(); if (pos != null) n.setSelectionRange(pos, pos); }
    }, 400);
  };

  P._rbDictate = async function (slug) {
    const st = this._rb.get(slug) || {};
    if (st.busy === "listening") {
      const rec = await this.d.dictation?.stop();
      if (!rec || rec.duration < 0.6) { st.busy = null; this.d.toast(T("Muy corto: hablá un poco más.")); return this.render(); }
      Object.assign(st, { busy: "thinking", dictated: true, heard: "" });
      this.render();
      this.d.send({ type: "rumbo_draft", slug, data: rec.data, mime: rec.mime });
      return;
    }
    if (st.busy) return;
    try { await this.d.dictation.start(); }
    catch (e) { return this.d.toast(e?.name === "NotAllowedError" ? T("Permiso de micrófono denegado.") : T("No pude abrir el micrófono.")); }
    Object.assign(st, { busy: "listening", since: Date.now(), heard: "" });
    this._rb.set(slug, st);
    this.render();
  };

  P._amDictate = async function (slug) {
    const tl = (this._amTell ??= new Map()).get(slug) || {};
    if (tl.busy === "listening") {
      const rec = await this.d.dictation?.stop();
      if (!rec || rec.duration < 0.6) { tl.busy = null; this.d.toast(T("Muy corto: hablá un poco más.")); return this.render(); }
      Object.assign(tl, { busy: "thinking", dictated: true, heard: "" });
      this.render();
      this.d.send({ type: "meeting_schedule_draft", slug, data: rec.data, mime: rec.mime });
      return;
    }
    if (tl.busy) return;
    try { await this.d.dictation.start(); }
    catch (e) { return this.d.toast(e?.name === "NotAllowedError" ? T("Permiso de micrófono denegado.") : T("No pude abrir el micrófono.")); }
    Object.assign(tl, { busy: "listening", since: Date.now(), heard: "" });
    this._amTell.set(slug, tl);
    this.render();
  };

  // ------------------------------------------------------------ reuniones automáticas
  P.autoMeetSection = function (slug, p) {
    const all = (this._sched ??= new Map());
    const cur = all.get(slug);
    if (cur && Date.now() - cur.at > 20000 && Date.now() - (this._schedAskedAt || 0) > 20000) {
      this._schedAskedAt = Date.now();
      this.d.send({ type: "meeting_schedule", slug });            // estado fresco (próxima, esperando, reposo)
    }
    if (!cur) {
      if (this._schedAsked !== slug) { this._schedAsked = slug; this.d.send({ type: "meeting_schedule", slug }); }
      return this.section(T("Reuniones automáticas"), skeleton("items", 2));
    }
    const drafts = (this._schedDraft ??= new Map());
    const d = drafts.get(slug) || { enabled: cur.enabled, mode: cur.mode || "horario", times: [...cur.times], days: [...cur.days], top: cur.top, min_score: cur.min_score };
    const put = (patch) => { drafts.set(slug, { ...d, ...patch }); this.render(); };
    const changed = ["enabled", "mode", "top", "min_score"].some((x) => d[x] !== (cur[x] ?? (x === "mode" ? "horario" : undefined)))
      || d.times.join() !== cur.times.join() || d.days.join() !== cur.days.join();
    const free = d.mode === "libre", scores = cur.scores || [], score = (v) => Number(v).toLocaleString(LOCALE, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const save = () => { drafts.set(slug, { ...d, saving: true }); this.d.send({ type: "meeting_schedule_set", slug, config: d }); this.render(); };
    const r = p?.rumbo || {};
    const ready = !!(r.fuera || r.terminado) || cur.enabled;
    const toggle = h("label.tv-check.am-switch", h("input", { type: "checkbox", checked: d.enabled, disabled: !ready, on: { change: (e) => put({ enabled: e.target.checked }) } }),
      T(" Hacer reuniones automáticas"));
    const needs = !ready ? h("p.tv-hint.am-needs", T("Para prenderlas, completá arriba en el rumbo «Fuera de alcance» o «Terminado cuando». ")
      + T("Sin eso, el equipo no sabe qué no hacer ni cuándo parar, y propone cualquier cosa.")) : null;
    // Hora y minutos en dos listas y un botón: el selector nativo de hora se cerraba cuando la pantalla se
    // refrescaba sola (cada pocos segundos, con el equipo trabajando) y agregaba horas a medio elegir.
    // Lo elegido vive afuera de la pantalla, así un refresco no lo pierde; elegir no redibuja nada.
    const pick = ((this._amPick ??= new Map()).get(slug)) || { h: "09", m: "00" };
    this._amPick.set(slug, pick);
    const two = (n) => String(n).padStart(2, "0");
    const times = h("div.am-times",
      d.times.map((t) => h("span.am-chip", t, h("button", { type: "button", "aria-label": T`Quitar ${t}`, html: svg("close"), on: { click: () => put({ times: d.times.filter((x) => x !== t) }) } }))),
      h("div.am-pick",
        h("select.tv-input.tv-input--sm", { "aria-label": T("Hora"), on: { change: (e) => { pick.h = e.target.value; } } },
          Array.from({ length: 24 }, (_, i) => h("option", { value: two(i), selected: pick.h === two(i) }, two(i)))),
        h("span.am-pick__sep", ":"),
        h("select.tv-input.tv-input--sm", { "aria-label": T("Minutos"), on: { change: (e) => { pick.m = e.target.value; } } },
          ["00", "15", "30", "45"].map((v) => h("option", { value: v, selected: pick.m === v }, v))),
        this.btn(h("span", { html: T`${svg("plus")} Agregar` }), "tv-btn--sm", () => {
          const v = `${pick.h}:${pick.m}`;
          if (d.times.includes(v)) return this.d.toast(T`Ya está ${v}.`);
          put({ times: [...d.times, v].sort() });
        })));
    const modes = h("div.tv-filter.am-mode",
      [["horario", T("En horarios fijos")], ["libre", T("Cuando no haya trabajo")]].map(([v, label]) =>
        h("button.tv-fchip", { type: "button", "aria-pressed": String(d.mode === v),
          on: { click: () => put({ mode: v, top: v === "libre" && !d.top ? 1 : d.top }) } }, label)));
    // Contáselo al agente principal: "de lunes a viernes a las 9 y a las 15" → días y horarios para revisar
    const tellAll = (this._amTell ??= new Map());
    const tl = tellAll.get(slug) || {};
    const setT = (patch) => { tellAll.set(slug, { ...tl, ...patch }); };
    const tell = tl.open ? h("div.rb-tell",
      h("p.tv-hint", T("Decilo como te salga: «de lunes a viernes a las 9 y a las 3 de la tarde», «solo los martes a las 10». Lo ordena y lo revisás antes de guardar.")),
      h("textarea.tv-input", { rows: 2, value: tl.text || "", placeholder: T("Quiero reuniones…"), on: { input: (e) => { tl.text = e.target.value; setT({ text: e.target.value }); k.grow(e.target); } } }),
      voiceStatus(tl.busy, { level: this.d.dictation?.level, since: tl.since, heard: tl.heard,
        thinking: tl.dictated ? T("Procesando lo que dijiste…") : T("Ordenando los días y horarios…") }),
      h("div.tv-actions",
        this.btn(h("span", { html: `${svg("mic")} ${tl.busy === "listening" ? T("Terminar de hablar") : T("Dictar")}` }), tl.busy === "listening" ? "tv-btn--danger" : "", () => this._amDictate(slug), { disabled: tl.busy === "thinking" }),
        this.btn(tl.busy === "thinking" ? T("Ordenando…") : T("Ordenarlo"), "tv-btn--primary", () => {
          if (!(tl.text || "").trim()) return this.d.toast(T("Escribí o dictá qué días y a qué hora."));
          setT({ busy: "thinking" });
          this.d.send({ type: "meeting_schedule_draft", slug, text: tl.text });
          this.render();
        }, { disabled: !!tl.busy }),
        this.btn(T("Cancelar"), "", () => {
          if (tl.busy === "listening") this.d.dictation?.stop();
          setT({ open: false, busy: null }); this.render();
        }))) : null;
    const days = h("div.tv-filter.am-days", DAYS.map((label, i) => h("button.tv-fchip", { type: "button", "aria-pressed": String(d.days.includes(i)),
      on: { click: () => put({ days: d.days.includes(i) ? d.days.filter((x) => x !== i) : [...d.days, i].sort() }) } }, label)));
    const num = (label, key, opts) => h("label.tv-field.am-num", h("span.tv-field__label", label),
      h("select.tv-input", { on: { change: (e) => put({ [key]: Number(e.target.value) }) } }, opts.map(([v, t]) => h("option", { value: v, selected: d[key] === v }, t))));
    const freeNow = (cur.mode || "horario") === "libre";
    const state = !cur.enabled ? T("Apagadas.")
      : p?.finished ? T("Proyecto terminado: no hay más reuniones. Se reabre con una tarea nueva o un cambio de rumbo.")
      : cur.state === "resting" ? (freeNow ? T("En reposo: la última reunión no dejó tareas nuevas (las propuestas esperan tu decisión). Se despierta sola cuando algo cambie.")
        : T("En reposo: dos reuniones seguidas sin nada nuevo. Se despierta sola cuando algo cambie (una tarea, un commit, una decisión tuya)."))
      : freeNow ? (cur.waiting ? `${cur.waiting[0].toUpperCase()}${cur.waiting.slice(1)}.` : T("Se reúnen apenas el proyecto se quede sin tareas para hacer."))
        : cur.pending ? T`Le toca la de las ${cur.pending.slice(-5)}: ${cur.waiting || cur.busy || T("arrancando")}.`
          : cur.next ? T`Próxima: ${nextText(cur.next)}.${cur.busy ? T` Si a esa hora el equipo sigue ocupado (${cur.busy.replace(/^esperando que /, "")}), espera.` : ""}` : T("Sin horarios.");
    const hist = (cur.history || []).length ? h("ul.am-hist", cur.history.map((x) => h(`li.is-${x.kind}`, h("time", shortDay(x.ts)), " ", x.text))) : null;
    return this.section(T("Reuniones automáticas"),
      h("p.tv-hint", T("El equipo se reúne solo, sin voz ni pantalla. Queda la minuta, y las mejores propuestas se convierten en tareas. ")
        + T("Si una reunión no propone nada nuevo, el proyecto queda terminado y no hay más reuniones. "),
        this.helpLink("guia", "", T("Reuniones automáticas"), T("¿Cómo funcionan?"))),
      toggle, needs,
      !tl.open ? this.btn(h("span", { html: T`${svg("chat")} Contáselo a ${k.mainName()}` }), "am-tellbtn", () => { setT({ open: true }); this.render(); }) : tell,
      h("p.am-state" + (cur.enabled && cur.state === "resting" ? ".is-rest" : cur.enabled ? ".is-on" : ""), state),
      d.enabled ? [
        h("div.tv-field", h("span.tv-field__label", T("Cuándo")), modes),
        free ? h("p.tv-hint", T("Apenas el proyecto se queda sin tareas para hacer (y nadie del equipo está trabajando), se reúnen, votan, ")
          + T("las mejores pasan a ser tareas y trabajan. Así hasta terminar el proyecto. Las tareas bloqueadas te esperan a vos y no cuentan."))
          : [h("div.tv-field", h("span.tv-field__label", T("Horarios de inicio")), times,
              h("p.tv-hint", T("La reunión empieza a esa hora, o apenas el equipo termine lo que está haciendo, y termina sola: no tiene hora de fin."))),
            h("div.tv-field", h("span.tv-field__label", T("Días")), days)],
        h("div.am-nums",
          num(T("Aprobar solas"), "top", [[0, T("Ninguna")], [1, T("La mejor")], [2, T("Las 2 mejores")], [3, T("Las 3 mejores")], [4, T("Las 4 mejores")], [5, T("Las 5 mejores")]]
            .filter(([v]) => !free || v > 0)),
          h("label.tv-field.am-num", h("span.tv-field__label", T("Con puntaje desde (1 a 5)")),
            h("input.tv-input", { type: "text", inputmode: "decimal", autocomplete: "off", maxLength: 4, value: score(d.min_score), on: { change: (e) => {
              const v = Number.parseFloat(e.target.value.replace(",", "."));
              put({ min_score: Number.isFinite(v) ? Math.round(Math.min(5, Math.max(1, v)) * 10) / 10 : d.min_score });
            } } }))),
        scores.length ? h("p.tv-hint", T`En las últimas reuniones hubo ${scores.length} propuestas: ${scores.filter((x) => x >= d.min_score).length} llegan a ${score(d.min_score)}.`) : null,
        d.min_score < 3 ? h("p.tv-hint", T("Por debajo de 3 entran ideas que el propio equipo ve flojas o que no urgen. Las que se parecen a otra te siguen esperando a vos.")) : null,
        h("p.tv-hint", T("Sin tope por día. Las propuestas que no se aprueban solas quedan para que las decidas vos.")),
      ] : null,
      changed ? h("div.tv-actions", this.btn(d.saving ? T("Guardando…") : T("Guardar"), "tv-btn--primary", save, { disabled: !!d.saving }),
        this.btn(T("Descartar"), "", () => { drafts.delete(slug); this.render(); })) : null,
      hist ? h("details.am-log", h("summary", T("Últimas reuniones automáticas")), hist) : null);
  };
}

function nextText(slot) {
  const [date, time] = slot.split(" ");
  const d = new Date(`${date}T${time}:00`);
  const today = new Date();
  const tomorrow = new Date(Date.now() + 86400000);
  const same = (a, b) => a.toDateString() === b.toDateString();
  return same(d, today) ? T`hoy a las ${time}` : same(d, tomorrow) ? T`mañana a las ${time}`
    : T`${d.toLocaleDateString(LOCALE, { weekday: "long" })} a las ${time}`;
}

function shortDay(ts) {
  const d = new Date(ts * 1000);
  return d.toDateString() === new Date().toDateString() ? T("hoy") : d.toLocaleDateString(LOCALE, { weekday: "short", day: "numeric" });
}
