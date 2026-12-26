/* ============================================================
   SKILLS — instrucciones que se le suman al agente principal (Hermes) y a los que programan (OpenCode)
   Más → Skills (TeamView, página "skills"), la ficha de cada una (kind "skill"), sumar (kind "skilladd") y las de cada
   proyecto (Ajustes del proyecto y al crearlo). Todo lo decide hmi/skills.py: acá solo se muestra y se pide.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { renderMarkdown } from "./markdown.js";
import { skeleton } from "./skeleton.js";

const MAX_FILE = 10_000_000;
const LEVEL = { clean: [T("Sin señales"), "ok"], review: [T("Para revisar"), "new"], danger: [T("Peligrosa"), "bad"] };
const LEVEL_TEXT = {
  clean: T("No encontré nada de lo que suele aparecer en las peligrosas. No es una garantía: leela igual."),
  review: T("Hace cosas que pueden ser normales o no, según para qué sirve. Mirá cada renglón."),
  danger: T("Tiene cosas que casi nunca hacen falta en una skill honesta. No la prendas si no entendés por qué están."),
};
const RANK = { clean: 0, review: 1, danger: 2 };
const fold = (t) => (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const date = (s) => new Date(s * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "short", year: "numeric" });
const bodyOf = (t) => (t || "").replace(/^\ufeff?---[ \t]*\r?\n[\s\S]*?\r?\n---[ \t]*(\r?\n|$)/, "");

export function installSkills(TeamView, k) {
  const { h, svg, mainName, field, size, grow } = k;
  const P = TeamView.prototype;
  const chip = (text, kind = "") => h(`span.sy-chip${kind ? `.is-${kind}` : ""}`, text);
  const levelChip = (l) => chip(...LEVEL[l]);
  const grp = (title, ...rows) => h("section.cfg-grp", title ? h("h3.more__label", title) : null, h("div.more__group", rows));
  const here = (v) => ["skill", "skilladd", "project", "form"].includes(v.screen.kind) || (v.screen.kind === "settings" && v.page === "skills");
  const send = (v, busy, m) => { v.skBusy = busy; v.d.send(m); v.render(); };

  // ------------------------------------------------------------ datos
  P._askSkills = function (project = "") {
    this._skAsked ??= new Map();
    if (Date.now() - (this._skAsked.get(project) || 0) < 15000) return;
    if (this.d.send({ type: "skills", project }) !== false) this._skAsked.set(project, Date.now());
    else setTimeout(() => { if (here(this)) this._soft(); }, 2500);          // sin conexión: se vuelve a pedir
  };
  P.setSkills = function (m) {
    this.sk = m;
    if (m.project) (this.skProject ??= new Map()).set(m.project, m);
    if (here(this)) this._soft();
  };
  P.setSkill = function (m) {
    this.skBusy = "";
    (this.skView ??= new Map()).set(`${m.where}|${m.name}|${m.project || ""}`, m);
    if (this.screen.kind === "skill") this.render();
  };
  P.skillsFound = function (m) {
    this.skBusy = "";
    if (this.skAdd) Object.assign(this.skAdd, { found: m, picked: new Set(m.items.length === 1 ? [m.items[0].name] : []), error: "" });
    if (this.screen.kind === "skilladd") { this.render(); this.body.scrollTop = 0; }
  };
  P.skillDone = function (m) {
    this.skBusy = "";
    if (!m.ok) {
      const s = this.screen;
      if (s.kind === "skilladd" && this.skAdd) { this.skAdd.error = m.message; this.render(); this.body.scrollTop = 0; return; }
      if (s.kind === "skill") { this.skErr = m.message; this._loadSkill(s); this.render(); return; }
      this.d.toast(T`No se pudo: ${m.message}.`, 6000);
      this._skAsked?.clear();
      return this.render();
    }
    if (m.message) this.d.toast(m.message, 5000);
    if (this.screen.kind === "skilladd" && m.names) {
      this.skAdd = null;
      this.stack.pop();
      if (m.names.length === 1) return this._openSkill("lib", m.names[0]);
    } else if (this.screen.kind === "skill") {
      if (m.action === "skill_remove") this.stack.pop();
      else { this.skEdit = null; this._loadSkill(this.screen); }
    }
    if (here(this)) this.render();
  };

  P._loadSkill = function (s) {
    if (this.d.send({ type: "skill_view", where: s.where, name: s.name, project: s.project || "" }) === false) setTimeout(() => { if (this.screen === s) this._loadSkill(s); }, 2500);
  };
  P._openSkill = function (where, name, project = "") {
    this.skErr = ""; this.skEdit = null; this.skSure = false;
    const s = { kind: "skill", id: `${where}|${name}|${project}`, where, name, project };
    this.push(s);
    this._loadSkill(s);
  };

  const toggle = (label, on, fn, off = false) => h("button.cfg-switch", { type: "button", role: "switch", "aria-checked": String(!!on), "aria-label": label, disabled: off, on: { click: fn } });
  /** Un renglón: tocar el texto abre la skill; a la derecha, el interruptor o lo que falta. */
  const row = (v, where, x, right, sub = x.description, project = "") => h("div.sy-row.sk-row", h("div.sy-row__top",
    h("button.sk-open", { type: "button", on: { click: () => v._openSkill(where, x.name, project) } },
      h("span.sy-row__t", x.name), sub ? h("span.sy-row__s.sk-desc", sub) : null), h("div.sy-row__r", right)));

  // ------------------------------------------------------------ Más → Skills
  P.vSkills = function () {
    this._askSkills();
    const tab = this.skTab || "main", m = this.sk;
    const seg = h("div.tv-seg", { role: "tablist" }, [["main", mainName()], ["code", T("Programadores")]].map(([id, label]) =>
      h("button", { type: "button", role: "tab", "aria-selected": String(tab === id), on: { click: () => { this.skTab = id; this.renderTab(); } } }, label)));
    const add = this.addBtn(T("Sumar una skill"), () => { this.skAdd = { from: "link" }; this.push({ kind: "skilladd" }); }, "skill_fetch");
    if (!m) return { title: "Skills", body: [seg, skeleton("rows", 5)], action: add };
    const boss = can("skill_switch");
    const mine = m.items.map((x) => row(this, "lib", x, x.ready
      ? toggle(T`Prender ${x.name}`, x[tab], () => this._flip({ type: "skill_switch", name: x.name, where: tab, on: !x[tab] }, () => { x[tab] = !x[tab]; }), !boss)
      : [x.changed ? chip(T("Cambió"), "bad") : levelChip(x.level), h("span.cfg-go", { "aria-hidden": "true" })],
    x.ready ? x.description : x.changed ? T("Se apagó sola: cambió después de aprobarla. Tocala para verla.") : T("Apagada hasta que la revises. Tocala para verla.")));
    const body = [seg, h("p.tv-hint", tab === "main"
      ? T`Instrucciones que ${mainName()} abre cuando le hacen falta. Lo que prendas o apagues vale desde la próxima charla.`
      : T("Instrucciones para los agentes que programan. Esto vale para todos los proyectos; cada uno puede cambiarlo en sus Ajustes. Corre desde la próxima tarea.")),
    grp(T("Instaladas por ustedes"), mine.length ? mine : h("div.cfg-pad", h("p.sy-row__s", T("Todavía ninguna. Podés traerlas de un enlace o un archivo, o escribirlas acá.")),
      boss ? h("div.sy-acts", h("button.sys-btn", { type: "button", on: { click: () => { this.skAdd = { from: "link" }; this.push({ kind: "skilladd" }); } } }, T("Sumar una skill"))) : null))];
    if (tab === "main") {
      const q = fold(this.skQ), all = m.bundled.filter((x) => !q || fold(`${x.name} ${x.description}`).includes(q));
      const on = m.bundled.filter((x) => x.on).length;
      body.push(h("section.cfg-grp", h("h3.more__label", T`Las que trae Hermes · ${on} de ${m.bundled.length} prendidas`),
        h("p.tv-hint", T`${mainName()} no tiene terminal ni toca archivos, así que las que piden ejecutar algo no le sirven: apagarlas le ahorra lugar.`),
        h("input.tv-input", { "data-keep": "sk-q", type: "search", value: this.skQ || "", placeholder: T("Buscar"), "aria-label": T("Buscar"), on: { input: (e) => {
          this.skQ = e.target.value;
          const f = fold(this.skQ);
          for (const r of this.body.querySelectorAll("[data-find]")) r.hidden = !!f && !r.dataset.find.includes(f);
        } } }),
        h("div.more__group", m.bundled.map((x) => {
          const r = row(this, "main", x, x.fixed ? chip(T("Fija")) : toggle(T`Prender ${x.name}`, x.on, () => this._flip({ type: "skill_switch", name: x.name, where: "bundled", on: !x.on }, () => { x.on = !x.on; }), !boss),
            x.fixed ? T("La necesita para trabajar: no se apaga.") : x.description);
          r.dataset.find = fold(`${x.name} ${x.description}`);
          r.hidden = !all.includes(x);
          return r;
        }))));
    }
    return { title: "Skills", body, action: add };
  };
  /** El interruptor se mueve ya; si el servidor dice que no, vuelve con la lista. */
  P._flip = function (msg, now) { now(); this.d.send(msg); this.render(); };

  // ------------------------------------------------------------ una skill: qué dice, qué se encontró y qué hacer
  P.vSkill = function (s) {
    const m = this.skView?.get(s.id), busy = this.skBusy;
    if (!m) return { title: s.name, body: this.skErr ? [h("p.tv-result.is-bad", { role: "alert" }, T`No se pudo: ${this.skErr}.`)] : [skeleton("text", 10)] };
    const c = m.check, boss = can("skill_approve"), own = s.where === "own", lib = s.where === "lib";
    const li = this.sk?.items.find((x) => x.name === s.name);
    const mineP = own ? this.skProject?.get(s.project)?.own.find((x) => x.name === s.name) : null;
    const level = m.ai && RANK[m.ai.level] > RANK[c.level] ? m.ai.level : c.level;
    if (this.skEdit?.name === s.name && lib) return this._skillEdit(m);
    const on = own ? mineP?.on : !!m.approved;
    const approve = (extra) => send(this, "approve", { type: "skill_approve", name: s.name, hash: m.hash, ...extra });
    const facts = [m.source ? T`De ${m.source}${m.commit ? ` (${m.commit})` : ""}` : "", m.by ? T`La sumó ${m.by} el ${date(m.at)}` : "", m.approved ? T`La aprobó ${m.approved.by} el ${date(m.approved.at)}` : ""].filter(Boolean);
    const check = s.where === "main" ? null : grp(T("¿Es peligrosa?"),
      h("div.cfg-pad", h("div.sk-verdict", levelChip(level), h("p.sy-row__s", LEVEL_TEXT[level])),
        c.programs.length ? h("p.sy-row__s", T`Trae ${c.programs.length} ${c.programs.length === 1 ? T("programa") : T("programas")}: ${c.programs.slice(0, 5).join(", ")}${c.programs.length > 5 ? "…" : ""}.`) : null,
        c.sites.length ? h("p.sy-row__s", T`Nombra estos sitios: ${c.sites.join(", ")}.`) : null),
      c.findings.map((f) => h("div.sk-find", h("div.sk-find__h", h("b", f.why), chip(f.n > 1 ? T`${f.n} veces` : LEVEL[f.level][0], LEVEL[f.level][1])),
        f.at.map((a) => h("p.sk-line", h("small", `${a.file}${a.line ? `:${a.line}` : ""}`), a.text ? h("code", a.text) : null)))),
      h("div.cfg-pad", m.ai ? [h("p.sy-row__t", T("Lo que entendió el modelo")), h("p.sy-row__s", m.ai.does),
        m.ai.fits ? null : h("p.sy-note.is-bad", T("No coincide del todo con lo que promete.")),
        m.ai.care.length ? h("ul.sy-list", m.ai.care.map((x) => h("li", x))) : null,
        h("p.sy-row__s", m.ai.cut ? T("Es larga: leyó solo el comienzo. También se puede equivocar.") : T("También se puede equivocar: es una ayuda para leerla, no un permiso."))]
        : [h("p.sy-row__s", T`También puede leerla el modelo de ${mainName()} y contarte en palabras simples qué hace. Tarda un poco y no ejecuta nada.`),
          can("skill_analyze") ? h("div.sy-acts", h("button.sys-btn", { type: "button", disabled: !!busy, on: { click: () => send(this, "ai", { type: "skill_analyze", where: s.where, name: s.name, project: s.project || "" }) } },
            busy === "ai" ? T("Leyéndola…") : T("Que la lea el modelo"))) : null]));
    const act = !lib && !own ? null : own ? (mineP?.clash ? h("p.sy-note.is-bad", T("Ya hay una instalada con este nombre: los agentes usan la instalada y esta queda afuera. Si querés usar esta, cambiale el nombre."))
      : mineP?.twice ? h("p.sy-note.is-bad", T("En el proyecto hay más de una con este nombre, así que no se usa ninguna. Dejá una sola."))
      : boss ? this.btn(on ? T("Apagarla en este proyecto") : level === "danger" ? T("Prenderla igual en este proyecto") : T("Aprobar y prender en este proyecto"), `tv-btn--wide${on ? "" : level === "danger" ? ".tv-btn--danger" : ".tv-btn--primary"}`.replaceAll(".", " "),
        () => send(this, "approve", { type: "skill_own", project: s.project, name: s.name, hash: on ? "" : m.hash }), { disabled: !!busy }) : null)
      : m.approved ? grp(T("Quién la usa"), ["main", "code"].map((w) => h("div.sy-row", h("div.sy-row__top", h("div.sy-row__main", h("span.sy-row__t", w === "main" ? mainName() : T("Programadores")),
        h("span.sy-row__s", w === "main" ? T("Desde la próxima charla") : T("En todos los proyectos, salvo los que digan otra cosa"))),
      h("div.sy-row__r", toggle(w === "main" ? mainName() : T("Programadores"), li?.[w], () => this._flip({ type: "skill_switch", name: s.name, where: w, on: !li?.[w] }, () => { if (li) li[w] = !li[w]; }), !boss))))))
        : boss ? h("div.sk-approve", m.changed ? h("p.sy-note.is-bad", T("Cambió después de aprobarla, por eso está apagada. Si el cambio es tuyo, aprobala de nuevo.")) : null,
          level === "danger" && !this.skSure
            ? this.btn(T("Aprobarla igual"), "tv-btn--wide tv-btn--danger", () => { this.skSure = true; this.render(); })
            : [level === "danger" ? h("p.sy-note.is-bad", T("Un agente va a seguir estas instrucciones con los permisos que tiene. ¿Seguro?")) : null,
              h("p.tv-hint", T("¿Para quién la prendés? Después lo podés cambiar.")),
              h("div.tv-actions.tv-actions--wide", this.btn(mainName(), "", () => approve({ main: true }), { disabled: !!busy }), this.btn(T("Programadores"), "", () => approve({ code: true }), { disabled: !!busy })),
              this.btn(T("Solo aprobarla, sin prenderla"), "tv-btn--wide", () => approve({}), { disabled: !!busy })])
          : h("p.tv-hint", T("Está apagada hasta que un Dueño la revise y la apruebe."));
    const main = m.files.find((f) => f.path.endsWith("SKILL.md")) || m.files[0];
    const rest = m.files.filter((f) => f !== main);
    return { title: s.name, sub: own ? this.projectName(s.project) : "", body: [
      this.skErr ? h("p.tv-result.is-bad", { role: "alert" }, T`No se pudo: ${this.skErr}.`) : null,
      m.description ? h("p.tv-lead", m.description) : null,
      facts.length ? h("p.tv-hint", facts.join(" · ")) : null,
      lib && m.approved ? act : null,
      check,
      h("section.cfg-grp", h("h3.more__label", T("Qué le dice al agente")),
        h("div.tv-seg.sk-seg", { role: "tablist" }, [[false, T("Para leer")], [true, T("Tal cual es")]].map(([raw, label]) =>
          h("button", { type: "button", role: "tab", "aria-selected": String(!!this.skRaw === raw), on: { click: () => { this.skRaw = raw; this.render(); } } }, label))),
        this.skRaw ? h("pre.sk-raw", main?.text ?? "") : h("div.tv-md.sk-md", { html: renderMarkdown(bodyOf(main?.text)) }),
        main?.cut ? h("p.tv-hint", T("Sigue: es demasiado larga para mostrarla entera.")) : null),
      rest.length ? h("section.cfg-grp", h("h3.more__label", T`Otros archivos · ${rest.length}`), rest.map((f) => h("details.tv-more", { "data-fold": f.path }, h("summary", `${f.path} · ${size(f.size)}`),
        f.text == null ? h("p.tv-hint", T("No es texto: no se puede mostrar.")) : [h("pre.sk-raw", f.text), f.cut ? h("p.tv-hint", T("Sigue: es demasiado larga para mostrarla entera.")) : null]))) : null,
      lib && m.approved ? null : act,
      lib && boss ? h("div.tv-actions", this.btn(T("Editar"), "tv-btn--sm", () => { this.skEdit = { name: s.name, text: main?.text || "" }; this.render(); this.body.scrollTop = 0; }, { disabled: !!busy || !!main?.cut }),
        this.btn(this.skDrop === s.name ? T("¿Seguro? Quitarla") : T("Quitar"), "tv-btn--sm tv-btn--danger", () => { if (this.skDrop !== s.name) { this.skDrop = s.name; return this.render(); } this.skDrop = ""; send(this, "remove", { type: "skill_remove", name: s.name }); }, { disabled: !!busy })) : null,
    ] };
  };
  P._skillEdit = function (m) {
    const st = this.skEdit;
    return { title: T`Editar ${m.name}`, body: [
      this.skErr ? h("p.tv-result.is-bad", { role: "alert" }, T`No se pudo: ${this.skErr}.`) : null,
      h("p.tv-hint", T("Es un archivo de texto. Lo de arriba, entre las rayas, es el nombre y para qué sirve: el agente lo lee para decidir cuándo abrirla. Al guardar hay que aprobarla de nuevo.")),
      h("textarea.tv-input.sk-edit", { value: st.text, rows: 20, spellcheck: "false", "aria-label": T("Contenido"), on: { input: (e) => { st.text = e.target.value; } } }),
      h("div.tv-actions", this.btn(T("Dejar como estaba"), "", () => { this.skEdit = null; this.skErr = ""; this.render(); })),
    ], bar: this.btn(this.skBusy ? T("Guardando…") : T("Guardar"), "tv-btn--primary tv-btn--wide", () => { this.skErr = ""; send(this, "edit", { type: "skill_edit", name: m.name, text: st.text }); }, { disabled: !!this.skBusy }) };
  };

  // ------------------------------------------------------------ sumar: enlace, archivo o escribirla
  P.vSkillAdd = function () {
    const st = this.skAdd ??= { from: "link" }, busy = this.skBusy;
    const err = st.error ? h("p.tv-result.is-bad", { role: "alert" }, T`No se pudo: ${st.error}.`) : null;
    if (st.found) {
      const f = st.found, all = f.items.every((x) => st.picked.has(x.name));
      return { title: T("Elegí cuáles instalar"), body: [err,
        h("p.tv-hint", T("Quedan apagadas. Después abrís cada una, ves qué encontré y decidís si la prendés.")),
        f.items.length > 1 ? h("div.tv-actions", this.btn(all ? T("Ninguna") : T("Todas"), "tv-btn--sm", () => { st.picked = new Set(all ? [] : f.items.map((x) => x.name)); this.render(); })) : null,
        h("div.tv-pick.tv-pick--col", f.items.map((x) => h("button.tv-option.sk-pick", { type: "button", "aria-pressed": String(st.picked.has(x.name)), on: { click: () => { st.picked.has(x.name) ? st.picked.delete(x.name) : st.picked.add(x.name); this.render(); } } },
          h("b", x.name), h("small", x.description), h("span.sk-tags", levelChip(x.level), x.programs ? chip(x.programs === 1 ? T("1 programa") : T`${x.programs} programas`) : null, x.exists ? chip(T("Reemplaza la que tenés"), "new") : null)))),
        f.skipped.length ? h("details.tv-more", h("summary", T`No se pueden usar · ${f.skipped.length}`), h("ul.sy-list", f.skipped.map((x) => h("li", x)))) : null,
        h("div.tv-actions", this.btn(T("Buscar otras"), "", () => { st.found = null; st.error = ""; this.render(); }, { disabled: !!busy })),
      ], bar: this.btn(busy ? T("Instalando…") : st.picked.size > 1 ? T`Instalar ${st.picked.size}` : T("Instalar"), "tv-btn--primary tv-btn--wide",
        () => send(this, "install", { type: "skill_install", stage: f.stage, names: [...st.picked] }), { disabled: !!busy || !st.picked.size }) };
    }
    const bind = (key) => (e) => { st[key] = e.target.value; if (e.target.tagName === "TEXTAREA") grow(e.target); };
    const plain = { autocomplete: "off", autocapitalize: "none", spellcheck: "false" };
    const seg = h("div.tv-seg", { role: "tablist" }, [["link", T("Enlace")], ["file", T("Archivo")], ["write", T("Escribirla")]].map(([id, label]) =>
      h("button", { type: "button", role: "tab", "aria-selected": String(st.from === id), disabled: !!busy, on: { click: () => { st.from = id; st.error = ""; this.renderTab(); } } }, label)));
    const fetchIt = (extra) => { st.error = ""; send(this, "fetch", { type: "skill_fetch", ...extra }); };
    const views = {
      link: () => [[field(T("Dirección del repositorio o de una carpeta"), h("input.tv-input", { ...plain, type: "url", inputMode: "url", value: st.url || "", placeholder: "https://github.com/…", on: { input: bind("url") } }), T("Sirve el enlace que copiás del navegador: GitHub, GitLab, Gitea o el servidor de tu empresa. Si hay varias, después elegís.")),
        h("details.tv-more", { open: !!st.token }, h("summary", T("Es un repositorio privado")), field(T("Token de acceso"), h("input.tv-input", { ...plain, type: "password", autocomplete: "new-password", value: st.token || "", on: { input: bind("token") } }), T("Alcanza con permiso para leer. Se usa esta vez y no se guarda."))),
        h("p.tv-hint", T("Una skill son instrucciones que un agente va a seguir. Traelas de gente en la que confíes."))],
      this.btn(busy ? T("Buscando…") : T("Buscar skills"), "tv-btn--primary tv-btn--wide", () => { if (!st.url?.trim()) { st.error = T("falta la dirección"); return this.render(); } fetchIt({ url: st.url.trim(), token: (st.token || "").trim() }); }, { disabled: !!busy })],
      file: () => {
        const input = h("input", { type: "file", accept: ".zip,.md,.markdown,.txt", hidden: true, on: { change: async (e) => {
          const f = e.target.files[0];
          e.target.value = "";
          if (!f) return;
          if (f.size > MAX_FILE) { st.error = T`el archivo pesa más de ${MAX_FILE / 1e6} MB`; return this.render(); }
          const data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] || ""); r.onerror = no; r.readAsDataURL(f); }).catch(() => "");
          if (!data) { st.error = T("no se pudo leer el archivo"); return this.render(); }
          fetchIt({ filename: f.name, data });
        } } });
        return [[h("p.tv-hint", T("Un .zip con una o muchas skills (cada una es una carpeta con su SKILL.md), o un solo archivo .md. Así sumás las que ya usás en tu casa o en tu empresa.")), input],
          this.btn(busy ? T("Leyendo…") : h("span", { html: `${svg("upload")} ${T("Elegir un archivo")}` }), "tv-btn--primary tv-btn--wide", () => input.click(), { disabled: !!busy })];
      },
      write: () => [[field(T("Nombre"), h("input.tv-input", { ...plain, value: st.name || "", maxLength: 40, placeholder: T("ej. estilo-de-la-empresa"), on: { input: bind("name") } })),
        field(T("Para qué sirve y cuándo usarla"), h("textarea.tv-input", { rows: 2, value: st.description || "", maxLength: 1000, placeholder: T("ej. Colores, tipografías y tono de la empresa. Usarla al hacer cualquier pantalla o documento."), on: { input: bind("description") } }), T("El agente ve solo esto hasta que la abre: decí claro cuándo le conviene.")),
        field(T("Qué tiene que hacer"), h("textarea.tv-input", { rows: 10, value: st.body || "", placeholder: T("Contáselo como a una persona nueva en el equipo: los pasos, las reglas y un ejemplo."), on: { input: bind("body") } }))],
      this.btn(busy ? T("Guardando…") : T("Guardar"), "tv-btn--primary tv-btn--wide", () => { st.error = ""; send(this, "write", { type: "skill_write", name: st.name || "", description: st.description || "", body: st.body || "" }); }, { disabled: !!busy })],
    };
    const [body, bar] = views[st.from]();
    return { title: T("Sumar una skill"), body: [seg, err, ...body], bar };
  };

  // ------------------------------------------------------------ en cada proyecto
  P.skillsSummary = function (slug) {
    this._askSkills(slug);
    const m = this.skProject?.get(slug);
    if (!m) return T("Cargando…");
    const n = m.items.filter((x) => x.ready && (m.lib[x.name] ?? x.code)).length + m.own.filter((x) => x.on).length;
    return n === 1 ? T("1 prendida") : n ? T`${n} prendidas` : T("Ninguna prendida");
  };
  P.projectSkills = function (slug) {
    const m = this.skProject?.get(slug);
    if (!m) return [skeleton("rows", 4)];
    const items = m.items.filter((x) => x.ready), changed = can("skill_project");
    return [
      h("p.tv-hint", T("Las que usan los agentes cuando trabajan en este proyecto. Corre desde la próxima tarea.")),
      items.length ? h("div.more__group", items.map((x) => {
        const own = m.lib[x.name];
        return row(this, "lib", x, h("select.tv-input.sk-sel", { "aria-label": x.name, disabled: !changed, on: { change: (e) => {
          const v = e.target.value;
          e.target.blur();
          const on = v === "" ? null : v === "on";
          this._flip({ type: "skill_project", project: slug, name: x.name, on }, () => { if (on == null) delete m.lib[x.name]; else m.lib[x.name] = on; });
        } } }, [["", x.code ? T("General (prendida)") : T("General (apagada)")], ["on", T("Prendida")], ["off", T("Apagada")]].map(([v, t]) => h("option", { value: v, selected: v === (own == null ? "" : own ? "on" : "off") }, t))));
      })) : h("p.tv-hint", T("Todavía no hay skills aprobadas. Se suman en Más → Skills.")),
      m.own.length ? this.section(T("Las que vienen en el proyecto"), h("p.tv-hint", T("Están en su carpeta. Por seguridad quedan apagadas hasta que un Dueño las apruebe.")),
        h("div.more__group", m.own.map((x) => row(this, "own", x, x.on ? chip(T("Prendida"), "ok") : x.clash ? chip(T("Se usa la instalada")) : x.twice ? chip(T("Nombre repetido"), "bad") : x.changed ? chip(T("Cambió"), "bad") : chip(T("Apagada")), x.path, slug)))) : null,
    ];
  };
  /** Al crear un proyecto: arranca con lo general y se puede prender o apagar cada una. */
  P.newProjectSkills = function (st) {
    this._askSkills();
    const items = (this.sk?.items || []).filter((x) => x.ready);
    if (!items.length || !can("skill_project")) return null;
    st.skills ??= {};
    return field(T("Skills"), h("div.tv-crew", items.map((x) => {
      const on = st.skills[x.name] ?? x.code;
      return h("button.tv-fchip", { type: "button", title: x.description, "aria-pressed": String(on), on: { click: () => { if (!on === x.code) delete st.skills[x.name]; else st.skills[x.name] = !on; this.render(); } } }, x.name);
    })), T("Vienen marcadas las que están prendidas para todos. Lo que cambies acá vale solo para este proyecto."));
  };
}
