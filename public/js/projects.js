/* ============================================================
   PROYECTOS — la lista, el proyecto nuevo y la importación
   · La lista: Activos · Archivados · Importar, con buscador; primero los que se mueven o esperan una decisión.
   · Proyecto nuevo, en dos momentos como la tarea nueva: contarlo y revisar la ficha (hmi/project_draft.py).
   · Importar (hmi/project_import.py): de dónde, cuál y confirmar. Cada paso es una pantalla, así «volver» vuelve uno.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const STEPS = [["bring", T("Traer el código")], ["prepare", T("Preparar la copia")], ["team", T("Poner al equipo en marcha")]];
const LANGS = [["", T("El que mejor le quede")], ["python", "Python"], ["c", "C"], ["cpp", "C++"], ["typescript", "TypeScript"], ["bash", "Bash"], ["node", "JavaScript (Node)"], ["go", "Go", 68], ["rust", "Rust", 122], ["java", "Java", 135], ["csharp", "C# (.NET)", 232],
  ["php", "PHP"], ["ruby", "Ruby"], ["lua", "Lua"], ["perl", "Perl"]];
const REPO = '<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="6" cy="5" r="2.2"/><circle cx="6" cy="19" r="2.2"/><circle cx="18" cy="8" r="2.2"/><path d="M6 7.2v9.6M18 10.2c0 4-6 3.6-10.6 6.8"/></svg>';

const weight = (n) => (n < 1048576 ? T`${Math.max(1, Math.round(n / 1024))} KB` : n < 1073741824 ? T`${Math.round(n / 1048576)} MB` : T`${(n / 1073741824).toLocaleString(LOCALE, { maximumFractionDigits: 1 })} GB`);

export function installProjects(TeamView, k) {
  const { h, svg, display, ago, mainName, field, grow, projectKinds, kindOf, needsYou } = k;
  const P = TeamView.prototype;

  // ------------------------------------------------------------ la lista
  P.vProjects = function () {
    if (!this.data) return { title: T("Proyectos"), body: skeleton("tabs", 1, "cards", 5) };
    const all = this.data.projects || [], archived = all.filter((p) => p.archived), active = all.filter((p) => !p.archived);
    const canImport = can("import_clone"), casa = this._cs();
    let tab = this.projTab || "active";
    if (!["active", "archived", can("casa") ? "inuse" : "", canImport ? "import" : ""].includes(tab)) tab = "active";
    const pick = (id) => () => { this.projTab = id; this.render(); };
    const head = { title: T("Proyectos") };
    if (tab !== "inuse") this._csTabAt = null;                    // al volver, se pregunta de nuevo
    if (tab === "import") return { ...head, title: T("Importar un proyecto"), body: [h("button.tv-link.pj-back", { type: "button", on: { click: pick("active") } }, h("span", { html: svg("back") }), T("Proyectos")), ...this.importStart()], action: this.helpBtn("equipo", "7-importar-un-proyecto-que-ya-existe") };
    if (tab === "inuse" && this._csTabAt !== tab) { this._csTabAt = tab; this._cs(true); }
    const app = (p) => { const a = this._csApp(p.slug); return a?.versions.length ? a : null; };

    const stats = new Map(all.map((p) => [p.slug, { ...this.projectStats(p.slug), wait: this.projectTasks(p.slug).filter(needsYou).length }]));
    const rank = (p) => { const s = stats.get(p.slug); return s.wait ? 0 : s.working ? 1 : 2; };
    const byMove = (list) => [...list].sort((a, b) => rank(a) - rank(b) || (b.updated || 0) - (a.updated || 0));
    const row = (p) => {
      const st = stats.get(p.slug);
      const a = app(p), up = a && a.state !== "apagada";
      const meta = [st.active ? `${st.active} ${st.active === 1 ? T("activa") : T("activas")}` : null, st.done ? `${st.done} ${st.done === 1 ? T("hecha") : T("hechas")}` : null, ago(p.updated)].filter(Boolean).join(" · ");
      return h(`div.tv-prj${st.working ? ".is-working" : ""}`,
        h("button.tv-prj__tap", { type: "button", on: { click: () => { this.projectTab.delete(p.slug); this.push({ kind: "project", id: p.slug }); } } },
          h("span.tv-prj__top", h("span.tv-prj__name", p.name),
            p.remote ? h("span.tv-prj__git", { title: T("Tiene repositorio remoto"), html: svg("upload") }) : null),
          p.description ? h("span.tv-prj__desc", p.description) : null,
          h("span.tv-prj__meta",
            st.wait ? h("span.tv-chip.tv-chip--wait", st.wait === 1 ? T("1 espera tu decisión") : T`${st.wait} esperan tu decisión`)
              : st.working ? h("span.tv-chip.tv-chip--run", T("trabajando"))
              : p.finished ? h("span.tv-chip.tv-chip--done", T("terminado")) : null,
            a ? h(`span.tv-prj__use${up ? "" : ".is-off"}`, up ? T("En uso") : T("En uso, apagada")) : null, h("span", meta))),
        a ? this.btn(up ? T("Abrir") : T("Prender"), "tv-btn--sm.tv-prj__open", () => (up ? this._csOpen(p.slug) : this._csDo(p.slug, "on")), { "aria-label": up ? T`Abrir ${p.name}` : T`Prender ${p.name}`, disabled: !!a.job?.step, ...(up ? {} : { needs: "casa_do" }) }) : null);
    };
    // el buscador filtra mientras se escribe, sin redibujar la pantalla. Vale para todos los filtros, y cada uno dice cuántos encontró
    const list = h("div"), chips = h("div.tv-filter.prj-filter", { role: "group", "aria-label": T("Qué proyectos ver") });
    const ideas = tab === "active" ? this.ideasLink() : null;
    const groups = { active, inuse: all.filter(app), archived };
    const fill = () => {
      const words = this._fold(this.projFind || "").split(/\s+/).filter(Boolean);
      const hit = (p) => { const t = this._fold(`${p.name} ${p.slug} ${p.description || ""}`); return words.every((w) => t.includes(w)); };
      const found = Object.fromEntries(Object.entries(groups).map(([id, ps]) => [id, byMove(ps.filter(hit))])), here = found[tab];
      const named = (p) => this._fold(p.name).includes(words[0] || "");
      if (words.length) here.sort((x, y) => named(y) - named(x));                 // primero los que lo tienen en el nombre
      chips.replaceChildren(...[["active", T("Todos")], can("casa") ? ["inuse", T("En uso")] : null, archived.length || tab === "archived" ? ["archived", T("Archivados")] : null].filter(Boolean)
        .map(([id, label]) => h("button.tv-fchip", { type: "button", "aria-pressed": String(tab === id), on: { click: pick(id) } }, label, h("b", id === "inuse" && !casa ? "" : String(found[id].length)))));
      if (ideas) ideas.hidden = !!words.length;
      const other = words.length ? ["active", "inuse", "archived"].find((id) => id !== tab && found[id].length) : null;
      list.replaceChildren(here.length ? h("div.tv-list.tv-prjs", here.map(row))
        : words.length ? this.empty(T`Ningún proyecto coincide con «${this.projFind.trim()}».`, other ? this.btn(other === "archived" ? T("Ver en Archivados") : T("Ver en Todos"), "tv-btn--sm", pick(other === "inuse" ? "active" : other)) : null)
          : tab === "inuse" ? "" : this.empty(tab === "archived" ? T("No hay proyectos archivados. Se archivan desde Ajustes de cada proyecto.") : T("Todos los proyectos están archivados.")));
    };
    const find = h("input.tv-input.tv-find", { type: "search", "data-keep": "projects", value: this.projFind || "", placeholder: T("Buscar un proyecto…"), "aria-label": T("Buscar un proyecto…"), autocomplete: "off", enterkeyhint: "search",
      on: { input: (e) => { this.projFind = e.target.value; fill(); }, keydown: (e) => { if (e.key === "Enter") e.target.blur(); } } });
    if (all.length) fill();
    return {
      ...head,
      action: canImport ? h("button.tv-icon", { type: "button", "aria-label": T("Importar un proyecto que ya tenés"), title: T("Importar un proyecto que ya tenés"), html: svg("download"), on: { click: pick("import") } }) : null,
      body: [all.length ? h("div.prj-top", find, chips) : null, tab === "inuse" ? null : ideas, this.meetingCard(),
        all.length ? tab === "inuse" ? this.inUseTab(list) : list : this.empty(T("Todavía no hay proyectos. Un proyecto es una carpeta con git donde trabajan todas sus tareas."))],
      bar: tab === "active" ? this.btn(h("span", { html: svg("plus") }, T("Nuevo proyecto")), "tv-btn--add tv-btn--wide", () => this.newProject(), { needs: "team_project" }) : null,
    };
  };

  // ------------------------------------------------------------ proyecto nuevo
  const blank = () => ({ what: "project", say: "", name: "", description: "", prioridades: "", fuera: "", terminado: "", kind: "", style: "", members: [], skills: {} });
  const started = (st) => !!st && ["say", "name", "description"].some((x) => (st[x] || "").trim());

  /** Lo que quedó a medio armar se retoma. */
  P.newProject = function () {
    const old = this.drafts.get("form:project"), resumed = started(old);
    if (!resumed) this.drafts.set("form:project", blank());
    this.push({ kind: "form", form: "project", resumed });
  };

  P.onProjectDraft = function (st, m) {
    const d = m.draft || {};
    Object.assign(st, { name: d.name, description: d.description, kind: d.kind, lang: d.lang || "", style: d.style || "", prioridades: d.prioridades, fuera: d.fuera, terminado: d.terminado, members: d.members || [], ready: true, picking: false });
    this.d.toast(T("Listo: revisalo y crealo."));
  };

  P.vProjectForm = function (s, st) {
    const d = this.draftFor === st ? this.drafting : null, title = T("Nuevo proyecto");
    const set = (key) => (e) => { st[key] = e.target.value; if (e.target.tagName === "TEXTAREA") grow(e.target); };
    const top = s.resumed ? h("div.tv-resumed", h("span.tv-hint", T("Seguís con el proyecto que habías empezado.")),
      h("button.tv-link", { type: "button", on: { click: () => {
        if (this.draftFor === st) { if (this.drafting === "listening") this.d.dictation?.stop(); this.drafting = this.draftFor = null; }
        this.drafts.set("form:project", blank()); s.resumed = false; this.render(true);
      } } }, T("Empezar de cero"))) : null;

    if (!st.ready || d) {                             // 1. contarlo
      return { title, body: [top, this.sayBox(st, d, true),
        this.subagents.length ? h("div.tv-share", h("span.tv-share__faces", this.subagents.slice(0, 5).map((p) => this.avatar(p, "sm"))),
          h("p.tv-hint", T("Con eso se proponen el nombre, el tipo y quiénes lo hacen. Lo revisás antes de crearlo."))) : null,
        d ? null : h("div.tv-ways", h("button.tv-link", { type: "button", on: { click: () => { st.ready = true; if (!st.description) st.description = st.say || ""; this.render(true); } } }, T("Prefiero completarlo a mano")),
          can("import_clone") ? h("button.tv-link", { type: "button", on: { click: () => { this.stack.pop(); this.projTab = "import"; this.render(true); } } }, T("Ya lo tengo empezado: importarlo")) : null)],
      bar: d === "listening" ? this.btn(T("Terminé de hablar"), "tv-btn--add tv-btn--wide", () => this.dictate(st))
        : this.btn(d ? T("Armando…") : T("Armar el proyecto"), "tv-btn--add tv-btn--wide", () => this.draftFrom(st), { disabled: !!this.drafting }) };
    }

    // 2. revisar y crear
    const create = (begin) => {
      if (this.busy) return;
      if ((st.name || "").trim().length < 2) return this.d.toast(T("Poné un nombre de proyecto."));
      if (this.subagents.length && !st.members.length) return this.d.toast(T("Elegí quiénes trabajan en el proyecto."));
      st.begin = begin;
      this.busy = true;
      this.d.send({ type: "team_project", name: st.name, description: st.description, kind: kindOf(st), lang: kindOf(st) === "console" ? st.lang || "" : "", style: st.style || "", prioridades: st.prioridades || "",
        fuera: st.fuera || "", terminado: st.terminado || "", members: st.members, skills: st.skills || {} });
      this.render();
    };
    const kinds = projectKinds(), kind = kinds.find(([id]) => id === kindOf(st)) || kinds[0];
    const more = ["prioridades", "fuera", "terminado"].filter((x) => (st[x] || "").trim()).length;
    return { title, body: [top,
      h("details.tv-more.tv-said", { "data-fold": "said" }, h("summary", (st.say || "").trim() ? T("Lo que contaste") : T("Contarlo con tus palabras")), this.sayBox(st, d)),
      field(T("Nombre"), h("input.tv-input", { value: st.name, maxLength: 80, placeholder: T("ej. Inventario del taller"), autocomplete: "off", on: { input: set("name") } })),
      field(T("¿De qué se trata?"), h("textarea.tv-input", { rows: 3, value: st.description, maxLength: 1000, placeholder: T("Qué es y para quién, en una o dos frases. Lo leen los agentes en cada tarea."), on: { input: set("description") } })),
      this.subagents.length ? this.crewField(st) : null,
      field(T("Tipo"), h("div.tv-kind",
        h("div.tv-kind__on", h("span", h("b", kind[1]), h("small", kind[2])),
          h("button.tv-link", { type: "button", "aria-expanded": String(!!st.picking), "aria-label": T("Cambiar el tipo"), on: { click: () => { st.picking = !st.picking; this.render(); } } }, st.picking ? T("Listo") : T("Cambiar"))),
        st.picking ? h("div.tv-pick.tv-pick--col", kinds.map(([id, label, desc]) => h("button.tv-option", { type: "button", "aria-pressed": String(kind[0] === id),
          on: { click: () => { st.kind = id; st.picking = false; this.render(); } } }, h("b", label), h("small", desc)))) : null)),
      kind[0] === "console" ? field(T("Lenguaje"), h("select.tv-input", { on: { change: (e) => { st.lang = e.target.value; this.render(); } } }, LANGS.map(([id, label]) => h("option", { value: id, selected: id === (st.lang || "") }, label))),
        LANGS.find(([id]) => id === st.lang)?.[2] ? (this.data?.langs_missing || []).includes(st.lang) ? T`Todavía no está en HMI: al crear el proyecto se descarga (${LANGS.find(([id]) => id === st.lang)[2]} MB, una sola vez) y los agentes esperan a que termine.` : T("Ya está instalado.") : "") : null,
      this.styleField(st, kind[0]),
      h("details.tv-more", { "data-fold": "limits" }, h("summary", more ? T`Prioridades y límites · ${more} de 3` : T("Prioridades y límites (opcional)")),
        field(T("Lo primero"), h("textarea.tv-input", { rows: 2, value: st.prioridades, maxLength: 1200, placeholder: T("Qué tiene que funcionar antes que nada."), on: { input: set("prioridades") } })),
        field(T("Queda afuera"), h("textarea.tv-input", { rows: 2, value: st.fuera, maxLength: 1200, placeholder: T("Qué NO hacer. Ej.: nada de funciones nuevas sin pedirlas."), on: { input: set("fuera") } })),
        field(T("Está terminado cuando"), h("textarea.tv-input", { rows: 2, value: st.terminado, maxLength: 800, placeholder: T("Cómo sería «listo». Ej.: funciona sin internet y tiene 5 ciudades."), on: { input: set("terminado") } }))),
      this.newProjectSkills(st)],
    bar: [this.busy ? null : h("button.tv-link", { type: "button", on: { click: () => create(false) } }, T("Solo crearlo")),
      this.btn(this.busy ? T("Creando…") : h("span", { html: svg("play") }, T("Crear y empezar")), "tv-btn--add tv-btn--wide", () => create(true), { disabled: this.busy })] };
  };

  /** Recién creado: la tarea nueva con lo que ya se contó, armándose sola. Se revisa antes de asignarla. */
  P.firstTasks = function (slug, made) {
    this.taskForm({ project: slug, lockProject: true });
    const st = this.drafts.get(this.screen.key);
    st.say = [made.description || made.name, (made.prioridades || "").trim() && `${T("Lo primero:")}\n${made.prioridades.trim()}`, (made.terminado || "").trim() && `${T("Está terminado cuando:")}\n${made.terminado.trim()}`].filter(Boolean).join("\n\n");
    this.draftFrom(st);
  };

  /** Quiénes trabajan en él, con sus caras. */
  P.crewField = function (st, ...notes) {
    return h("div.tv-field", h("span.tv-field__label", T("¿Quiénes trabajan en él?")), h("div.tv-crew", this.subagents.map((a) => {
      const on = st.members.includes(a.id);
      return h("button.tv-fchip", { type: "button", "aria-pressed": String(on), on: { click: () => { st.members = on ? st.members.filter((x) => x !== a.id) : [...st.members, a.id]; this.render(); } } }, this.avatar(a, "sm"), display(a));
    })), h("span.tv-hint", T("Solo ellos reciben sus tareas y van a sus reuniones. Se cambia cuando quieras.")), notes);
  };

  // ------------------------------------------------------------ importar: de dónde
  const fresh = () => ({ name: "", objective: "", members: null, url: "", token: "", env: "", withEnv: true, learn: true });
  P._imState = function () {
    if (!this.imp) {
      this.imp = {};
      this.drafts.set("form:import", fresh());
      this.d.send({ type: "import_options" });
    }
    return [this.imp, this.drafts.get("form:import")];
  };

  P.importStart = function () {
    const [imp] = this._imState();
    if (imp.busy) return [this.importProgress()];
    const card = (icon, title, sub, on) => h("button.tv-card.im-src", { type: "button", on: { click: on } }, h("span.im-src__i", { html: icon }),
      h("span.im-src__txt", h("b", title), h("small", sub)), h("span.tv-chev", { html: svg("chev") }));
    return [h("div.im-lead", h("h3", T("¿De dónde lo traés?")), h("p.tv-hint", T("Se hace una copia para el equipo: el original no se toca."))),
      card(REPO, T("GitHub u otro repositorio"), T("Pegás la dirección. También GitLab, Bitbucket, Codeberg o el tuyo."), () => this.push({ kind: "form", form: "import", id: "clone" })),
      can("import_folder") ? card(svg("dir"), T("Una carpeta de la computadora"), imp.root ? T`La que tiene HMI, en ${imp.root}` : T("La que tiene HMI. Primero hay que elegir qué carpeta puede ver."), () => {
        imp.find = "";
        this.push({ kind: "form", form: "import", id: "folder" });
        this._imAsk({ type: "import_browse", path: "" });
      }) : null];
  };

  P._imAsk = function (msg) { this.imp.loading = msg.path || msg.type; this.d.send(msg); this.render(); };

  P.importProgress = function () {
    const at = Math.max(0, STEPS.findIndex(([id]) => id === this.imp.step));
    return h("section.tv-card.im-go", { "aria-live": "polite" }, h("b", T`Importando «${this.drafts.get("form:import")?.name || T("proyecto")}»`),
      h("ol", STEPS.map(([, label], i) => h(`li${i < at ? ".is-done" : i === at ? ".is-now" : ""}`, h("i", { "aria-hidden": "true" }, i < at ? "✓" : ""), label))),
      h("p.tv-hint", T("Si es grande puede tardar unos minutos. Podés seguir usando HMI: te aviso cuando esté.")));
  };

  P.onImport = function (m) {
    const [imp, st] = this._imState();
    const here = this.screen.kind === "form" && this.screen.form === "import" ? this.screen.id : "";
    if (m.type === "import_options") { imp.root = m.root; imp.cloud = m.cloud || []; }
    if (m.type === "import_step") imp.step = m.step;
    if (m.type === "import_browse") { imp.dirs = m; imp.loading = ""; imp.find = ""; }
    if (m.type === "import_key") { imp.key = m; imp.loading = ""; }
    if (m.type === "import_check") {
      imp.loading = "";
      imp.check = m;
      st.url = m.url;
      if (m.ok && here === "clone") return this._imConfirm("clone", { ...m, tech: [], env: [], warnings: [] });
    }
    if (m.type === "import_inspect") { imp.loading = ""; if (here === "folder") return this._imConfirm("folder", m); }
    if (m.type === "import_done") {
      imp.loading = "";
      if (!m.ok) {
        if (m.step === "import_browse" && !imp.dirs) imp.noRoot = true;           // sin carpeta configurada: lo dice la pantalla
        else this.d.toast(m.message, 7000);
        if (m.step === "import_folder" || m.step === "import_clone") imp.busy = false;
      } else {
        const r = m.report || {};
        const left = [r.keys?.length ? T`no copié ${r.keys.length === 1 ? T("una clave privada") : T`${r.keys.length} claves privadas`} (${r.keys.slice(0, 3).join(", ")})` : "",
          r.skipped?.length ? T`${r.skipped.length} ${r.skipped.length === 1 ? T("elemento quedó") : T("elementos quedaron")} afuera (${r.skipped.slice(0, 3).join(", ")})` : "",
          r.big?.length ? T`${r.big.length} ${r.big.length === 1 ? T("archivo pesado está") : T("archivos pesados están")} en la copia pero no en git` : "", ...(r.warnings || [])].filter(Boolean);
        this.d.toast(m.message + (left.length ? T` Ojo: ${left.join("; ")}.` : ""), left.length ? 12000 : 7000);
        const waiting = !!here || (this.screen.kind === "projects" && this.projTab === "import");
        this.drafts.delete("form:import");
        this.imp = null;
        this.projTab = "active";
        this.stack = this.stack.filter((x) => x.form !== "import");
        if (waiting) return this.push({ kind: "project", id: m.slug });           // se quedó mirando: al proyecto
        return this._soft();
      }
    }
    if (here || this.screen.kind === "projects") here && !this._typing() ? this.render() : this._soft();
  };

  /** Ya se sabe qué se trae: la ficha para confirmar, con nombre y equipo propuestos. */
  P._imConfirm = function (mode, found) {
    const [imp, st] = this._imState();
    Object.assign(imp, { mode, found });
    const used = new Set((this.data?.projects || []).flatMap((p) => [p.slug, this._fold(p.name)]));
    let name = found.name;
    for (let i = 2; used.has(this._fold(name)) || used.has(this._fold(name).replace(/[^a-z0-9]+/g, "-")); i++) name = `${found.name} ${i}`;
    st.name = name;
    st.members ??= this.importCrew();
    this.push({ kind: "form", form: "import", id: "confirm" });
  };

  /** Quiénes, si no se elige: alguien que programe (mejor si su modelo es de la red) y alguien que mire cómo se ve. */
  P.importCrew = function () {
    const cloud = new Set(this.imp.cloud || []), of = (cls) => this.subagents.filter((p) => p.class === cls).sort((a, b) => cloud.has(a.id) - cloud.has(b.id))[0]?.id;
    const out = [of("dev"), of("vision")].filter(Boolean);
    return out.length ? out : this.subagents.slice(0, 1).map((p) => p.id);
  };

  P.vImport = function (s) {
    const [imp, st] = this._imState();
    if (imp.busy) return { title: T("Importar"), body: [this.importProgress()] };
    return s.id === "folder" ? this.vImportFolder(imp) : s.id === "confirm" && imp.found ? this.vImportConfirm(imp, st) : this.vImportClone(imp, st);
  };

  const copyBtn = (view, text, label) => view.btn(label, "tv-btn--sm", async (e) => {
    const b = e.currentTarget;
    try { await navigator.clipboard.writeText(text); b.textContent = T("¡Copiada!"); } catch { view.d.toast(T("Seleccionala y copiala a mano.")); }
  });

  // ------------------------------------------------------------ importar: un repositorio
  P.vImportClone = function (imp, st) {
    const url = (st.url || "").trim(), c = imp.check?.url === url ? imp.check : null, need = c && !c.ok ? c.need : "", busy = imp.loading === "import_check";
    const check = () => {
      if (!(st.url || "").trim()) return this.d.toast(T("Pegá la dirección del repositorio."));
      if (imp.loading) return;
      this._imAsk({ type: "import_check", url: st.url.trim(), token: st.token.trim() });
    };
    const enter = (e) => { if (e.key === "Enter") { e.preventDefault(); e.target.blur(); check(); } };
    const addr = h("input.tv-input", { type: "url", value: st.url, placeholder: "https://github.com/usuario/repo", autocapitalize: "off", autocomplete: "off", spellcheck: "false", enterkeyhint: "go",
      on: { input: (e) => { st.url = e.target.value; }, keydown: enter } });
    const out = [field(T("Dirección del repositorio"), addr, T("Como la ves en el navegador. También sirve la de ssh (git@…).")),
      c && !c.ok ? h("p.tv-note", { role: "status" }, c.message) : null];
    if (need === "token") {
      out.push(field(T("Token de acceso"), h("input.tv-input", { type: "password", value: st.token, autocomplete: "off", spellcheck: "false", on: { input: (e) => { st.token = e.target.value; }, keydown: enter } }),
        T("Con permiso sobre este repositorio nada más. Queda guardado en el servidor y no se vuelve a mostrar.")),
        /github\.com/i.test(url) ? h("p.tv-hint", T("En GitHub: Settings → Developer settings → Fine-grained tokens, con permiso de lectura sobre Contents (de escritura, si querés que el equipo suba su rama).")) : null);
    } else if (need === "key") {
      const key = imp.key;
      out.push(this.section(T("Darle permiso"),
        h("p.tv-hint", T("Hace falta una clave solo para este proyecto. Se carga en el repositorio (en GitHub: Settings → Deploy keys); con permiso de escritura si querés que el equipo suba su rama.")),
        key ? [(() => { const t = h("textarea.tv-input.tv-key", { readonly: true, rows: 3, spellcheck: "false", "aria-label": T("Clave") }); t.value = key.key; return t; })(), copyBtn(this, key.key, T("Copiar clave")),
          h("p.tv-hint", T("Cuando la hayas cargado, tocá Comprobar de nuevo."))]
          : this.btn(imp.loading === "import_key" ? T("Generando…") : T("Generar la clave"), "tv-btn--wide", () => this._imAsk({ type: "import_key", url }), { disabled: !!imp.loading })));
    }
    return { title: T("Importar un repositorio"), body: out,
      bar: this.btn(busy ? T("Comprobando…") : c && !c.ok ? T("Comprobar de nuevo") : T("Comprobar"), "tv-btn--add tv-btn--wide", check, { disabled: !!imp.loading }) };
  };

  // ------------------------------------------------------------ importar: una carpeta
  /** El camino desde la carpeta permitida hasta donde se está: [nombre, ruta, ¿es la actual?]. */
  P.importCrumbs = function (root, path) {
    const top = root && (path === root || path.startsWith(`${root}/`)) ? root : path;
    const parts = path.slice(top.length).split("/").filter(Boolean);
    return [top, ...parts.map((_, i) => `${top}/${parts.slice(0, i + 1).join("/")}`)].map((p, i, all) => [p.split("/").pop() || "/", p, i === all.length - 1]);
  };

  P.vImportFolder = function (imp) {
    const title = T("Elegir la carpeta"), d = imp.dirs, cmd = T("./hmictl importar-desde ~/codigos");
    const how = [h("p.tv-hint", T("Por seguridad, HMI no ve tus archivos: solo la carpeta que vos elijas, y solo para leerla. Se elige una vez, en la computadora de HMI y parado en su carpeta:")),
      h("pre.tv-code", h("code", cmd)), copyBtn(this, cmd, T("Copiar el comando"))];
    if (imp.noRoot || (!d && imp.root === "")) return { title, body: [this.section(T("Falta elegir qué carpeta puede ver"), ...how, h("p.tv-hint", T("Después volvé a esta pantalla. Si el proyecto está en GitHub o similar, también lo podés traer de ahí.")))] };
    if (!d) return { title, body: [skeleton("items", 5)] };
    const open = (path) => this._imAsk({ type: "import_browse", path }), pick = (path) => this._imAsk({ type: "import_inspect", path }), off = !!imp.loading;
    const spin = (path) => (imp.loading === path ? { "aria-busy": "true" } : {});
    const isProject = (x) => (x.git || x.tech.length) && !x.hmi;
    const proj = (x) => h("div.im-row", h("button.tv-card.im-dir", { type: "button", disabled: off, ...spin(x.path), "aria-label": T`Importar ${x.name}`, on: { click: () => pick(x.path) } },
      h("span.im-dir__txt", h("b", x.name), h("small", [x.tech.join(", ") || T("Tecnología por reconocer"), x.git ? "git" : ""].filter(Boolean).join(" · "))),
      x.slug ? h("span.tv-chip", T("ya importada")) : null, h("span.tv-chev", { html: svg("chev") })),
      h("button.tv-icon", { type: "button", disabled: off, "aria-label": T`Ver qué hay en ${x.name}`, title: T("Ver qué hay adentro"), html: svg("dir"), on: { click: () => open(x.path) } }));
    const plain = (x) => h("button.tv-card.im-dir", { type: "button", disabled: off, ...spin(x.path), on: { click: () => open(x.path) } },
      h("span.im-dir__i", { "aria-hidden": "true", html: svg("dir") }), h("span.im-dir__txt", h("b", x.name)), x.hmi ? h("span.tv-chip", T("es HMI")) : null, h("span.tv-chev", { html: svg("chev") }));
    const list = h("div.im-lists");
    const fill = () => {
      const words = this._fold(imp.find || "").split(/\s+/).filter(Boolean), hit = d.dirs.filter((x) => words.every((w) => this._fold(x.name).includes(w)));
      const yes = hit.filter(isProject), no = hit.filter((x) => !isProject(x));
      list.replaceChildren(...[yes.length ? this.section(T`Parecen proyectos · ${yes.length}`, h("div.tv-list", yes.map(proj))) : null,
        no.length ? h("details.tv-more", { "data-fold": "others", open: !yes.length || !!words.length }, h("summary", T`Otras carpetas · ${no.length}`), h("div.tv-list", no.map(plain))) : null,
        hit.length ? null : h("p.tv-hint", words.length ? T`Ninguna carpeta coincide con «${imp.find.trim()}».` : T("No hay más carpetas acá adentro."))].filter(Boolean));
    };
    fill();
    const here = d.path.split("/").pop();
    return { title, body: [
      h("nav.tv-crumbs", { "aria-label": T("Dónde estás") }, this.importCrumbs(imp.root, d.path).map(([name, path, last], n) => [n ? h("span", " / ") : null,
        last ? h("b", name) : h("button.tv-link", { type: "button", disabled: off, on: { click: () => open(path) } }, name)])),
      d.dirs.length > 5 ? h("input.tv-input.tv-find", { type: "search", "data-keep": `im:${d.path}`, value: imp.find || "", placeholder: T("Buscar una carpeta…"), "aria-label": T("Buscar una carpeta…"), autocomplete: "off", enterkeyhint: "search",
        on: { input: (e) => { imp.find = e.target.value; fill(); }, keydown: (e) => { if (e.key === "Enter") e.target.blur(); } } }) : null,
      d.hmi ? h("p.tv-note", T("Estás adentro de la propia HMI. Si buscabas otro proyecto, volvé una carpeta atrás.")) : null,
      list,
      h("details.tv-more", { "data-fold": "elsewhere" }, h("summary", T("¿Está en otra carpeta?")), ...how)],
    bar: d.parent ? this.btn(T`Importar «${here}»`, d.hmi ? "tv-btn--wide" : "tv-btn--add tv-btn--wide", () => pick(d.path), { disabled: off }) : null };
  };

  // ------------------------------------------------------------ importar: confirmar
  P.vImportConfirm = function (imp, st) {
    const f = imp.found, folder = imp.mode === "folder", z = f.size, members = (st.members ??= this.importCrew());
    const facts = folder ? [f.tech.join(", ") || T("Tecnología por reconocer"),
      f.git ? T`${f.commits} ${f.commits === 1 ? "commit" : "commits"} · rama ${f.branch || T("suelta")}` : T("Sin git: se le crea a la copia"),
      z ? T`${z.more ? T("más de ") : ""}${weight(z.bytes)} en ${z.files.toLocaleString(LOCALE)} archivos` : ""]
      : [T`Rama ${f.branch}`, f.branches === 1 ? T("1 rama") : T`${f.branches} ramas`, T("se puede entrar")];
    const cloud = members.filter((a) => (imp.cloud || []).includes(a));
    const check = (key, label, hint) => [h("label.tv-check", h("input", { type: "checkbox", checked: st[key], on: { change: (e) => { st[key] = e.target.checked; } } }), " ", label), h("p.tv-hint", hint)];
    return { title: T("Confirmar"), body: [
      h("section.tv-card.im-card", h("b", f.name), h("p.tv-mono.tv-imp__path", folder ? f.path : f.url), h("p.tv-hint", facts.filter(Boolean).join(" · ")),
        h("p.im-safe", h("i", { "aria-hidden": "true" }, "✓"), folder ? T("Se hace una copia: tu carpeta no se toca.") : T("Se hace una copia: tu repositorio no cambia hasta que vos subas algo."))),
      f.slug ? h("p.tv-note", T`Ya la importaste: es el proyecto «${this.projectName(f.slug)}». Si seguís, vas a tener otra copia aparte.`) : null,
      (f.warnings || []).map((w) => h("p.tv-note", w)),
      f.pending ? h("p.tv-hint", T`Tenés ${f.pending} ${f.pending === 1 ? T("cambio") : T("cambios")} sin guardar en git: también se ${f.pending === 1 ? T("copia") : T("copian")}, en un commit aparte.`) : null,
      field(T("Nombre"), h("input.tv-input", { value: st.name, maxLength: 80, autocomplete: "off", on: { input: (e) => { st.name = e.target.value; } } })),
      field(T("¿Qué querés lograr con él? (opcional)"), h("textarea.tv-input", { rows: 2, maxLength: 1000, value: st.objective, placeholder: T("Ej.: terminar los pagos en cuotas y ordenar los tests."), on: { input: (e) => { st.objective = e.target.value; grow(e.target); } } }),
        T`Es el rumbo que leen los agentes. Si lo dejás vacío, ${mainName()} te lo pregunta.`),
      this.subagents.length ? this.crewField(st,
        cloud.length ? h("p.tv-hint.tv-hint--err", T`${cloud.map((a) => display(this.person(a) || { id: a })).join(", ")} ${cloud.length === 1 ? T("programa") : T("programan")} con un modelo de internet: el código que lean sale de tu red.`) : null,
        members.length && members.every((a) => ["security", "research", "review", "vision"].includes(this.person(a)?.class))
          ? h("p.tv-hint.tv-hint--err", T("Ninguno de los elegidos programa: sumá a alguien que lo haga para el reconocimiento y los cambios.")) : null) : null,
      h("details.tv-more", { "data-fold": "more" }, h("summary", T("Más opciones")),
        folder ? f.env.length ? check("withEnv", T`Copiar ${f.env.join(", ")}`, T("Los agentes lo necesitan para arrancar la app, y lo pueden leer. Nunca va a git. Que sea el de desarrollo, sin claves de producción.")) : null
          : field(T("Variables de entorno (.env)"), h("textarea.tv-input.tv-mono", { rows: 3, value: st.env, spellcheck: "false", placeholder: "SECRET_KEY=…\nDEBUG=1", on: { input: (e) => { st.env = e.target.value; grow(e.target); } } }),
            T("El .env no viene al clonar. Si la app lo necesita, pegá el de desarrollo, sin claves de producción: los agentes lo pueden leer. Nunca va a git.")),
        check("learn", T("Que un agente lo conozca primero"), T("Recorre el proyecto sin cambiar el código y anota cómo está armado, cómo se prueba y qué convenciones usa, para todo el equipo.")),
        h("ul.tv-imp__how", h("li", T("Trabajan en la rama "), h("b", "hmi"), T(", con un commit por tarea. Tu rama principal queda como está.")), h("li", T("Lo de la HMI (notas, guía) no entra a tu git.")),
          f.preview === false ? h("li", T("La vista previa automática no reconoce este tipo de proyecto. Las tareas funcionan igual.")) : null))],
    bar: this.btn(T("Importar proyecto"), "tv-btn--add tv-btn--wide", () => {
      if (imp.busy) return;
      if ((st.name || "").trim().length < 2) return this.d.toast(T("Poné un nombre de proyecto."));
      if (this.subagents.length && !members.length) return this.d.toast(T("Elegí quiénes trabajan en el proyecto."));
      Object.assign(imp, { busy: true, step: "bring" });
      this.d.send({ type: folder ? "import_folder" : "import_clone", path: folder ? f.path : "", url: folder ? "" : f.url, name: st.name.trim(), objective: st.objective, members, learn: st.learn,
        ...(folder ? { env: st.withEnv } : { token: /^https:/i.test(f.url) ? st.token.trim() : "", env: st.env }) });
      this.render(true);
    }) };
  };
}
